"""Scenario state: which entity IDs have already been spawned in the running scenario.

Usage (from the top of the repository):
    .venv/bin/python capstone/state.py                       # show spawned IDs and what's left
    .venv/bin/python capstone/state.py --release 3-1-1 3-1-2 # give back a rejected plan's IDs
    .venv/bin/python capstone/state.py --reset               # start the scenario over

The record is capstone/scenario-state.json (gitignored; it is run-time data):
    {"spawned": {"3-1-1": {"entity": "Strike-7 ASCM", "time": "...", "request": "..."}}}

An entity counts as used as soon as the agent returns an "ok" plan that spawns it
(agent.plan_request() calls record_plan()). The guardrail checks requests against what
is left, not against the order of battle's totals, and the agent's scenario_status tool
shows the agent what is spawned and which IDs are next. If a reviewer rejects an ok plan,
release its entity IDs so they can be used again.
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "scenario-state.json"
OOB_FILE = HERE / "sim-docs" / "order-of-battle.json"
UNITS_FILE = HERE / "sim-docs" / "unit-definitions.json"


def _id_key(entity_id):
    """Sort entity IDs numerically: 3-1-2 before 3-1-10."""
    return tuple(int(p) if p.isdigit() else p for p in entity_id.split("-"))


def load_state(path=STATE_FILE):
    path = Path(path)
    if not path.exists():
        return {"spawned": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(state, path=STATE_FILE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def status(path=STATE_FILE):
    """What has been spawned, how many of each entity are left, and the unused IDs (lowest
    first) for each entity."""
    oob = json.loads(OOB_FILE.read_text(encoding="utf-8"))
    units = json.loads(UNITS_FILE.read_text(encoding="utf-8"))["units"]
    spawned = load_state(path)["spawned"]
    used = {}
    for info in spawned.values():
        used[info["entity"]] = used.get(info["entity"], 0) + 1
    unused = {}
    for entity_id in sorted(units, key=_id_key):
        if entity_id not in spawned:
            unused.setdefault(units[entity_id]["entity"], []).append(entity_id)
    return {
        "spawned": {i: spawned[i]["entity"] for i in sorted(spawned, key=_id_key)},
        "remaining": {name: max(0, total - used.get(name, 0))
                      for name, total in oob.get("entities", {}).items()},
        "unused_entity_ids": {name: unused.get(name, []) for name in oob.get("entities", {})},
    }


def check_plan_ids(plan, path=STATE_FILE):
    """Problems with an ok plan's spawn steps' entity IDs, or [] if they are all reserved
    for that entity in unit-definitions.json, not yet spawned and not used twice."""
    units = json.loads(UNITS_FILE.read_text(encoding="utf-8"))["units"]
    spawned = load_state(path)["spawned"]
    problems, seen = [], set()
    for step in plan.get("steps", []):
        if step.get("action") != "spawn":
            continue
        entity_id, entity = step.get("entity_id"), step.get("entity")
        unit = units.get(entity_id or "")
        if not unit or unit["entity"] != entity:
            problems.append(f"{entity_id} is not an entity ID reserved for {entity}")
        elif entity_id in spawned:
            problems.append(f"{entity_id} has already been spawned")
        elif entity_id in seen:
            problems.append(f"{entity_id} is used twice in the plan")
        seen.add(entity_id)
    return problems


def record_plan(plan, request, path=STATE_FILE):
    """Mark every entity an ok plan spawns as used. Returns the IDs recorded."""
    if plan.get("status") != "ok":
        return []
    state = load_state(path)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    recorded = []
    for step in plan.get("steps", []):
        if step.get("action") == "spawn" and step.get("entity_id"):
            state["spawned"][step["entity_id"]] = {"entity": step.get("entity"),
                                                   "time": now, "request": request}
            recorded.append(step["entity_id"])
    save_state(state, path)
    return recorded


def release(entity_ids, path=STATE_FILE):
    """Give back entity IDs (e.g. from a rejected plan). Returns the IDs released."""
    state = load_state(path)
    released = [i for i in entity_ids if state["spawned"].pop(i, None) is not None]
    save_state(state, path)
    return released


def reset(path=STATE_FILE):
    save_state({"spawned": {}}, path)


def main():
    parser = argparse.ArgumentParser(description="Show or change the scenario's spawn record.")
    parser.add_argument("--release", nargs="+", metavar="ENTITY_ID",
                        help="give back these entity IDs (e.g. a rejected plan's)")
    parser.add_argument("--reset", action="store_true", help="clear the record")
    parser.add_argument("--state", type=Path, default=STATE_FILE, help="state file")
    args = parser.parse_args()
    if args.reset:
        reset(args.state)
        print("Scenario record cleared.", file=sys.stderr)
    if args.release:
        done = release(args.release, args.state)
        missing = sorted(set(args.release) - set(done))
        print(f"Released: {', '.join(done) or 'none'}", file=sys.stderr)
        if missing:
            print(f"Not spawned, nothing to release: {', '.join(missing)}", file=sys.stderr)
    print(json.dumps(status(args.state), indent=2))


if __name__ == "__main__":
    main()
