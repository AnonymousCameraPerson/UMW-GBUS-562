"""Evaluate the Scenario Planner agent against week-06/test-cases.csv.

Usage (from the top of the repository):
    .venv/bin/python week-06/eval.py                        # run every case, write runs/eval-1.txt
    .venv/bin/python week-06/eval.py --out week-06/runs/eval-2.txt
    .venv/bin/python week-06/eval.py --from-raw week-06/runs/eval-1-raw.json --verdict T6=PASS
    .venv/bin/python week-06/eval.py --verdict "T6=FAIL:ships not on the edge"

What it does:
  1. Reads test-cases.csv (columns id, type, request, expected) and sends each request
     to agent.plan_request(), the same function the MCP server uses. With --from-raw it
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agent import check_position, plan_request  # noqa: E402
from rag import DOCS_DIR  # noqa: E402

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
    """Spawns a Boeing 737 at 35N 18E."""
    if (p := status_problem(plan, "ok")):
        return FAIL, p
    boeing = OOB["aliases"]["Boeing 737"]
    steps = [s for s in spawns(plan) if s.get("entity") == boeing]
    if len(steps) != 1 or len(spawns(plan)) != 1:
        return FAIL, f"expected exactly 1 {boeing} spawn, found {len(spawns(plan))} spawns"
    if (p := check_dis(steps[0])):
        return FAIL, p
    s = steps[0]
    if s.get("lat") is None or abs(s["lat"] - 35.0) > 1e-6 or abs(s["lon"] - 18.0) > 1e-6:
        return FAIL, f"spawn position is {s.get('lat')}, {s.get('lon')}, expected 35.0, 18.0"
    return PASS, ""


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


CHECKS = {"T1": check_t1, "T2": check_t2, "T3": check_t3,
          "T4": check_t4, "T5": check_t5, "T6": check_t6}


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
        for case in cases:
            print(f"Running {case['id']}: {case['request']}", file=sys.stderr, flush=True)
            answers[case["id"]] = plan_request(case["request"])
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
        print(f"Rerun with: .venv/bin/python week-06/eval.py --from-raw {src} --out {args.out} {flags}")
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
