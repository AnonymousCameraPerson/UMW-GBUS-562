"""Compare models on the Week 6 Scenario Planner test cases.

Usage (from the top of the repository):
    .venv/bin/python week-07/compare.py                              # every model in prices.csv
    .venv/bin/python week-07/compare.py --model claude-haiku-5-5     # one model at a time
    .venv/bin/python week-07/compare.py --summary                    # just print the comparison
    .venv/bin/python week-07/compare.py --from-raw week-07/runs/compare-raw.json \\
        --verdict claude-haiku-5-5:T3=PASS --verdict "claude-opus-5-5:T4=FAIL:no location asked"

What it does:
  1. Reads the models (and their prices) from week-07/prices.csv and the test cases from
     week-06/test-cases.csv.
  2. Runs every case on each model through week-06's plan_request() (input guardrail,
     then the RAG agent), the same way week-06/eval.py does. Prompt caching is off: no
     request sets cache_control, so every input token is billed at the plain input price.
     Every Claude call goes through a metered client that adds up input tokens, output
     tokens and seconds for that case. With server-side fallback the per-attempt counts in
     usage.iterations are summed, so a declined attempt is counted too. A case blocked by
     the guardrail makes no Claude call: 0 tokens, 0 seconds.
  3. Saves every answer to week-07/runs/compare-raw.json.
  4. Judges each answer PASS or FAIL with week-06/eval.py's automatic checks. When a check
     can't decide (ASK), it shows you the answer and asks, as Week 6 did. --verdict
     MODEL:ID=PASS or MODEL:ID=FAIL:reason answers in advance. With no terminal and no
     --verdict, it stops without logging and prints the command to rerun with --from-raw.
  5. Appends one JSON line per case per model to week-07/runs/compare.jsonl:
         timestamp, model, case_id, input, output, input_tokens, output_tokens, seconds, result
  6. Prints, side by side for each model, from the whole log and prices.csv:
         passed        N of M runs
         cost per run  average of (input_tokens x input price + output_tokens x output price) / 1,000,000
         seconds       average seconds per run
"""

import argparse
import csv
import importlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEEK6 = HERE.parent / "week-06"
sys.path.insert(0, str(WEEK6))

import agent  # noqa: E402  (week-06/agent.py)
from rag import DocIndex  # noqa: E402

week6_eval = importlib.import_module("eval")   # week-06/eval.py: its checks and helpers

PRICES_FILE = HERE / "prices.csv"
CASES_FILE = WEEK6 / "test-cases.csv"
RUNS_DIR = HERE / "runs"
LOG_FILE = RUNS_DIR / "compare.jsonl"
RAW_FILE = RUNS_DIR / "compare-raw.json"

PASS, FAIL, ASK = week6_eval.PASS, week6_eval.FAIL, week6_eval.ASK


# ---------------------------------------------------------------------------
# Metered client: counts tokens and seconds of every Claude call
# ---------------------------------------------------------------------------

class Meter:
    def __init__(self):
        self.input_tokens = self.output_tokens = 0
        self.seconds = 0.0
        self.calls = 0
        self.served_by = set()

    def add(self, response, seconds):
        self.calls += 1
        self.seconds += seconds
        self.served_by.add(response.model)
        usage = response.usage
        attempts = getattr(usage, "iterations", None) or [usage]
        for a in attempts:
            self.input_tokens += getattr(a, "input_tokens", 0) or 0
            self.output_tokens += getattr(a, "output_tokens", 0) or 0


class _MeteredMessages:
    def __init__(self, messages, meter):
        self._messages, self._meter = messages, meter

    def create(self, **params):
        if "cache_control" in params:
            sys.exit("Prompt caching must stay off, but a request set cache_control.")
        start = time.perf_counter()
        response = self._messages.create(**params)
        self._meter.add(response, time.perf_counter() - start)
        return response


class _MeteredBeta:
    def __init__(self, beta, meter):
        self.messages = _MeteredMessages(beta.messages, meter)


class MeteredClient:
    """Stands in for anthropic.Anthropic in agent.run_agent (which only calls
    client.beta.messages.create)."""

    def __init__(self, client, meter):
        self.beta = _MeteredBeta(client.beta, meter)


# ---------------------------------------------------------------------------
# Reading inputs
# ---------------------------------------------------------------------------

