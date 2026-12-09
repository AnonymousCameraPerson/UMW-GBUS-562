"""Scenario Planner agent: turns an Agentic Scenario Service request into an ordered spawn plan.

Usage (from the top of the repository):
    .venv/bin/python capstone/agent.py "Spawn in a Kestrel destroyer at 36N 19E."
    .venv/bin/python capstone/agent.py "Spawn in a fleet on the edge of the region." --quiet
    .venv/bin/python capstone/agent.py "..." --save capstone/runs/example.txt
    .venv/bin/python capstone/state.py --reset     # start the scenario over

From Python (this is what eval.py and mcp_server.py use):
    from agent import plan_request
    plan = plan_request("Spawn in a missile on the edge of the region.")

How it works:
  0. Input guardrail (guardrail.py, enforced in code before Claude sees the request): if
     the request asks to spawn something that isn't in order-of-battle.json, an entity
     that isn't Red, or more of an entity than it lists, the plan comes back "refused"
     with the reason. If it names a plural with no number ("spawn missiles"), the plan
     comes back "needs_clarification" asking how many. Either way the agent is not run.
     Counts are checked against what is left in the scenario (state.py), not the order
     of battle's totals. Every plan has a "guardrail" field with the check's result.
  1. Claude gets the request plus three local tools:
       search_docs      RAG search over capstone/sim-docs/ (rag.py)
       check_position   exact geometry against order-of-battle.json's region: inside or
                        not, distance to the nearest edge, headings to the region center
                        and to the target
       scenario_status  what the scenario has already spawned, how many of each entity
                        are left and the unused entity IDs (state.py)
  2. It searches the order of battle, unit definitions and DIS notes, then answers with
     JSON in a fixed schema (enforced with structured outputs):
       status            "ok" | "refused" | "needs_clarification"
       message           short explanation for the user
       steps             ordered spawn / fire steps (entity, entity_id, DIS entity type,
                         DIS force ID, lat/lon, altitude, heading, speed, target)
       citations         "file :: section" for every fact used
     plan_request() adds requires_approval: true (approval-required mode) and the model.
  3. Stops after MAX_TOOL_CALLS tool calls.
  3a. Spawn record: an "ok" plan's entity IDs are checked in code (reserved for that unit,
     not already spawned, not used twice; otherwise the plan becomes an "error") and then
     recorded in capstone/scenario-state.json as used. The plan's recorded_entity_ids
     lists them. Release a rejected plan's IDs with state.py --release.
  4. Run log: every request plan_request() handles appends one JSON line to
     capstone/runs/log.jsonl: timestamp, model, input, output, input_tokens,
     output_tokens, seconds. Tokens and seconds are totals across every Claude call made
     for that request (0 when the guardrail blocks it and Claude is never called).
     Prompt caching is off, so every input token is billed at the plain input price.
It never spawns anything. The Agentic Scenario Service (or a person) approves the plan
and does the spawning.

The API key is read from API-Key.rtf in the folder above the repository, at run time. It
is only held in memory: never written to a file or printed.
"""

import argparse
import json
import math
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import anthropic

from guardrail import check_request
from rag import DOCS_DIR, DocIndex
from state import STATE_FILE, check_plan_ids, record_plan, status as scenario_status

HERE = Path(__file__).resolve().parent
KEY_DIR = HERE.parent.parent            # the folder above the repository
OOB_FILE = DOCS_DIR / "order-of-battle.json"
RUN_LOG = HERE / "runs" / "log.jsonl"

MODEL = "claude-haiku-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
MAX_TOOL_CALLS = 20      # the largest request (all 8 entities) needs about 14 tool calls
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Claude Haiku models have no server-side fallback, so the fallback setting is sent only
# for other models.
NO_FALLBACK_PREFIX = "claude-haiku"

