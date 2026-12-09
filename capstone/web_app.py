"""Web front end for the Scenario Planner: a small local web app.

Usage (from the top of the repository):
    .venv/bin/python capstone/web_app.py              # then open http://127.0.0.1:8000
    .venv/bin/python capstone/web_app.py --port 8080

It serves capstone/web/index.html and a small JSON API that the page calls:
    GET  /api/status            what the scenario has spawned and what is left (state.py)
    POST /api/plan              {"request": "..."} -> runs agent.plan_request() and returns
                                {"plan": ..., "input_tokens", "output_tokens", "seconds"}
    POST /api/release           {"entity_ids": [...]} -> gives back a rejected plan's IDs
    POST /api/reset             clears the scenario's spawn record

The API key stays on this computer: agent.make_client() reads it from API-Key.rtf above
the repository, in this Python process, when the first request needs Claude. It is never
sent to the browser, put in the page, or written to a file. The server listens only on
127.0.0.1, so only this computer can reach it. Every request is logged to
capstone/runs/log.jsonl by plan_request(), the same as the command line and MCP server.
"""

import argparse
import json
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agent import MODEL, Meter, make_client, plan_request  # noqa: E402
from rag import DocIndex  # noqa: E402
from state import release, reset, status  # noqa: E402

PAGE = HERE / "web" / "index.html"
MAX_BODY = 10_000          # bytes; a request is one sentence
MAX_REQUEST_CHARS = 1000

_lock = threading.Lock()   # one plan at a time: the spawn record is a single file
_shared = {}               # Claude client and document index, loaded on first use


def _plan(text):
    if "client" not in _shared:
        _shared["client"] = make_client()
        _shared["index"] = DocIndex()
    meter = Meter()
    plan = plan_request(text, client=_shared["client"], index=_shared["index"], meter=meter)
    return {"plan": plan, "model": MODEL, "input_tokens": meter.input_tokens,
            "output_tokens": meter.output_tokens, "seconds": round(meter.seconds, 2)}


class Handler(BaseHTTPRequestHandler):
    server_version = "ScenarioPlanner/1.0"

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _error(self, code, message):
        self._send(code, {"error": message})

    def _json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("request body too large")
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise ValueError("send JSON (Content-Type: application/json)")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(HTTPStatus.OK, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/status":
            self._send(HTTPStatus.OK, status())
        else:
            self._error(HTTPStatus.NOT_FOUND, "not found")

    def do_POST(self):
        try:
            body = self._json_body()
        except (ValueError, json.JSONDecodeError) as e:
            return self._error(HTTPStatus.BAD_REQUEST, str(e))

        if self.path == "/api/plan":
            text = body.get("request")
            if not isinstance(text, str) or not text.strip():
                return self._error(HTTPStatus.BAD_REQUEST, "type a request first")
            if len(text) > MAX_REQUEST_CHARS:
                return self._error(HTTPStatus.BAD_REQUEST,
                                   f"keep the request under {MAX_REQUEST_CHARS} characters")
            with _lock:
                try:
                    result = _plan(text.strip())
                except SystemExit as e:        # e.g. the key file is missing
                    return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(e))
            self._send(HTTPStatus.OK, result)
        elif self.path == "/api/release":
            ids = body.get("entity_ids")
            if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
                return self._error(HTTPStatus.BAD_REQUEST, "entity_ids must be a list of IDs")
            with _lock:
                self._send(HTTPStatus.OK, {"released": release(ids), "status": status()})
        elif self.path == "/api/reset":
            with _lock:
                reset()
                self._send(HTTPStatus.OK, {"status": status()})
        else:
            self._error(HTTPStatus.NOT_FOUND, "not found")

    def log_message(self, fmt, *args):     # keep the terminal quiet except for errors
        if args and str(args[1]).startswith(("4", "5")):
            sys.stderr.write(f"[web] {self.address_string()} {fmt % args}\n")


def main():
    parser = argparse.ArgumentParser(description="Serve the Scenario Planner web page.")
    parser.add_argument("--port", type=int, default=8000, help="port (default 8000)")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Scenario Planner running at http://127.0.0.1:{args.port}  (Ctrl+C to stop)",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)


if __name__ == "__main__":
    main()