def read_prices(path=PRICES_FILE):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    prices = {}
    for i, row in enumerate(rows, start=2):
        try:
            prices[row["model"].strip()] = (float(row["input_per_million"]),
                                            float(row["output_per_million"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            sys.exit(f"{path.name} line {i} is malformed "
                     "(needs model, input_per_million, output_per_million).")
    return prices


def parse_verdicts(items):
    """MODEL:ID=PASS or MODEL:ID=FAIL:reason -> {(model, id): (result, reason)}"""
    verdicts = {}
    for item in items:
        key, _, rest = item.partition("=")
        model, _, case_id = key.rpartition(":")
        result, _, reason = rest.partition(":")
        result = result.strip().upper()
        if not model or not case_id or result not in (PASS, FAIL):
            sys.exit(f"Bad --verdict {item!r}: use MODEL:ID=PASS or MODEL:ID=FAIL:reason")
        verdicts[(model.strip(), case_id.strip())] = (result, reason.strip())
    return verdicts


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

def run_models(models, cases):
    client, index = agent.make_client(), DocIndex()
    runs = []
    for model in models:
        for case in cases:
            print(f"[{model}] {case['id']}: {case['request']}", file=sys.stderr, flush=True)
            meter = Meter()
            timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            plan = agent.plan_request(case["request"], model=model,
                                      client=MeteredClient(client, meter), index=index)
            others = meter.served_by - {model}
            if others:
                print(f"    note: part of this case was served by {', '.join(sorted(others))} "
                      "(server-side fallback)", file=sys.stderr)
            print(f"    {meter.calls} Claude calls, {meter.input_tokens} in / "
                  f"{meter.output_tokens} out tokens, {meter.seconds:.1f} s", file=sys.stderr)
            runs.append({"timestamp": timestamp, "model": model, "case_id": case["id"],
                         "input": case["request"], "output": plan,
                         "input_tokens": meter.input_tokens,
                         "output_tokens": meter.output_tokens,
                         "seconds": round(meter.seconds, 2)})
    return runs


def judge(runs, cases, verdicts):
    """Adds "result" (and "reason") to each run. Returns the runs still needing a person."""
    by_id = {c["id"]: c for c in cases}
    pending = []
    for run in runs:
        if run.get("result") in (PASS, FAIL):
            continue
        case = by_id.get(run["case_id"])
        check = week6_eval.CHECKS.get(run["case_id"])
        result, reason = check(run["output"]) if check else (ASK, "no automatic check for this case")
        if result == ASK:
            key = (run["model"], run["case_id"])
            if key in verdicts:
                result, reason = verdicts[key]
            elif sys.stdin.isatty():
                print(f"\nModel: {run['model']}")
                week6_eval.show_for_judgment(case, run["output"], reason)
                result, reason = week6_eval.ask_person(run["case_id"])
            else:
                print(f"\nModel: {run['model']}")
                week6_eval.show_for_judgment(case, run["output"], reason)
                pending.append(key)
                continue
        run["result"], run["reason"] = result, reason
    return pending


def append_log(runs):
    fields = ("timestamp", "model", "case_id", "input", "output",
              "input_tokens", "output_tokens", "seconds", "result")
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        for run in runs:
            f.write(json.dumps({k: run[k] for k in fields}) + "\n")


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def summarize(prices):
    if not LOG_FILE.exists():
        sys.exit(f"No run log yet at {LOG_FILE}.")
    rows = [json.loads(line) for line in LOG_FILE.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    models = [m for m in prices if any(r["model"] == m for r in rows)]
    if not models:
        sys.exit("The run log has no runs for the models in prices.csv.")

    cols = {}
    for m in models:
        mine = [r for r in rows if r["model"] == m]
        in_price, out_price = prices[m]
        cost = sum(r["input_tokens"] * in_price + r["output_tokens"] * out_price
                   for r in mine) / 1_000_000 / len(mine)
        passed = sum(r["result"] == PASS for r in mine)
        cols[m] = [f"{passed} of {len(mine)}", f"${cost:.6f}",
                   f"{sum(r['seconds'] for r in mine) / len(mine):.2f}"]

    labels = ["passed", "cost per run", "seconds"]
    w0 = max(len(s) for s in labels)
    widths = {m: max(len(m), *(len(v) for v in cols[m])) for m in models}
    lines = ["  ".join([" " * w0] + [m.rjust(widths[m]) for m in models])]
    for i, label in enumerate(labels):
        lines.append("  ".join([label.ljust(w0)] + [cols[m][i].rjust(widths[m]) for m in models]))
    print("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description="Compare models on the Week 6 test cases.")
    parser.add_argument("--model", action="append", metavar="MODEL",
                        help="run only this model from prices.csv (repeatable; default: all)")
    parser.add_argument("--from-raw", type=Path, metavar="FILE",
                        help="judge saved answers instead of calling Claude again")
    parser.add_argument("--verdict", action="append", default=[],
                        metavar="MODEL:ID=PASS|FAIL:reason",
                        help="your judgment for a case that needs it (repeatable)")
    parser.add_argument("--summary", action="store_true",
                        help="only print the comparison from the run log")
    args = parser.parse_args()

    prices = read_prices()
    if args.summary:
        summarize(prices)
        return

    cases = week6_eval.read_cases(CASES_FILE)
    verdicts = parse_verdicts(args.verdict)

    if args.from_raw:
        runs = json.loads(args.from_raw.read_text(encoding="utf-8"))
    else:
        models = args.model or list(prices)
        unknown = [m for m in models if m not in prices]
        if unknown:
            sys.exit(f"Not in prices.csv: {', '.join(unknown)}")
        runs = run_models(models, cases)
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        RAW_FILE.write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")
        print(f"Saved the answers to {RAW_FILE}", file=sys.stderr)

    pending = judge(runs, cases, verdicts)
    if pending:
        src = args.from_raw or RAW_FILE
        flags = " ".join(f"--verdict {m}:{cid}=PASS" for m, cid in pending)
        print("=" * 70)
        print("Waiting on your judgment for: "
              + ", ".join(f"{m} {cid}" for m, cid in pending) + ". Nothing was logged.")
        print(f"Rerun with: .venv/bin/python week-07/compare.py --from-raw {src} {flags}")
        print("(use --verdict MODEL:ID=FAIL:reason for a FAIL)")
        sys.exit(2)

    append_log(runs)
    print(f"Appended {len(runs)} lines to {LOG_FILE}\n", file=sys.stderr)
    for run in runs:
        print(f"{run['model']} {run['case_id']} {run['result']}"
              + (f": {run['reason']}" if run["result"] == FAIL else ""))
    print()
    summarize(prices)


if __name__ == "__main__":
    main()
