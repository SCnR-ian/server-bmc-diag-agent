"""MCP server exposing the Redfish diagnostic tools to any MCP client
(Claude Desktop, Claude Code, or another agent framework).

Run over stdio:
    python -m bmcdiag.mcp_server
Point it at real BMCs or a fleet folder with BMCDIAG_FLEET (see tools.py).
"""

from __future__ import annotations

import functools

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError

from . import tools


def _clean_errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (tools.ToolError, tools.RedfishError) as exc:
            raise MCPToolError(str(exc)) from None
    return wrapper


server = MCPServer(
    name="server-bmc-diag",
    instructions=(
        "Diagnostic tools that read server BMCs over Redfish. Start with fleet_scan or "
        "list_nodes, then drill into one node with run_diagnostics, sensor_readings or "
        "event_log. Answer only from tool results and quote the node and component."
    ),
)


@server.tool(description="List every node with power state and BMC health roll-up.")
@_clean_errors
def list_nodes() -> list[dict]:
    return tools.list_nodes()


@server.tool(description="Run all single-node checks (sensor thresholds, component status, missing parts, firmware vs golden, critical log entries) on one node.")
@_clean_errors
def run_diagnostics(node: str) -> dict:
    return tools.run_diagnostics(node)


@server.tool(description="Check every node and compare readings across the fleet to catch values still inside thresholds but far from the other nodes. Returns findings grouped by node.")
@_clean_errors
def fleet_scan(include_outliers: bool = True) -> dict:
    return tools.fleet_scan(include_outliers)


@server.tool(description="Sensor readings with thresholds for one node; optional name filter such as 'Temp', 'Fan' or 'PS2'.")
@_clean_errors
def sensor_readings(node: str, name_contains: str | None = None) -> list[dict]:
    return tools.sensor_readings(node, name_contains)


@server.tool(description="SEL / BMC event-log entries for one node at or above a severity (Critical, Warning, OK).")
@_clean_errors
def event_log(node: str, min_severity: str = "Warning") -> list[dict]:
    return tools.event_log(node, min_severity)


@server.tool(description="BMC firmware and BIOS versions per node, compared with the golden versions.")
@_clean_errors
def firmware_inventory() -> dict:
    return tools.firmware_inventory()


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
