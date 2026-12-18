"""Plain-Python diagnostic tools over a fleet of BMCs. The MCP server exposes
these one-to-one; tests call them directly.

The fleet comes from BMCDIAG_FLEET:
  * a folder with one mockup folder per node (from `bmcdiag make-fleet`), or
  * a comma-separated list of Redfish URLs (node name = URL), or
  * unset: a simulated 32-node fleet (seed 0) built in memory.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from .checks import fleet_outliers, rollup_check, rule_checks
from .collect import collect
from .simulate import golden_manifest, golden_tree, make_fleet
from .transport import DirTransport, HttpTransport, RedfishError, TreeTransport

SEVERITIES = {"Critical": 2, "Warning": 1, "OK": 0}


class ToolError(Exception):
    """Bad input; shown to the model so it can correct the call."""


@lru_cache(maxsize=1)
def _fleet() -> tuple[dict[str, dict], dict]:
    gold = golden_tree()
    manifest = golden_manifest(gold)
    src = os.environ.get("BMCDIAG_FLEET", "").strip()
    snaps = {}
    if not src:
        fleet, _ = make_fleet(32, 0.35, 0, gold)
        for node, tree in fleet.items():
            snaps[node] = collect(TreeTransport(tree), node)
    elif src.startswith("http"):
        for url in [u.strip() for u in src.split(",") if u.strip()]:
            snaps[url] = collect(HttpTransport(url), url)
    else:
        for d in sorted(Path(src).iterdir()):
            if (d / "index.json").is_file():
                snaps[d.name] = collect(DirTransport(d), d.name)
    return snaps, manifest


def reset_cache() -> None:
    _fleet.cache_clear()


def _snap(node: str) -> dict:
    snaps, _ = _fleet()
    if node not in snaps:
        names = list(snaps)
        raise ToolError(f"Unknown node '{node}'. Known nodes: {', '.join(names[:10])}"
                        + (f" ... ({len(names)} total)" if len(names) > 10 else ""))
    return snaps[node]


def list_nodes() -> list[dict]:
    snaps, _ = _fleet()
    out = []
    for node, s in snaps.items():
        sysd = s["systems"][0] if s["systems"] else {}
        out.append({"node": node, "power_state": sysd.get("power_state"),
                    "health_rollup": (sysd.get("status") or {}).get("health_rollup")})
    return out


def run_diagnostics(node: str) -> dict:
    s = _snap(node)
    _, manifest = _fleet()
    findings = rollup_check(s) + rule_checks(s, manifest)
    return {"node": node, "result": "FAIL" if findings else "PASS", "findings": findings}


def fleet_scan(include_outliers: bool = True) -> dict:
    snaps, manifest = _fleet()
    findings = [f for s in snaps.values() for f in rule_checks(s, manifest)]
    if include_outliers:
        findings += fleet_outliers(list(snaps.values()))
    by_node: dict[str, list] = {}
    for f in findings:
        by_node.setdefault(f["node"], []).append(f)
    return {"nodes_checked": len(snaps), "nodes_with_findings": len(by_node),
            "critical": sum(f["severity"] == "critical" for f in findings),
            "warning": sum(f["severity"] == "warning" for f in findings),
            "by_node": by_node}


def sensor_readings(node: str, name_contains: str | None = None) -> list[dict]:
    s = _snap(node)
    q = (name_contains or "").lower()
    return [{"id": x["id"], "name": x["name"], "reading": x["reading"], "units": x["units"],
             "thresholds": x["thresholds"], "health": x["status"]["health"]}
            for x in s["sensors"]
            if not q or q in (x["id"] or "").lower() or q in (x["name"] or "").lower()]


def event_log(node: str, min_severity: str = "Warning") -> list[dict]:
    if min_severity not in SEVERITIES:
        raise ToolError("min_severity must be one of: Critical, Warning, OK")
    s = _snap(node)
    floor = SEVERITIES[min_severity]
    return [e for e in s["log_entries"] if SEVERITIES.get(e["severity"], 0) >= floor]


def firmware_inventory() -> dict:
    snaps, manifest = _fleet()
    rows = []
    for node, s in snaps.items():
        bmc = s["managers"][0]["firmware_version"] if s["managers"] else None
        bios = s["systems"][0]["bios_version"] if s["systems"] else None
        rows.append({"node": node, "bmc_firmware": bmc, "bios_version": bios,
                     "matches_golden": bmc == manifest["bmc_firmware"] and bios == manifest["bios_version"]})
    return {"golden": {"bmc_firmware": manifest["bmc_firmware"], "bios_version": manifest["bios_version"]},
            "mismatched": [r for r in rows if not r["matches_golden"]],
            "nodes_checked": len(rows)}


__all__ = ["ToolError", "RedfishError", "list_nodes", "run_diagnostics", "fleet_scan",
           "sensor_readings", "event_log", "firmware_inventory", "reset_cache"]
