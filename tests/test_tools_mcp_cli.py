import asyncio
import json
import os
import sys

import pytest

from bmcdiag import cli, tools
from bmcdiag.collect import collect
from bmcdiag.transport import DirTransport

from conftest import ROOT


@pytest.fixture(autouse=True)
def simulated_fleet(monkeypatch):
    monkeypatch.delenv("BMCDIAG_FLEET", raising=False)
    tools.reset_cache()
    yield
    tools.reset_cache()


def test_tools_on_simulated_fleet():
    nodes = tools.list_nodes()
    assert len(nodes) == 32
    scan = tools.fleet_scan()
    assert scan["nodes_checked"] == 32 and scan["nodes_with_findings"] > 0
    node = next(iter(scan["by_node"]))
    assert tools.run_diagnostics(node)["result"] == "FAIL"
    assert tools.sensor_readings(node, "CPU1Temp")[0]["id"] == "CPU1Temp"
    inv = tools.firmware_inventory()
    assert inv["nodes_checked"] == 32


def test_tool_input_errors():
    with pytest.raises(tools.ToolError):
        tools.run_diagnostics("node999")
    with pytest.raises(tools.ToolError):
        tools.event_log("node000", "Severe")


def test_tools_on_http_fleet(redfish_server, monkeypatch, tmp_path):
    cli.main(["export-node", "--fault", "bmc_fw_mismatch", "--out", str(tmp_path / "a")])
    cli.main(["export-node", "--out", str(tmp_path / "b")])
    urls = [redfish_server(tmp_path / "a"), redfish_server(tmp_path / "b")]
    monkeypatch.setenv("BMCDIAG_FLEET", ",".join(urls))
    tools.reset_cache()
    inv = tools.firmware_inventory()
    assert [r["node"] for r in inv["mismatched"]] == [urls[0]]


def test_cli_exit_codes(tmp_path, capsys):
    assert cli.main(["export-node", "--out", str(tmp_path / "ok")]) == 0
    assert cli.main(["check", "--dir", str(tmp_path / "ok")]) == 0
    assert cli.main(["export-node", "--fault", "dimm_missing", "--out", str(tmp_path / "bad")]) == 0
    assert cli.main(["check", "--dir", str(tmp_path / "bad"), "--json"]) == 1
    out = capsys.readouterr().out
    findings = json.loads(out[out.index("["):])
    assert {f["component"] for f in findings} == {"memory:DIMM3", "memory:total"}


def test_cli_fleet_roundtrip(tmp_path):
    assert cli.main(["make-fleet", "--out", str(tmp_path), "--nodes", "12", "--seed", "3"]) == 0
    labels = json.loads((tmp_path / "labels.json").read_text())
    snap = collect(DirTransport(tmp_path / "node000"), "node000")
    assert snap["sensors"]
    rc = cli.main(["fleet", "--fleet-dir", str(tmp_path)])
    assert rc == (1 if labels else 0)


def test_mcp_server_over_stdio():
    from mcp import Client, StdioServerParameters

    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    env.pop("BMCDIAG_FLEET", None)
    params = StdioServerParameters(command=sys.executable, args=["-m", "bmcdiag.mcp_server"], env=env)

    async def go():
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert {"fleet_scan", "run_diagnostics", "event_log", "firmware_inventory"} <= names
            r = await c.call_tool("run_diagnostics", {"node": "node999"})
            assert r.is_error and "Unknown node" in r.content[0].text
            r = await c.call_tool("firmware_inventory", {})
            assert "golden" in r.content[0].text

    asyncio.run(go())
