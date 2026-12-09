# UMW-GBUS-562
Repository for GBUS 562 (AI Language Models)

## About
This repository holds materials created for GBUS 562: AI Language Models at the University of Mary Washington (UMW). Materials are organized into folders by week.

## Weekly Work
1. week-01
   - [Connect Four](week-01/connect-four.html): a single-page browser game of Connect Four. Play against a computer opponent with three difficulty levels, or switch to two-player mode to take turns with a friend on the same screen.
2. week-02
   - [Prompt Lab](week-02/prompt-lab.html): a web app for testing prompts against Claude, built with Claude Code.
3. week-03
   - Week 3: a [RAG tool](week-03/ask.py) that answers questions from Copperline Manufacturing's finance documents, built with Claude Code.
4. week-04
   - Week 4: an [AI agent](week-04/agent.py) that prepares replies to HR emails using tools from an [MCP server](week-04/hr_mcp_server.py), built with Claude Code. It works for any organization folder (`--org`): [Hartwell Foods](week-04/hartwell-hr/) and [Ridgeline Hotels](week-04/ridgeline-hotels/), with seven [Ridgeline runs](week-04/runs/) and a [write-up](week-04/writeup.md).
5. week-05
   - Week 5: a team of AI agents that prepares a company's response to supplier emails, built with Claude Code. A supply analyst, two writers, and a reviewer are coordinated either by a fixed-order [pipeline](week-05/pipeline.py) or by an [orchestrator](week-05/orchestrator.py) agent that chooses which specialists to call. It works for any company folder (`--org`): [Brookfield Bikes](week-05/brookfield-bikes/) and [Copperline Coffee](week-05/copperline-coffee/), with eight [Copperline runs](week-05/runs/) (each of its four supplier emails under both coordinators) the saved [drafts](week-05/drafts/), and a [write-up](week-05/writeup.md).
6. week-06
   - Week 6: a [Scenario Planner agent](week-06/agent.py) for a DIS modeling and simulation environment, built with Claude Code. It takes a spawn or fire request from an Agentic Scenario Service, searches the scenario's [order of battle, unit definitions and DIS notes](week-06/sim-docs/) with [RAG](week-06/rag.py), and returns an ordered JSON plan (or a refusal or a question) for approval. The service can call it as a tool through an [MCP server](week-06/mcp_server.py). An input [guardrail](week-06/guardrail.py), enforced in code before Claude sees the request, blocks requests to spawn entities that aren't in the order of battle or in larger numbers than it lists. An [evaluation program](week-06/eval.py) runs the [test cases](week-06/test-cases.csv) and judges each PASS or FAIL, asking a person when a case needs judgment, with results before ([eval-1](week-06/runs/eval-1.txt)) and after ([eval-2](week-06/runs/eval-2.txt)) the guardrail.
7. week-07
   - Week 7: a [model comparison program](week-07/compare.py) that runs every Week 6 [test case](week-06/test-cases.csv) on each model in [prices.csv](week-07/prices.csv), judges each PASS or FAIL with the Week 6 checks, logs one JSON line per case per model to [compare.jsonl](week-07/runs/compare.jsonl) (tokens and seconds summed over every Claude call, prompt caching off), and prints each model's pass count, average cost per run and average seconds side by side.
8. capstone
   - Capstone: a [Scenario Planner](capstone/README.md) for a DIS modeling and simulation environment, built with Claude Code. An Agentic Scenario Service sends it a request to spawn Red entities, through an [MCP server](capstone/mcp_server.py) or a local [web app](capstone/web_app.py). A code [guardrail](capstone/guardrail.py) checks the request, then a Claude Haiku 5.5 [agent](capstone/agent.py) searches the scenario's [documents](capstone/sim-docs/) with [RAG](capstone/rag.py) and returns a cited plan for a person to approve, while a [spawn record](capstone/state.py) tracks which entities are used up. It includes 19 [test cases](capstone/test-cases.csv) with an [evaluation program](capstone/eval.py), a [run log](capstone/runs/log.jsonl), a [demo video](capstone/demo.mov) and a [write-up](capstone/writeup.md).
