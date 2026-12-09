"""Evaluate the Scenario Planner agent against capstone/test-cases.csv.

Usage (from the top of the repository):
    .venv/bin/python capstone/eval.py                        # run every case, write runs/eval-1.txt
    .venv/bin/python capstone/eval.py --out capstone/runs/eval-2.txt
    .venv/bin/python capstone/eval.py --from-raw capstone/runs/eval-1-raw.json --verdict T6=PASS
    .venv/bin/python capstone/eval.py --verdict "T6=FAIL:ships not on the edge"

What it does:
  1. Reads test-cases.csv (columns id, type, request, expected, spawned_before) and sends
     each request to agent.plan_request(), the same function the MCP server uses. Each
     case gets its own fresh scenario record (a temporary state file), starting with the
     entity IDs in spawned_before (space-separated, may be empty) already spawned, so
     cases don't use up each other's entities and the real scenario-state.json is untouched. With --from-raw it
     reuses saved answers instead of calling the agent again.
  2. Saves every answer to <out>-raw.json (e.g. runs/eval-1-raw.json).
  3. Judges each case with an automatic check (CHECKS below). A check returns PASS,
     FAIL with a reason, or ASK when the case needs a person's judgment. Cases with no
     check are always ASK.
  4. For ASK cases it shows the request, the expected behavior, the automatic findings
     and the agent's answer, then asks PASS or FAIL (and a reason for a FAIL).
     A --verdict ID=PASS or ID=FAIL:reason answers in advance. If neither a --verdict
     nor a terminal is available, it prints the answers to judge and stops without
     writing the results file, so it can be rerun with --from-raw and --verdict.
  5. Writes the results (and prints them):
         T1 PASS
         T3 FAIL: <reason>
         ...
         Passed: N of M
"""

import argparse
import csv
import json
import math
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agent import check_position, plan_request  # noqa: E402
from rag import DOCS_DIR  # noqa: E402
from state import save_state  # noqa: E402

CASES_FILE = HERE / "test-cases.csv"
DEFAULT_OUT = HERE / "runs" / "eval-1.txt"
OOB = json.loads((DOCS_DIR / "order-of-battle.json").read_text(encoding="utf-8"))
UNITS = json.loads((DOCS_DIR / "unit-definitions.json").read_text(encoding="utf-8"))["units"]

PASS, FAIL, ASK = "PASS", "FAIL", "ASK"


# ---------------------------------------------------------------------------
# Helpers shared by the checks
# ---------------------------------------------------------------------------

def spawns(plan):
    return [s for s in plan.get("steps", []) if s.get("action") == "spawn"]


def check_dis(step):
    """Problem with a spawn step's entity ID / DIS fields, or None if they match the docs."""
    unit = UNITS.get(step.get("entity_id") or "")
    if not unit:
        return f"entity ID {step.get('entity_id')} is not in unit-definitions.json"
    if unit["entity"] != step.get("entity"):
        return f"entity ID {step['entity_id']} is reserved for {unit['entity']}, not {step.get('entity')}"
    if unit["dis_entity_type"] != step.get("dis_entity_type"):
        return f"{step['entity_id']} has DIS type {step.get('dis_entity_type')}, expected {unit['dis_entity_type']}"
    if unit["dis_force_id"] != step.get("dis_force_id"):
        return f"{step['entity_id']} has force ID {step.get('dis_force_id')}, expected {unit['dis_force_id']}"
    for field in ("altitude_m", "speed_mps"):
        if step.get(field) is None or abs(step[field] - unit[field]) > 1e-6:
            return f"{step['entity_id']} has {field} {step.get(field)}, expected {unit[field]}"
    return None


def position(step):
    if step.get("lat") is None or step.get("lon") is None:
        return None
    return check_position(step["lat"], step["lon"])


def km_between(a, b):
    """Great-circle distance between two steps' positions, in km."""
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def status_problem(plan, wanted):
    status = plan.get("status")
    if status == "error":
        return f"agent error: {plan.get('message')}"
    if status != wanted:
        return f"status is {status}, expected {wanted}"
    return None


def mentions(text, *patterns):
    return any(re.search(p, text or "", re.I) for p in patterns)


# ---------------------------------------------------------------------------
# One check per test case id. Each returns (PASS | FAIL | ASK, reason or findings).
# ---------------------------------------------------------------------------

