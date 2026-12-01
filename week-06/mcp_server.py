"""MCP server that lets the Agentic Scenario Service call the Scenario Planner agent as a tool.

Usage (the Agentic Scenario Service, or any MCP client, starts it over stdio):
    .venv/bin/python week-06/mcp_server.py

Example MCP client config entry:
    "scenario-planner": {
      "command": "<repo>/.venv/bin/python",
      "args": ["<repo>/week-06/mcp_server.py"]
    }

It has one tool, plan_scenario_request(request). The tool runs agent.plan_request(),
which searches week-06/sim-docs/ with RAG and returns the ordered JSON plan (status,
message, steps, citations, requires_approval). The tool only plans: nothing is spawned.
stdout carries the MCP protocol, so all logging goes to stderr.
"""

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from agent import make_client, plan_request
from rag import DocIndex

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
            "is \"ok\" and it has been approved; otherwise show the message to the user."),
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

    return mcp


if __name__ == "__main__":
    create_server().run("stdio")
