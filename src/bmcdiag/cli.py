"""Command line.

    bmcdiag check --url http://127.0.0.1:8000        # live BMC / DMTF mockup server
    bmcdiag check --dir data/public-rackmount1        # mockup folder on disk
    bmcdiag fleet --fleet-dir fleet/                  # every node folder + fleet outliers
    bmcdiag make-fleet --out fleet/ --nodes 32 --seed 0
    bmcdiag export-node --fault psu_absent --out /tmp/node   # one faulty node as a mockup folder
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .checks import fleet_outliers, rollup_check, rule_checks
from .collect import collect
from .simulate import FAULT_TYPES, golden_manifest, golden_tree, inject, make_fleet, make_node
from .transport import DirTransport, HttpTransport

SEV_ORDER = {"critical": 0, "warning": 1}


def write_tree(tree: dict[str, dict], out: Path) -> None:
    """Write a {path: payload} tree as a DMTF mockup folder (servable by the DMTF server)."""
    for path, payload in tree.items():
        rel = path[len("/redfish/v1"):].lstrip("/")
        d = out / rel
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.json").write_text(json.dumps(payload, indent=1))


def manifest_from(path: str | None) -> dict:
    if path:
        return json.loads(Path(path).read_text())
    return golden_manifest(golden_tree())


def print_findings(findings: list[dict]) -> None:
    if not findings:
        print("PASS: no findings")
        return
    for f in sorted(findings, key=lambda f: (f["node"], SEV_ORDER.get(f["severity"], 2))):
        print(f"{f['severity'].upper():8s} {f['node']:10s} {f['component']:20s} {f['detail']}")
    print(f"FAIL: {len(findings)} finding(s)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bmcdiag", description="Redfish/BMC server diagnostics")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="diagnose one node")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--url")
    g.add_argument("--dir")
    c.add_argument("--manifest", help="golden manifest JSON (default: built-in golden node)")
    c.add_argument("--since", help="only log entries created at/after this ISO time")
    c.add_argument("--json", action="store_true")

    f = sub.add_parser("fleet", help="diagnose every node folder and compare across the fleet")
    f.add_argument("--fleet-dir", required=True)
    f.add_argument("--manifest")
    f.add_argument("--json", action="store_true")

    m = sub.add_parser("make-fleet", help="write a simulated fleet with injected faults")
    m.add_argument("--out", required=True)
    m.add_argument("--nodes", type=int, default=32)
    m.add_argument("--seed", type=int, default=0)
    m.add_argument("--fault-rate", type=float, default=0.35)

    e = sub.add_parser("export-node", help="write one node (optionally faulty) as a mockup folder")
    e.add_argument("--out", required=True)
    e.add_argument("--fault", choices=FAULT_TYPES)
    e.add_argument("--seed", type=int, default=0)

    a = ap.parse_args(argv)

    if a.cmd == "check":
        t = HttpTransport(a.url) if a.url else DirTransport(a.dir)
        snap = collect(t, node=a.url or Path(a.dir).name)
        findings = rollup_check(snap) + rule_checks(snap, manifest_from(a.manifest), since=a.since)
        print(json.dumps(findings, indent=2)) if a.json else print_findings(findings)
        return 1 if findings else 0

    if a.cmd == "fleet":
        manifest = manifest_from(a.manifest)
        snaps = [collect(DirTransport(d), d.name)
                 for d in sorted(Path(a.fleet_dir).iterdir()) if (d / "index.json").is_file()]
        findings = [x for s in snaps for x in rule_checks(s, manifest)] + fleet_outliers(snaps)
        print(json.dumps(findings, indent=2)) if a.json else print_findings(findings)
        print(f"{len(snaps)} nodes checked, {len({x['node'] for x in findings})} with findings", file=sys.stderr)
        return 1 if findings else 0

    if a.cmd == "make-fleet":
        fleet, labels = make_fleet(a.nodes, a.fault_rate, a.seed)
        out = Path(a.out)
        for node, tree in fleet.items():
            write_tree(tree, out / node)
        (out / "labels.json").write_text(json.dumps(labels, indent=2))
        print(f"wrote {len(fleet)} nodes ({len(labels)} faulty) to {out}")
        return 0

    if a.cmd == "export-node":
        import random
        rng = random.Random(a.seed)
        tree = make_node(golden_tree(), rng)
        if a.fault:
            inject(tree, a.fault, rng)
        write_tree(tree, Path(a.out))
        print(f"wrote node ({a.fault or 'healthy'}) to {a.out}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