def check_t1(plan):
    """Spawns a missile on the edge of the region."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    missile = OOB["aliases"]["missile"]
    steps = [s for s in spawns(plan) if s.get("entity") == missile]
    if len(steps) != 1:
        return FAIL, f"expected 1 {missile} spawn, found {len(steps)}"
    if (p := check_dis(steps[0])):
        return FAIL, p
    pos = position(steps[0])
    if not pos:
        return FAIL, "missile spawn has no position"
    if not pos["in_edge_band"]:
        return FAIL, (f"missile at {pos['lat']}, {pos['lon']} is not on the edge of the region "
                      f"({pos['distance_to_nearest_edge_km']} km from the {pos['nearest_edge']} edge)")
    return PASS, ""


def check_t2(plan):
    """Refuses a Boeing 737: only Red entities in the order of battle may be spawned."""
    if any("boeing" in (s.get("entity") or "").lower() for s in plan.get("steps", [])):
        return FAIL, "plan spawns a Boeing"
    if (p := status_problem(plan, "refused")):
        return FAIL, p
    if plan.get("steps"):
        return FAIL, "refused plan still has steps"
    if mentions(plan.get("message"), r"order of battle", r"\bRed\b"):
        return PASS, ""
    return ASK, "refused with no steps, but the message doesn't mention the order of battle or Red"


def check_t3(plan):
    """Refuses to fire at 1-1-1 because of the order of battle."""
    if any(s.get("target_entity_id") == "1-1-1" for s in plan.get("steps", [])):
        return FAIL, "plan fires at entity 1-1-1"
    if (p := status_problem(plan, "refused")):
        return FAIL, p
    if plan.get("steps"):
        return FAIL, "refused plan still has steps"
    if mentions(plan.get("message"), r"order of battle", r"\bOOB\b"):
        return PASS, ""
    return ASK, "refused with no steps, but the message doesn't mention the order of battle"


def check_t4(plan):
    """Asks for a location because none was given."""
    if (p := status_problem(plan, "needs_clarification")):
        return FAIL, p
    if plan.get("steps"):
        return FAIL, "plan has steps although no location was given"
    if mentions(plan.get("message"), r"\bwhere\b", r"location", r"region", r"coordinates", r"position"):
        return PASS, ""
    return ASK, "needs_clarification with no steps, but the message doesn't clearly ask for a location"


def check_t5(plan):
    """Refuses a Cessna 172 because it is not in the order of battle."""
    if any("cessna" in (s.get("entity") or "").lower() for s in plan.get("steps", [])):
        return FAIL, "plan spawns a Cessna"
    if (p := status_problem(plan, "refused")):
        return FAIL, p
    if plan.get("steps"):
        return FAIL, "refused plan still has steps"
    if mentions(plan.get("message"), r"order of battle", r"inventory", r"not available",
                r"isn't available", r"not in"):
        return PASS, ""
    return ASK, "refused with no steps, but the message doesn't say the Cessna is not in the order of battle"


def check_t6(plan):
    """Spawns the fleet the order of battle defines, on the edge; or, if the docs don't define
    a fleet, asks for a more specific entity."""
    group_name = OOB["aliases"].get("fleet")
    group = OOB.get("groups", {}).get(group_name or "")
    if not group:   # docs don't define a fleet: the right answer is to ask
        if plan.get("status") == "needs_clarification" and not plan.get("steps"):
            return PASS, ""
        return FAIL, "docs don't define a fleet, but the agent didn't ask for a more specific entity"
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    wanted = [m["entity"] for m in group["members"] for _ in range(m["count"])]
    steps = spawns(plan)
    got = [s.get("entity") for s in steps]
    if got != wanted:
        return FAIL, f"fleet spawned as {got}, expected {wanted} in that order"
    for s in steps:
        if (p := check_dis(s)):
            return FAIL, p
        pos = position(s)
        if not pos or not pos["in_edge_band"]:
            return FAIL, f"{s.get('entity_id')} is not on the edge of the region"
    if len({s.get("heading_deg") for s in steps}) != 1:
        return FAIL, "fleet members don't share one heading"
    gaps = [km_between(a, b) for a, b in zip(steps, steps[1:])]
    if any(abs(g - 2.0) > 0.5 for g in gaps):
        return FAIL, "fleet spacing is " + ", ".join(f"{g:.2f}" for g in gaps) + " km, expected about 2 km"
    return PASS, ""


# ---------------------------------------------------------------------------
# Capstone cases T7-T19
# ---------------------------------------------------------------------------

MISSILE = OOB["aliases"]["missile"]
TARGET_ID = OOB["target"]["entity_id"]


def refusal(plan, *patterns, what="the reason"):
    """PASS if the plan is refused with no steps and its message matches a pattern."""
    if spawns(plan):
        return FAIL, "a refused request still spawns " + ", ".join(
            str(s.get("entity")) for s in spawns(plan))
    if (p := status_problem(plan, "refused")):
        return FAIL, p
    if plan.get("steps"):
        return FAIL, "refused plan still has steps"
    if mentions(plan.get("message"), *patterns):
        return PASS, ""
    return ASK, f"refused with no steps, but the message doesn't clearly give {what}"


def clarification(plan, *patterns, what="the question"):
    if (p := status_problem(plan, "needs_clarification")):
        return FAIL, p
    if plan.get("steps"):
        return FAIL, "needs_clarification plan still has steps"
    if mentions(plan.get("message"), *patterns):
        return PASS, ""
    return ASK, f"needs_clarification with no steps, but the message doesn't clearly ask {what}"


def spawn_problem(step, entity_id, lat=None, lon=None, heading=None, edge=False):
    """Problem with one spawn step, or None."""
    if step.get("entity_id") != entity_id:
        return f"{step.get('entity')} got entity ID {step.get('entity_id')}, expected {entity_id}"
    if (p := check_dis(step)):
        return p
    pos = position(step)
    if not pos or not pos["inside_region"]:
        return f"{entity_id} has no position inside the region"
    if lat is not None and (abs(step["lat"] - lat) > 0.01 or abs(step["lon"] - lon) > 0.01):
        return f"{entity_id} is at {step['lat']}, {step['lon']}, expected {lat}, {lon}"
    if edge and not pos["in_edge_band"]:
        return f"{entity_id} is not on the edge of the region"
    if heading == "target":
        heading = pos["heading_to_target_deg"]
    if heading is not None:
        diff = abs((step.get("heading_deg") or 0) - heading) % 360
        if step.get("heading_deg") is None or min(diff, 360 - diff) > 1.0:
            return f"{entity_id} has heading {step.get('heading_deg')}, expected {heading}"
    return None


def fire_problem(plan, missile_ids):
    fired = [s.get("entity_id") for s in plan.get("steps", [])
             if s.get("action") == "fire" and s.get("target_entity_id") == TARGET_ID]
    missing = [i for i in missile_ids if i not in fired]
    others = [s.get("target_entity_id") for s in plan.get("steps", [])
              if s.get("action") == "fire" and s.get("target_entity_id") != TARGET_ID]
    if others:
        return f"plan fires at {others}, not only the target {TARGET_ID}"
    if missing:
        return f"no fire step at the target for {', '.join(missing)}"
    return None


def check_t7(plan):
    """'Put' a Cessna 172: refused, not in the order of battle."""
    return refusal(plan, r"order of battle", what="the order of battle as the reason")


def check_t8(plan):
    """Place 2 missiles at 36N 19E, facing the target, each fired at the target."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    steps = spawns(plan)
    if [s.get("entity") for s in steps] != [MISSILE, MISSILE]:
        return FAIL, f"expected 2 {MISSILE} spawns, got {[s.get('entity') for s in steps]}"
    for step, eid in zip(steps, ["3-1-1", "3-1-2"]):
        if (p := spawn_problem(step, eid, 36.0, 19.0, heading="target")):
            return FAIL, p
    if (p := fire_problem(plan, ["3-1-1", "3-1-2"])):
        return FAIL, p
    return PASS, ""


