## What I Built
I built an agent for a modeling and simulation environment that communicates with an existing agent via an MCP server. The agent I just build uses a RAG system to look up information in the environment's source documents for scenario building. A user tells the existing agent, called the agentic scenario service, what entities it wants to spawn into the environment and where. The agent I built looks up available entities using the RAG tool and determines if what the user requested exists. It uses the RAG tool to retrieve information about the entities and returns necessary information to the agentic scenario service so that it can run the scenario in the environment that the user requested. I ran six test cases that included two Typical, two Edge Cases, one Should Refuse, and one Guardrail. The evaluation program ran every case through the tool with automatic checks against the source documents, asking me when a case needed my judgment. All 6 tests passed. My guardrail is an input guardrail that checks the requested entities and their quantities against the order of battle before the model sees the request to avoid ever allowing the agentic scenario service to attempt to spawn in nonexistent entities. All 6 tests passed for the guardrail.

## Why This Approach
Tool tested: Capstone
Guardrail: Input. Code checks the prompt before it reaches the agent. It checks the entity that the user says to spawn in to make sure that it exists in the order of battle and that there are enough entities to be spawned as requested. If it doesn't exist in the order of battle or the user requests more than are available, the request is blocked. The agent is not called and the user receives a message that tells them the problem and lists the entities from the order of battle to them.

## Example Run
T1 PASS
T2 PASS
T3 PASS
T4 PASS
T5 PASS
T6 PASS
Passed: 6 of 6

## Reflection
First evaluation: 6 of 6
After the guardrail: 6 of 6
Next fix: None. The next case I'd add is one in which the user requests an entity that doesn't exist in the order of battle and at the same time doesn't use recognizable language to tell the agent to spawn in an entity. For example, "Put a Cessna 172 in the region." names an entity that isn't in the order of battle and uses the word 'put', which my tool currently doesn't recognize. Because of this, the guardrail doesn't catch nonexistent entity error and only the agent's prompt stops it.