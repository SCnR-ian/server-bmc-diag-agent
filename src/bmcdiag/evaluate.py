"""Measure detection on simulated fleets with labelled faults.

Thresholds (fleet z-score, minimum deltas) were chosen on dev seeds 100-104;
the reported numbers use separate test seeds 0-9.

    python -m bmcdiag.evaluate            # writes results/evaluation.json
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

from .checks import fleet_outliers, rollup_check, rule_checks
from .collect import collect
from .simulate import FAULT_COMPONENTS, FAULT_TYPES, HARD, SILENT, SUBTLE, golden_manifest, golden_tree, make_fleet
from .transport import TreeTransport

LEVELS = ["rollup", "rules", "rules+fleet", "rules+fleet(raw temps)"]


def _matches(finding: dict, fault: str | None) -> bool:
    if fault is None:
        return False
    return finding["component"] == "system:health" or finding["component"] in FAULT_COMPONENTS[fault]


def run_level(level: str, snaps: list[dict], manifest: dict) -> list[dict]:
    if level == "rollup":
        return [f for s in snaps for f in rollup_check(s)]
    findings = [f for s in snaps for f in rule_checks(s, manifest)]
    if level == "rules+fleet":
        findings += fleet_outliers(snaps)
    elif level == "rules+fleet(raw temps)":
        findings += fleet_outliers(snaps, raw_temps=True)
    return findings


def evaluate(seeds, n_nodes: int = 32, fault_rate: float = 0.35) -> dict:
    gold = golden_tree()
    manifest = golden_manifest(gold)
    totals = {lv: defaultdict(int) for lv in LEVELS}
    per_type = {lv: {ft: [0, 0] for ft in FAULT_TYPES} for lv in LEVELS}
    n_faults = n_healthy = 0
    collect_s = 0.0
    for seed in seeds:
        fleet, labels = make_fleet(n_nodes, fault_rate, seed, gold)
        t0 = time.perf_counter()
        snaps = [collect(TreeTransport(t), node) for node, t in fleet.items()]
        collect_s += time.perf_counter() - t0
        n_faults += len(labels)
        n_healthy += n_nodes - len(labels)
        for lv in LEVELS:
            findings = run_level(lv, snaps, manifest)
            by_node = defaultdict(list)
            for f in findings:
                by_node[f["node"]].append(f)
            tot = totals[lv]
            for node in fleet:
                fault = labels.get(node)
                fs = by_node.get(node, [])
                good = [f for f in fs if _matches(f, fault)]
                tot["findings"] += len(fs)
                tot["false_findings"] += len(fs) - len(good)
                if fault:
                    per_type[lv][fault][1] += 1
                    if good:
                        tot["detected"] += 1
                        per_type[lv][fault][0] += 1
                elif fs:
                    tot["healthy_flagged"] += 1
    out = {"config": {"seeds": list(seeds), "nodes_per_fleet": n_nodes, "fault_rate": fault_rate,
                      "faults_injected": n_faults, "healthy_nodes": n_healthy,
                      "mockup": "DMTF Redfish-Mockup-Server public-rackmount1 (BSD-3-Clause)"},
           "collect_ms_per_node": round(1000 * collect_s / (len(seeds) * n_nodes), 2),
           "levels": {}}
    for lv in LEVELS:
        tot = totals[lv]
        true_f = tot["findings"] - tot["false_findings"]
        group = {g: sum(per_type[lv][ft][0] for ft in fts) / max(1, sum(per_type[lv][ft][1] for ft in fts))
                 for g, fts in (("hard", HARD), ("silent", SILENT), ("subtle", SUBTLE))}
        out["levels"][lv] = {
            "detected": tot["detected"], "recall": round(tot["detected"] / n_faults, 4),
            "findings": tot["findings"], "false_findings": tot["false_findings"],
            "precision": round(true_f / tot["findings"], 4) if tot["findings"] else None,
            "healthy_nodes_flagged": tot["healthy_flagged"],
            "recall_by_group": {g: round(v, 4) for g, v in group.items()},
            "recall_by_fault": {ft: f"{d}/{n}" for ft, (d, n) in per_type[lv].items()},
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="0-9", help="e.g. 0-9 (test) or 100-104 (dev)")
    ap.add_argument("--nodes", type=int, default=32)
    ap.add_argument("--out", default="results/evaluation.json")
    a = ap.parse_args(argv)
    lo, hi = (int(x) for x in a.seeds.split("-"))
    res = evaluate(range(lo, hi + 1), a.nodes)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2))
    for lv, r in res["levels"].items():
        prec = "n/a" if r["precision"] is None else f"{r['precision']:.1%}"
        print(f"{lv:24s} recall {r['recall']:.1%} ({r['detected']}/{res['config']['faults_injected']})  "
              f"false {r['false_findings']:3d}  precision {prec}  "
              f"healthy flagged {r['healthy_nodes_flagged']}  groups {r['recall_by_group']}")
    return res


if __name__ == "__main__":
    main()