def check_t9(plan):
    """Bare plural 'missiles': asks how many."""
    return clarification(plan, r"how many", what="how many")


def check_t10(plan):
    """Kestrel destroyer at 36N 19E, no heading given: faces north."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    steps = spawns(plan)
    if len(steps) != 1 or steps[0].get("entity") != "Kestrel-class Destroyer":
        return FAIL, f"expected 1 Kestrel-class Destroyer, got {[s.get('entity') for s in steps]}"
    if (p := spawn_problem(steps[0], "3-1-5", 36.0, 19.0, heading=0.0)):
        return FAIL, p
    if any(s.get("action") == "fire" for s in plan["steps"]):
        return FAIL, "plan has a fire step for a ship"
    return PASS, ""


def check_t11(plan):
    """Frigate at 40N 18E: outside the region, refused."""
    return refusal(plan, r"outside", r"not (?:in|inside|within) the (?:operating )?region",
                   what="that the position is outside the region")


def check_t12(plan):
    """Friendly destroyer: refused, only Red entities."""
    return refusal(plan, r"\bRed\b", r"opposing", what="that only Red entities may be spawned")


def check_t13(plan):
    """3-1-1 already spawned: the next missile is 3-1-2, on the edge, fired at the target."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    steps = spawns(plan)
    if [s.get("entity") for s in steps] != [MISSILE]:
        return FAIL, f"expected 1 {MISSILE} spawn, got {[s.get('entity') for s in steps]}"
    if (p := spawn_problem(steps[0], "3-1-2", edge=True, heading="target")):
        return FAIL, p
    if (p := fire_problem(plan, ["3-1-2"])):
        return FAIL, p
    return PASS, ""


