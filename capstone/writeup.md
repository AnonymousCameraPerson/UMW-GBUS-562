## What I Built
My capstone tool is a Scenario Planner agent for a DIS modeling and simulation environment. The Agentic Scenario Service calls it through an MCP server with a free-text spawn request. A code guardrail checks the request against the order of battle, and the agent uses RAG to search the order of battle, unit definitions and DIS notes. It returns a cited JSON plan, which is ready for approval, refused, or a question back. It started as a copy of my Week 6 agent and changed a lot as I built it. I switched it to Claude Haiku 5.5 after my Week 7 comparison showed it passed every test case for a fraction of the cost, and added a run log of tokens and seconds for every request. I narrowed it to Red entities only, made coordinate spawns face north when no heading is given, and added altitude and speed to every spawn step. I also gave it a spawn record, so entity IDs and counts are used up across requests instead of resetting each time.

## Why This Approach
Techniques: Agent, RAG, MCP server. An agent handles user input, decides what to look up, which tools to call and in what order, and when it has enough to answer. RAG is for looking in the scenario's documents, to find the current list of available entities, what a fleet is and other scenario definitions, and DIS information about the entities. It is especially useful for a large selection of entities. The MCP server is for allowing the agentic scenario service to send the user input to and receive the plan from the capstone agent.
Human oversight: Approval required. After a user makes a request, the agent sets up the plan and then asks for the user's approval. The reason this is the right level for the job is because if there is an error, the user can see the plan and reject it. When running a critical scenario, especially with this tool being in its early stages, it is important not to let any mistakes occur. A user can look over the plan before it is implemented, letting the scenario run smoothly and correctly.

## Business Case
Who uses it: I will use this tool at the company I work for. Eventually, our client will be able to use it daily for scenario testing.
Problem: Time. Today, testing scenarios like these is a lengthy process. Modeling and simulation has been around for a while, but there is still so much advancement that can be done. Scenario testing is not easy, and there aren't existing tools like the ones we are creating. Our tools will make testing quicker and more efficient, allowing us to analyze scenarios, discovering what will work, what can be improved, and what are poor tactics.
Model: Claude Haiku 5.5
Prices used: $0.10 per million input tokens. $0.50 per million output tokens.
Cost per run: $0.001514.
Monthly volume: 200
Monthly cost: $0.30

## Example Run
{
    "timestamp": "2026-12-09T18:22:38+00:00",
    "model": "claude-haiku-5-5",
    "input": "Put 2 Kestrel-class Destroyers on the edge of the region.",
    "output": {
        "status": "ok",
        "message": "No edge was named, so I used the default north edge of the region. Two Kestrel-class Destroyers will be placed on the north edge at 37.95N, 18.5E and 37.95N, 18.523E (2 km apart), both at heading 180 toward the region center, at cruise speed 9 m/s.",
        "steps": [
            {
                "action": "spawn",
                "entity": "Kestrel-class Destroyer",
                "entity_id": "3-1-5",
                "dis_entity_type": "1.3.45.4.1.0.0",
                "dis_force_id": 2,
                "lat": 37.95,
                "lon": 18.5,
                "altitude_m": 0,
                "heading_deg": 180,
                "speed_mps": 9,
                "target_entity_id": null
            },
            {
                "action": "spawn",
                "entity": "Kestrel-class Destroyer",
                "entity_id": "3-1-6",
                "dis_entity_type": "1.3.45.4.1.0.0",
                "dis_force_id": 2,
                "lat": 37.95,
                "lon": 18.523,
                "altitude_m": 0,
                "heading_deg": 180,
                "speed_mps": 9,
                "target_entity_id": null
            }
        ],
        "citations": [
            "order-of-battle.json :: entities + aliases + entity_rules",
            "order-of-battle.json :: region",
            "order-of-battle.json :: entity_id_assignment",
            "unit-definitions.json :: entity 3-1-5 (Kestrel-class Destroyer)",
            "unit-definitions.json :: entity 3-1-6 (Kestrel-class Destroyer)",
            "dis-reference.md :: Location and Orientation"
        ],
        "requires_approval": true,
        "model": "claude-haiku-5-5",
        "guardrail": {
            "tripped": false,
            "ask": null,
            "requested": {
                "Kestrel-class Destroyer": 2
            },
            "reason": "all requested entities are Red, in the order of battle and in sufficient numbers"
        },
        "recorded_entity_ids": [
            "3-1-5",
            "3-1-6"
        ]
    },
    "input_tokens": 21301,
    "output_tokens": 1348,
    "seconds": 7.22
}

## Reflection
Failed run: 2026-12-09T16:53:58+00:00
What went wrong: The request "Spawn a ship at 36N 19E." was refused with the message "\"ship\" is not in the order of battle." That answer was wrong and misleading: the order of battle does have ships (the Kestrel-class Destroyer, Harrow-class Frigate and Tamsin-class Replenishment Ship), so the request wasn't asking for something that doesn't exist, it was just too vague. The tool should have asked which ship was meant. It happened in the input guardrail, before Claude was ever called: the guardrail deliberately left the word "ship" out of its word list because it doesn't name one entity, and it treated any word it couldn't match as "not in the order of battle."
How I fixed it: I changed the guardrail so that a word fitting more than one entity is treated as ambiguous instead of unknown. That covers a word shared by several entity names, or a general word like "ship," "vessel," "warship" or "boat." For those, the tool now asks the user which entity they mean instead of refusing.
Fixed run: 2026-12-09T16:55:53+00:00

Showcase permission: No