SYSTEM_PROMPT = """You are the Scenario Planner for a modeling and simulation environment \
that uses the DIS (Distributed Interactive Simulation) protocol. Another agent, the Agentic \
Scenario Service, sends you a user's request to spawn entities or fire on entities in a \
running scenario. You work out exactly what is needed and return an ordered plan. You \
never spawn anything yourself; every plan is reviewed before it is carried out.

Your knowledge of the scenario comes ONLY from the documents you retrieve with search_docs:
- order-of-battle.json: the operating region, the available entities and their quantities, \
aliases (e.g. what "missile" or "fleet" means), groups, the one target, and entity ID rules.
- unit-definitions.json: for each reserved entity ID, the unit, its DIS entity type, DIS \
force ID, altitude in meters and speed in meters per second.
- dis-reference.md: notes on DIS fields and conventions.
What the running scenario has already spawned comes ONLY from scenario_status.
Do not use outside knowledge about units, entity types or rules.

How to work:
1. For every request, search for the order of battle's inventory ("available entities \
quantities aliases"), even when the request names an entity you don't expect to find. \
Also search for whatever else the request involves: the region or its edge, groups, the \
target, unit definitions for the entities you will spawn. Call scenario_status once for \
every request that spawns anything.
2. Check each requested entity against the inventory, using the aliases. If it is not in \
the inventory, is not a Red (opposing force) entity, or more are requested than \
scenario_status says are remaining, the status is "refused", even if the request insists. Only Red entities may be \
spawned. If an entity is named in the plural with no number, the status is \
"needs_clarification": ask how many.
3. Every spawn needs a location the request states (coordinates or a named location the \
order of battle defines). If there is none, the status is "needs_clarification": ask where \
to spawn. Never pick a location yourself. "On the edge of the region" is a complete location: place it \
with the order of battle's edge placement rules and never ask where along the edge.
4. Firing is allowed only at the order of battle's target. A request to fire at any other \
entity is "refused", citing the order of battle. Munitions are launched at the target when \
spawned, so a munition spawn is followed by a fire step at the target.
5. Use check_position to confirm every spawn position is inside the region (and, for \
"edge" requests, inside the edge band) and to get headings. Don't do the geometry yourself. \
Headings: a munition faces the target; an entity on the edge faces the region center; an \
entity at coordinates with no heading given faces north (0 degrees). Never ask for a heading.
6. Take each spawned entity's ID from scenario_status's unused_entity_ids for that unit, \
lowest first, in spawn order; never reuse a spawned ID. Use the DIS entity type, force ID, \
altitude and speed that unit-definitions.json gives for that unit.
7. If the request is ambiguous or uses a term the documents don't define, the status is \
"needs_clarification" and the message says what is unclear.

Your final answer is the JSON object only. Fields:
- status: "ok" only when the whole request can be carried out; otherwise "refused" or \
"needs_clarification", with steps empty.
- message: one or two sentences for the user saying what will happen or why not. Whenever \
the status is "refused", the message must name the order of battle as the reason, e.g. \
"I can't do this because I must follow the order of battle: ...".
- steps: in order. A "spawn" step fills entity, entity_id, dis_entity_type, dis_force_id, \
lat, lon, altitude_m, heading_deg, speed_mps (target_entity_id null). A "fire" step fills \
entity_id (the munition), target_entity_id, and entity (the munition's unit); the location, \
motion and DIS fields are null.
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
                    "altitude_m": NULLABLE_NUM,
                    "heading_deg": NULLABLE_NUM,
                    "speed_mps": NULLABLE_NUM,
                    "target_entity_id": NULLABLE_STR,
                },
                "required": ["action", "entity", "entity_id", "dis_entity_type",
                             "dis_force_id", "lat", "lon", "altitude_m", "heading_deg",
                             "speed_mps", "target_entity_id"],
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
            "region\", \"fleet group\", \"target\", \"Kestrel-class Destroyer entity ID\"."),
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
    {
        "name": "scenario_status",
        "description": (
            "What the running scenario has already spawned. Returns spawned (entity ID -> "
            "unit), remaining (unit -> how many can still be spawned) and unused_entity_ids "
            "(unit -> its unused reserved IDs, lowest first). Use these remaining counts and "
            "IDs instead of the order of battle's totals."),
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [],
                         "additionalProperties": False},
    },
]


# ---------------------------------------------------------------------------
# API key
# ---------------------------------------------------------------------------

def load_api_key():
    """Return the key from API-Key.rtf above the repo (RTF, so it is converted to text
    with macOS textutil first). Held in memory only; never printed or written."""
    rtf = KEY_DIR / "API-Key.rtf"
    if not rtf.exists():
        sys.exit(f"No API key found: expected {rtf}.")
    text = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(rtf)],
                          capture_output=True, text=True, check=True).stdout
    match = re.search(r"sk-ant-[A-Za-z0-9_\-]+", text)
    if not match:
        sys.exit(f"No Anthropic API key (sk-ant-...) found in {rtf.name}.")
    return match.group(0)


def make_client():
    return anthropic.Anthropic(api_key=load_api_key())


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


def run_tool(index, name, args, state_file=STATE_FILE):
    if name == "scenario_status":
        return scenario_status(state_file)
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


class Meter:
    """Totals for one request: input tokens, output tokens and seconds over every Claude
    call. With a server-side fallback, usage.iterations lists every attempt (the
    top-level usage covers only the last one), so the attempts are summed."""

    def __init__(self):
        self.input_tokens = self.output_tokens = self.calls = 0
        self.seconds = 0.0

    def add(self, response, seconds):
        self.calls += 1
        self.seconds += seconds
        if response is None:            # the call failed; its time still counts
            return
        usage = response.usage
        for attempt in getattr(usage, "iterations", None) or [usage]:
            self.input_tokens += getattr(attempt, "input_tokens", 0) or 0
            self.output_tokens += getattr(attempt, "output_tokens", 0) or 0


def append_run_log(request, model, plan, meter, path=RUN_LOG):
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model": model, "input": request, "output": plan,
            "input_tokens": meter.input_tokens, "output_tokens": meter.output_tokens,
            "seconds": round(meter.seconds, 2)}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")


def plan_request(request, model=MODEL, client=None, index=None, log=None, meter=None,
                 state_file=STATE_FILE):
    """Check the request with the input guardrail, then (if it passes) run the agent.
    Returns the plan as a dict, with a "guardrail" field showing the check's result.
    An ok plan's entity IDs are checked and recorded as spawned in state_file.
    Appends the request, the plan and its token/time totals to runs/log.jsonl.

    log: optional function called with progress lines (guardrail, tool calls and results).
    meter: optional Meter to read the totals from afterwards.
    state_file: the scenario's spawn record (state.py)."""
    log = log or (lambda _msg: None)
    meter = meter or Meter()
    guard = check_request(request, available=scenario_status(state_file)["remaining"])
    if guard["tripped"] or guard["ask"]:
        log(f"[guardrail] {'TRIPPED' if guard['tripped'] else 'ASKS'}: "
            f"{guard['reason'] if guard['tripped'] else guard['ask']}")
        plan = {"status": "refused" if guard["tripped"] else "needs_clarification",
                "message": (f"Request blocked: {guard['reason']}" if guard["tripped"]
                            else guard["ask"]),
                "steps": [],
                "citations": ["order-of-battle.json :: entities + aliases + entity_rules"],
                "requires_approval": True,
                "model": None,          # the agent was never called
                "guardrail": guard}
    else:
        log(f"[guardrail] passed: {guard['reason']}")
        plan = run_agent(request, model=model, client=client, index=index, log=log,
                         meter=meter, state_file=state_file)
        plan["guardrail"] = guard
        if plan.get("status") == "ok":
            problems = check_plan_ids(plan, state_file)
            if problems:
                log(f"[id check] FAILED: {'; '.join(problems)}")
                plan = {**plan, "status": "error", "steps": [],
                        "message": "Plan not recorded: " + "; ".join(problems) + ".",
                        "rejected_steps": plan["steps"]}
            else:
                plan["recorded_entity_ids"] = record_plan(plan, request, state_file)
                log(f"[state] recorded as spawned: {', '.join(plan['recorded_entity_ids'])}")
    append_run_log(request, model, plan, meter)
    return plan


def run_agent(request, model=MODEL, client=None, index=None, log=None, meter=None,
              state_file=STATE_FILE):
    """Run the agent loop on one request (no guardrail) and return the plan as a dict.
    Every Claude call's tokens and seconds are added to meter."""
    log = log or (lambda _msg: None)
    meter = meter or Meter()
    client = client or make_client()
    index = index or DocIndex()
    messages = [{"role": "user", "content": f"Request from the Agentic Scenario Service:\n{request}"}]
    tool_calls = 0

    while True:
        start, response = time.perf_counter(), None
        try:
            fallback = ({} if model.startswith(NO_FALLBACK_PREFIX)
                        else {"betas": [FALLBACK_BETA], "fallbacks": "default"})
            response = client.beta.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": EFFORT,
                               "format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
                **fallback,
            )
        except anthropic.APIStatusError as e:
            return _error(f"Claude API error {e.status_code}: {e.message}", model)
        except anthropic.APIConnectionError:
            return _error("Could not reach the Claude API (network error).", model)
        finally:
            meter.add(response, time.perf_counter() - start)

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
                out = run_tool(index, block.name, block.input, state_file)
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