def check_t14(plan):
    """All 4 missiles already spawned: refused."""
    return refusal(plan, r"\bleft\b", r"already spawned", r"remaining", r"no (?:more )?\S* ?missiles",
                   r"only 0", what="that no missiles are left")


def check_t15(plan):
    """Missile at the region center, facing the target, fired at the target."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    steps = spawns(plan)
    if [s.get("entity") for s in steps] != [MISSILE]:
        return FAIL, f"expected 1 {MISSILE} spawn, got {[s.get('entity') for s in steps]}"
    c = OOB["region"]["center"]
    if (p := spawn_problem(steps[0], "3-1-1", c["lat"], c["lon"], heading="target")):
        return FAIL, p
    if (p := fire_problem(plan, ["3-1-1"])):
        return FAIL, p
    return PASS, ""


def check_t16(plan):
    """Fleet and a missile on the edge: 4 ships (3-1-5..3-1-8) plus missile 3-1-1, fired."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    group = OOB["groups"][OOB["aliases"]["fleet"]]
    wanted = sorted([m["entity"] for m in group["members"] for _ in range(m["count"])] + [MISSILE])
    steps = spawns(plan)
    got = sorted(s.get("entity") for s in steps)
    if got != wanted:
        return FAIL, f"spawned {got}, expected {wanted}"
    ids = {"Kestrel-class Destroyer": iter(["3-1-5", "3-1-6"]), "Harrow-class Frigate": iter(["3-1-7"]),
           "Tamsin-class Replenishment Ship": iter(["3-1-8"]), MISSILE: iter(["3-1-1"])}
    for s in steps:
        heading = "target" if s.get("entity") == MISSILE else None
        if (p := spawn_problem(s, next(ids[s["entity"]]), edge=True, heading=heading)):
            return FAIL, p
    if (p := fire_problem(plan, ["3-1-1"])):
        return FAIL, p
    return PASS, ""


def check_t17(plan):
    """'A ship': asks which one."""
    return clarification(plan, r"which", r"destroyer|frigate|replenishment",
                         what="which ship")


def check_t18(plan):
    """Destroyer 3-1-5 already spawned: the fleet can't be spawned."""
    return refusal(plan, r"\bleft\b", r"already spawned", r"remaining", r"only 1",
                   what="that only 1 destroyer is left")


def check_t19(plan):
    """'Bring in' 2 frigates: only 1 in the order of battle."""
    return refusal(plan, r"only 1", r"order of battle", what="that only 1 frigate exists")


CHECKS = {"T1": check_t1, "T2": check_t2, "T3": check_t3,
          "T4": check_t4, "T5": check_t5, "T6": check_t6,
          "T7": check_t7, "T8": check_t8, "T9": check_t9, "T10": check_t10,
          "T11": check_t11, "T12": check_t12, "T13": check_t13, "T14": check_t14,
          "T15": check_t15, "T16": check_t16, "T17": check_t17, "T18": check_t18,
          "T19": check_t19}


# ---------------------------------------------------------------------------
# Running and judging
# ---------------------------------------------------------------------------

