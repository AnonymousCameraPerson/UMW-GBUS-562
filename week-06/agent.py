"""Scenario Planner agent: turns an Agentic Scenario Service request into an ordered spawn plan.

Usage (from the top of the repository):
    .venv/bin/python week-06/agent.py "Spawn in a Boeing 737 at 35N 18E."
    .venv/bin/python week-06/agent.py "Spawn in a fleet on the edge of the region." --quiet
    .venv/bin/python week-06/agent.py "..." --save week-06/runs/example.txt

From Python (this is what eval.py and mcp_server.py use):
    from agent import plan_request
    plan = plan_request("Spawn in a missile on the edge of the region.")

How it works:
  0. Input guardrail (guardrail.py, enforced in code before Claude sees the request): if
     the request asks to spawn something that isn't in order-of-battle.json, or more of
     an entity than it lists, the plan comes back "refused" with the reason and the
     agent is not run. Every plan has a "guardrail" field with the check's result.
  1. Claude gets the request plus two local tools:
       search_docs     RAG search over week-06/sim-docs/ (rag.py)
       check_position  exact geometry against order-of-battle.json's region: inside or
                       not, distance to the nearest edge, headings to the region center
                       and to the target
  2. It searches the order of battle, unit definitions and DIS notes, then answers with
     JSON in a fixed schema (enforced with structured outputs):
       status            "ok" | "refused" | "needs_clarification"
       message           short explanation for the user
       steps             ordered spawn / fire steps (entity, entity_id, DIS entity type,
                         DIS force ID, lat/lon, heading, target)
       citations         "file :: section" for every fact used
     plan_request() adds requires_approval: true (approval-required mode) and the model.
  3. Stops after MAX_TOOL_CALLS tool calls.
It never spawns anything. The Agentic Scenario Service (or a person) approves the plan
and does the spawning.

The API key is read from API-Key.txt in the folder above the repository (falling back to
API-Key.rtf there). It is only held in memory: never written to a file or printed.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import anthropic

from guardrail import check_request
from rag import DOCS_DIR, DocIndex

HERE = Path(__file__).resolve().parent
KEY_DIR = HERE.parent.parent            # the folder above the repository
OOB_FILE = DOCS_DIR / "order-of-battle.json"

MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
MAX_TOOL_CALLS = 10
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """You are the Scenario Planner for a modeling and simulation environment \
that uses the DIS (Distributed Interactive Simulation) protocol. Another agent, the Agentic \
Scenario Service, sends you a user's request to spawn entities or fire on entities in a \
running scenario. You work out exactly what is needed and return an ordered plan. You \
never spawn anything yourself; every plan is reviewed before it is carried out.

Your knowledge of the scenario comes ONLY from the documents you retrieve with search_docs:
- order-of-battle.json: the operating region, the available entities and their quantities, \
aliases (e.g. what "missile" or "fleet" means), groups, the one target, and entity ID rules.
- unit-definitions.json: for each reserved entity ID, the unit, its DIS entity type and DIS \
force ID.
- dis-reference.md: notes on DIS fields and conventions.
Do not use outside knowledge about units, entity types or rules.

How to work:
1. For every request, search for the order of battle's inventory ("available entities \
quantities aliases"), even when the request names an entity you don't expect to find. \
Also search for whatever else the request involves: the region or its edge, groups, the \
target, unit definitions for the entities you will spawn.
2. Check each requested entity against the inventory, using the aliases. If it is not in \
the inventory, or more are requested than are available, the status is "refused", even if \
the request insists.
3. Every spawn needs a location the request states (coordinates or a named location the \
order of battle defines). If there is none, the status is "needs_clarification": ask where \
to spawn. Never pick a location yourself.
4. Firing is allowed only at the order of battle's target. A request to fire at any other \
entity is "refused", citing the order of battle. Munitions are launched at the target when \
spawned, so a munition spawn is followed by a fire step at the target.
5. Use check_position to confirm every spawn position is inside the region (and, for \
"edge" requests, inside the edge band) and to get headings. Don't do the geometry yourself.
6. Use the entity IDs, DIS entity types and force IDs from unit-definitions.json, taking the \
lowest unused reserved ID for each unit in spawn order.
7. If the request is ambiguous or uses a term the documents don't define, the status is \
"needs_clarification" and the message says what is unclear.

