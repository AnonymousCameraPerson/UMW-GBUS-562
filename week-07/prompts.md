## Comparison prompt
Build a comparison program in week-07 so that it runs every test case on each model named in week-07/prices.csv and decides PASS or FAIL for each, the way our Week 6 evaluation did. Run it on both models, in one command or one model at a time. Pin this log run, because it's what's checked: for every case on every model, the program appends one line of JSON to week-07/runs/compare.jsonl with these fields: timestamp, model, case_id, input, output, input_tokens, output_tokens, seconds, result. The tokens and seconds are totals across every Claude call made for that case, and result is PASS or FAIL. Leave prompt caching off. It splits the token counts your cost figures rely on.
From your run log and prices.csv, for each model:
    passed: how many of its runs passed, as N of M;
    cost per run: the average over its runs of (input_tokens × input price + output_tokens × output price) ÷ 1,000,000, in dollars;
    seconds: the average seconds per run.
Print each of these side by side for me to see