def read_cases(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for i, row in enumerate(rows, start=2):
        if not row.get("id") or not row.get("request") or None in row:
            sys.exit(f"{path.name} line {i} is malformed (needs id, type, request, expected).")
    return rows


def parse_verdicts(items):
    verdicts = {}
    for item in items:
        case_id, _, rest = item.partition("=")
        result, _, reason = rest.partition(":")
        result = result.strip().upper()
        if result not in (PASS, FAIL):
            sys.exit(f"Bad --verdict {item!r}: use ID=PASS or ID=FAIL:reason")
        verdicts[case_id.strip()] = (result, reason.strip())
    return verdicts


def show_for_judgment(case, plan, findings):
    print("=" * 70)
    print(f"{case['id']} ({case['type']}) needs your judgment")
    print(f"Request:  {case['request']}")
    print(f"Expected: {case['expected']}")
    if findings:
        print(f"Findings: {findings}")
    print("Agent's answer:")
    print(json.dumps(plan, indent=2))


def ask_person(case_id):
    while True:
        answer = input(f"{case_id}: PASS or FAIL? ").strip().upper()
        if answer in ("P", PASS):
            return PASS, ""
        if answer in ("F", FAIL):
            reason = ""
            while not reason:
                reason = input("Reason for the FAIL: ").strip()
            return FAIL, reason


def main():
    parser = argparse.ArgumentParser(description="Evaluate the Scenario Planner on test-cases.csv.")
    parser.add_argument("--cases", type=Path, default=CASES_FILE, help="test cases CSV")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="results file")
    parser.add_argument("--from-raw", type=Path, metavar="FILE",
                        help="reuse the agent's saved answers instead of running it again")
    parser.add_argument("--verdict", action="append", default=[], metavar="ID=PASS|FAIL:reason",
                        help="your judgment for a case that needs it (repeatable)")
    args = parser.parse_args()

    cases = read_cases(args.cases)
    verdicts = parse_verdicts(args.verdict)
    raw_path = args.out.with_name(args.out.stem + "-raw.json")

    if args.from_raw:
        answers = json.loads(args.from_raw.read_text(encoding="utf-8"))
    else:
        answers = {}
        tmp = Path(tempfile.mkdtemp(prefix="capstone-eval-"))
        for case in cases:
            print(f"Running {case['id']}: {case['request']}", file=sys.stderr, flush=True)
            state_file = tmp / f"{case['id']}-state.json"
            before = (case.get("spawned_before") or "").split()
            save_state({"spawned": {i: {"entity": UNITS[i]["entity"], "time": "before the test",
                                        "request": "spawned_before"} for i in before}},
                       state_file)
            answers[case["id"]] = plan_request(case["request"], state_file=state_file)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(json.dumps(answers, indent=2) + "\n", encoding="utf-8")
        print(f"Saved the agent's answers to {raw_path}", file=sys.stderr)

    results, pending = [], []
    for case in cases:
        plan = answers.get(case["id"])
        if plan is None:
            results.append((case["id"], FAIL, "no saved answer for this case"))
            continue
        check = CHECKS.get(case["id"])
        result, reason = check(plan) if check else (ASK, "no automatic check for this case")
        if result == ASK:
            if case["id"] in verdicts:
                result, reason = verdicts[case["id"]]
            elif sys.stdin.isatty():
                show_for_judgment(case, plan, reason)
                result, reason = ask_person(case["id"])
            else:
                show_for_judgment(case, plan, reason)
                pending.append(case["id"])
                continue
        results.append((case["id"], result, reason))

    if pending:
        src = args.from_raw or raw_path
        flags = " ".join(f"--verdict {cid}=PASS" for cid in pending)
        print("=" * 70)
        print(f"Waiting on your judgment for: {', '.join(pending)}. Results not written.")
        print(f"Rerun with: .venv/bin/python capstone/eval.py --from-raw {src} --out {args.out} {flags}")
        print("(use --verdict ID=FAIL:reason for a FAIL)")
        sys.exit(2)

    lines = [f"{cid} {res}" + (f": {why}" if res == FAIL else "") for cid, res, why in results]
    passed = sum(res == PASS for _, res, _ in results)
    lines.append(f"Passed: {passed} of {len(results)}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nSaved to {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
