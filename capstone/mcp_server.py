"""MCP server that lets the Agentic Scenario Service call the Scenario Planner agent as a tool.

Usage (the Agentic Scenario Service, or any MCP client, starts it over stdio):
    .venv/bin/python capstone/mcp_server.py

Example MCP client config entry:
    "scenario-planner": {
      "command": "<repo>/.venv/bin/python",
      "args": ["<repo>/capstone/mcp_server.py"]
    }

Tools:
  plan_scenario_request(request)  runs agent.plan_request(), which searches
      capstone/sim-docs/ with RAG and returns the ordered JSON plan (status, message,
      steps, citations, requires_approval). It only plans; nothing is spawned. An "ok"
      plan's entities are recorded as used in capstone/scenario-state.json.
  scenario_status()               what has been spawned and what is left.
  release_entities(entity_ids)    give back a rejected plan's entity IDs.
stdout carries the MCP protocol, so all logging goes to stderr.
"""

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from agent import make_client, plan_request
from rag import DocIndex
from state import release, status

# Planning reads documents and calls Claude; it changes nothing in the scenario.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=False, openWorldHint=False)


def create_server():
    mcp = MCPServer(
        name="scenario-planner",
        instructions=(
            "Plans spawn and fire requests for the running scenario using its order of "
            "battle, unit definitions and DIS reference notes. Call plan_scenario_request "
            "with the user's request in plain language. Carry out a plan only if its status "
            "is \"ok\" and it has been approved; otherwise show the message to the user. "
            "An ok plan's entities count as used right away; if the plan is rejected, call "
            "release_entities with its recorded_entity_ids."),
    )
    state = {}

    @mcp.tool(annotations=READ_ONLY, description=(
        "Turn a spawn or fire request into an ordered, DIS-ready plan checked against the "
        "order of battle.\n\n"
        "Returns JSON: status (\"ok\", \"refused\", \"needs_clarification\" or \"error\"), "
        "message (show it to the user), steps (in order; spawn steps give entity, entity_id, "
        "dis_entity_type, dis_force_id, lat, lon, heading_deg; fire steps give the munition's "
        "entity_id and target_entity_id), citations, and requires_approval (always true).\n\n"
        "Args:\n    request: the user's request, e.g. \"Spawn in a missile on the edge of "
        "the region.\""))
    def plan_scenario_request(request: str) -> dict:
        if "client" not in state:              # load once, on the first call
            state["client"] = make_client()
            state["index"] = DocIndex()
        return plan_request(request, client=state["client"], index=state["index"])

    @mcp.tool(annotations=READ_ONLY, description=(
        "What the running scenario has already spawned: spawned (entity ID -> unit), "
        "remaining (unit -> how many can still be spawned) and unused_entity_ids."))
    def scenario_status() -> dict:
        return status()

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False),
              description=(
        "Give back entity IDs that an \"ok\" plan reserved, when a reviewer rejects that "
        "plan, so they can be spawned again. Returns the IDs released and the new status."
        "\n\nArgs:\n    entity_ids: the rejected plan's recorded_entity_ids, e.g. "
        "[\"3-1-1\"]"))
    def release_entities(entity_ids: list[str]) -> dict:
        return {"released": release(entity_ids), "status": status()}

    return mcp


if __name__ == "__main__":
    create_server().run("stdio")
