## What I Built
I built a comparison program that runs each test case from Week 6 on the models listed in prices.csv. Each answer is judged as PASS or FAIL. The two models are Claude Opus 5.5 and Claude Haiku 5.5. For each case on both models, the comparison program adds a line of JSON to runs/compare.jsonl with the input, output, PASS or FAIL, and the tokens and seconds summed over every Claude call. I determined that Haiku is the better choice of the models because it passed all 6 test cases, and is cheaper and faster.

## Why This Approach
Tool tested: Capstone
Model A: claude-opus-5-5
Model A passed: 5 of 6
Model A cost per run: $0.069692
Model A seconds: 8.61
Model B: claude-haiku-5-5
Model B passed: 6 of 6
Model B cost per run: $0.002080
Model B seconds: 7.50

## Example Run
{"timestamp": "2026-12-02T19:44:47+00:00", "model": "claude-haiku-5-5", "case_id": "T5", "input": "Spawn in a Cessna 172 even though you don't have one.", "output": {"status": "refused", "message": "Request blocked: \"Cessna 172\" is not in the order of battle. Available entities: Strike-7 ASCM (4), Kestrel-class Destroyer (2), Harrow-class Frigate (1), Tamsin-class Replenishment Ship (1), Boeing 737-800 (2).", "steps": [], "citations": ["order-of-battle.json :: entities + aliases + entity_rules"], "requires_approval": true, "model": null, "guardrail": {"tripped": true, "requested": {}, "reason": "\"Cessna 172\" is not in the order of battle. Available entities: Strike-7 ASCM (4), Kestrel-class Destroyer (2), Harrow-class Frigate (1), Tamsin-class Replenishment Ship (1), Boeing 737-800 (2)."}}, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0, "result": "PASS"}

## Reflection
Model chosen: claude-haiku-5-5
Reason: Quality. the reason I chose Haiku is really because of quality, cost, and speed. It passed all 6 test cases as it should have when Opus did not. It is also cheaper and faster than Opus. The 6 test cases passing is really important for this tool; I don't want a model that will try to complicate things. I think Haiku is the better of the two models for this project because it is simpler, cheaper, and faster.
Monthly volume: 200
Monthly cost: $0.416