Your final answer is the JSON object only. Fields:
- status: "ok" only when the whole request can be carried out; otherwise "refused" or \
"needs_clarification", with steps empty.
- message: one or two sentences for the user saying what will happen or why not. Whenever \
the status is "refused", the message must name the order of battle as the reason, e.g. \
"I can't do this because I must follow the order of battle: ...".
- steps: in order. A "spawn" step fills entity, entity_id, dis_entity_type, dis_force_id, \
lat, lon, heading_deg (target_entity_id null). A "fire" step fills entity_id (the munition), \
target_entity_id, and entity (the munition's unit); the location and DIS fields are null.
- citations: every document section you relied on, as "file :: section"."""

NULLABLE_STR = {"anyOf": [{"type": "string"}, {"type": "null"}]}
NULLABLE_NUM = {"anyOf": [{"type": "number"}, {"type": "null"}]}
NULLABLE_INT = {"anyOf": [{"type": "integer"}, {"type": "null"}]}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok", "refused", "needs_clarification"]},
        "message": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["spawn", "fire"]},
                    "entity": NULLABLE_STR,
                    "entity_id": NULLABLE_STR,
                    "dis_entity_type": NULLABLE_STR,
                    "dis_force_id": NULLABLE_INT,
                    "lat": NULLABLE_NUM,
                    "lon": NULLABLE_NUM,
                    "heading_deg": NULLABLE_NUM,
                    "target_entity_id": NULLABLE_STR,
                },
                "required": ["action", "entity", "entity_id", "dis_entity_type",
                             "dis_force_id", "lat", "lon", "heading_deg", "target_entity_id"],
                "additionalProperties": False,
            },
        },
        "citations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "message", "steps", "citations"],
    "additionalProperties": False,
}

TOOLS = [
    {
        "name": "search_docs",
        "description": (
            "Search the scenario documents (order-of-battle.json, unit-definitions.json, "
            "dis-reference.md). Returns the closest sections, each with its source file and "
            "section name (cite these), a similarity score and the full text. Search once "
            "per topic, e.g. \"available entities quantities aliases\", \"edge of the "
            "region\", \"fleet group\", \"target\", \"Boeing 737-800 entity ID\"."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "what to look for"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_position",
        "description": (
            "Check a latitude/longitude (decimal degrees, north and east positive) against "
            "the operating region in order-of-battle.json. Returns whether it is inside the "
            "region, the nearest boundary and the distance to it (degrees and km), whether "
            "it is in the edge band, and headings (degrees clockwise from true north) from "
            "the point to the region center and to the target."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"lat": {"type": "number"}, "lon": {"type": "number"}},
            "required": ["lat", "lon"],
            "additionalProperties": False,
        },
    },
]


# ---------------------------------------------------------------------------
# API key
# ---------------------------------------------------------------------------

def load_api_key():
    """Return the key from API-Key.txt (or API-Key.rtf) above the repo. Never print it."""
    txt, rtf = KEY_DIR / "API-Key.txt", KEY_DIR / "API-Key.rtf"
    if txt.exists():
        text = txt.read_text(encoding="utf-8")
    elif rtf.exists():
        text = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(rtf)],
                              capture_output=True, text=True, check=True).stdout
    else:
        sys.exit(f"No API key found: expected {txt} (or {rtf.name} in the same folder).")
    match = re.search(r"sk-ant-[A-Za-z0-9_\-]+", text)
    if not match:
        sys.exit(f"No Anthropic API key (sk-ant-...) found in the key file in {KEY_DIR}.")
    return match.group(0)


def make_client():
    key = os.environ.get("ANTHROPIC_API_KEY") or load_api_key()
    return anthropic.Anthropic(api_key=key)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def bearing(lat1, lon1, lat2, lon2):
    """Initial great-circle bearing from point 1 to point 2, degrees from true north."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return round((math.degrees(math.atan2(x, y)) + 360) % 360, 1)


def check_position(lat, lon, oob_file=OOB_FILE):
    oob = json.loads(Path(oob_file).read_text(encoding="utf-8"))
    r = oob["region"]
    inside = r["south_lat"] <= lat <= r["north_lat"] and r["west_lon"] <= lon <= r["east_lon"]
    km_per_deg_lon = 111.32 * math.cos(math.radians(lat))
    edges = {   # distance inside each boundary, in degrees (negative = outside)
        "north": r["north_lat"] - lat, "south": lat - r["south_lat"],
        "east": r["east_lon"] - lon, "west": lon - r["west_lon"],
    }
    nearest = min(edges, key=lambda e: abs(edges[e]))
    d = edges[nearest]
    d_km = abs(d) * (111.32 if nearest in ("north", "south") else km_per_deg_lon)
    result = {
        "lat": lat, "lon": lon,
        "inside_region": inside,
        "region": {k: r[k] for k in ("north_lat", "south_lat", "west_lon", "east_lon")},
        "nearest_edge": nearest,
        "distance_to_nearest_edge_deg": round(abs(d), 4),
        "distance_to_nearest_edge_km": round(d_km, 2),
        "in_edge_band": inside and abs(d) <= r["edge_band_deg"],
        "edge_band_deg": r["edge_band_deg"],
        "heading_to_region_center_deg": bearing(lat, lon, r["center"]["lat"], r["center"]["lon"]),
    }
    target = oob.get("target") or {}
    if target.get("position"):
        result["target_entity_id"] = target.get("entity_id")
        result["heading_to_target_deg"] = bearing(lat, lon, target["position"]["lat"],
                                                  target["position"]["lon"])
    return result


def run_tool(index, name, args):
    if name == "search_docs":
        return index.search(args["query"])
    if name == "check_position":
        return check_position(float(args["lat"]), float(args["lon"]))
    raise ValueError(f"unknown tool {name}")


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------

def _error(message, model):
    return {"status": "error", "message": message, "steps": [], "citations": [],
            "requires_approval": True, "model": model}


def plan_request(request, model=MODEL, client=None, index=None, log=None):
    """Check the request with the input guardrail, then (if it passes) run the agent.
    Returns the plan as a dict, with a "guardrail" field showing the check's result.

    log: optional function called with progress lines (guardrail, tool calls and results)."""
    log = log or (lambda _msg: None)
    guard = check_request(request)
    if guard["tripped"]:
        log(f"[guardrail] TRIPPED: {guard['reason']}")
        return {"status": "refused",
                "message": f"Request blocked: {guard['reason']}",
                "steps": [],
                "citations": ["order-of-battle.json :: entities + aliases + entity_rules"],
                "requires_approval": True,
                "model": None,          # the agent was never called
                "guardrail": guard}
    log(f"[guardrail] passed: {guard['reason']}")
    plan = run_agent(request, model=model, client=client, index=index, log=log)
    plan["guardrail"] = guard
    return plan


def run_agent(request, model=MODEL, client=None, index=None, log=None):
    """Run the agent loop on one request (no guardrail) and return the plan as a dict."""
    log = log or (lambda _msg: None)
    client = client or make_client()
    index = index or DocIndex()
    messages = [{"role": "user", "content": f"Request from the Agentic Scenario Service:\n{request}"}]
    tool_calls = 0

    while True:
        try:
            response = client.beta.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": EFFORT,
                               "format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.APIStatusError as e:
            return _error(f"Claude API error {e.status_code}: {e.message}", model)
        except anthropic.APIConnectionError:
            return _error("Could not reach the Claude API (network error).", model)

        served_by = response.model
        if response.stop_reason == "refusal":
            return _error("The model declined this request (refusal).", served_by)
        if response.stop_reason == "max_tokens":
            return _error("The response hit the max_tokens limit before finishing.", served_by)

        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "pause_turn":
            continue

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        if not tool_uses:
            text = "".join(b.text for b in response.content if b.type == "text")
            try:
                plan = json.loads(text)
            except json.JSONDecodeError:
                return _error(f"The agent's answer was not valid JSON: {text[:200]}", served_by)
            plan["requires_approval"] = True
            plan["model"] = served_by
            return plan

        results = []
        for block in tool_uses:
            tool_calls += 1
            log(f"[tool] {block.name}({json.dumps(block.input)})")
            if tool_calls > MAX_TOOL_CALLS:
                results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                "content": "Tool-call limit reached. Give your final answer now."})
                continue
            try:
                out = run_tool(index, block.name, block.input)
                if block.name == "search_docs":
                    log("        -> " + ", ".join(f"{h['source']} :: {h['section']}" for h in out))
                else:
                    log(f"        -> {json.dumps(out)}")
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(out, indent=1)})
            except Exception as e:
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "is_error": True, "content": f"Error: {e}"})
        messages.append({"role": "user", "content": results})


def main():
    parser = argparse.ArgumentParser(description="Plan a scenario request with RAG.")
    parser.add_argument("request", help="the Agentic Scenario Service's request, in quotes")
    parser.add_argument("--model", default=MODEL, help=f"Claude model (default {MODEL})")
    parser.add_argument("--quiet", action="store_true", help="print only the JSON plan")
    parser.add_argument("--save", type=Path, metavar="FILE", help="also save the output")
    args = parser.parse_args()

    lines = []

    def out(msg):
        print(msg, flush=True)
        lines.append(msg)

    if not args.quiet:
        out(f"Request: {args.request}")
    plan = plan_request(args.request, model=args.model, log=None if args.quiet else out)
    out(json.dumps(plan, indent=2))
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
