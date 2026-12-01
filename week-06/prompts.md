## Evaluation prompt
Now build an evaluation program in the week-06 folder that runs every case for test-cases.csv through your tool and decides PASS or FAIL for each. Where a case needs my judgment, have the program show me the answer and ask me. Pin this output format, because it's what's checked: one line per case that starts with the case's id followed by PASS or FAIL (with a reason after a FAIL), and a last line that says Passed: N of M. Save the output to week-06/runs/eval-1.txt.
## Guardrail prompt
Now let's create the guardrail. I think the guardrail should be for entities or things that a user says to spawn that arent in the order of battle. It should an
  input guardrail, it checks a request before the model sees it. It will be enforced in the code, not in the prompt. It should check for what the user asks to spawn
  in, check in the order of battle and see if it is listed there and there are enough entities. If it doesn't find a match, it should not go through with it. It
  should tell the user the problem. Add this guardrail to the tool. Then run your evaluation again and save the output to week-06/runs/eval-2.txt. Tell me your plan
  first, though, before you add it and run the evaluation and such.