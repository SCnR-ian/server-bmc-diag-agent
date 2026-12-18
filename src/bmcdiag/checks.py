"""Diagnostic checks on one node's Redfish snapshot, plus fleet comparison.

Three levels, each catching what the one before misses:
  1. rollup_check  - what a quick script often does: read the system/chassis
     health roll-up and stop there.
  2. rule_checks   - every sensor against its own thresholds, every component's
     status, populated parts and firmware against a golden manifest, and the
     SEL / event log.
  3. fleet_outliers - readings that are still inside thresholds but far from
     the rest of the fleet (robust z-score on median and MAD).
"""

from __future__ import annotations

import statistics

OK = {None, "OK"}


def _finding(node, component, severity, check, detail):
    return {"node": node, "component": component, "severity": severity,
            "check": check, "detail": detail}


def rollup_check(snap: dict) -> list[dict]:
    node, out = snap["node"], []
    bad = []
    for s in snap["systems"]:
        for key in ("health", "health_rollup"):
            if s["status"][key] not in OK:
                bad.append(f"System {s['id']} {key}={s['status'][key]}")
    for c in snap["chassis"]:
        if c["status"]["health"] not in OK:
            bad.append(f"Chassis {c['id']} health={c['status']['health']}")
    for m in snap["managers"]:
        if m["status"]["health"] not in OK:
            bad.append(f"Manager {m['id']} health={m['status']['health']}")
    if bad:
        out.append(_finding(node, "system:health", "critical", "health_rollup", "; ".join(bad)))
    return out


def _threshold_level(reading: float, th: dict) -> tuple[str, str] | None:
    """Return (severity, threshold name) for the worst threshold crossed."""
    worst = None
    for name, limit in th.items():
        if limit is None:
            continue
        upper = name.startswith("Upper")
        crossed = reading >= limit if upper else reading <= limit
        if not crossed:
            continue
        sev = "critical" if ("Critical" in name or "Fatal" in name) else "warning"
        if worst is None or (sev == "critical" and worst[0] == "warning"):
            worst = (sev, f"{name} {limit}")
    return worst


def rule_checks(snap: dict, manifest: dict, since: str | None = None) -> list[dict]:
    node, out = snap["node"], []

    # 1. Every sensor against its own thresholds, then its own status.
    for s in snap["sensors"]:
        if s["status"]["state"] == "Absent" or s["reading"] is None:
            continue
        hit = _threshold_level(s["reading"], s["thresholds"])
        if hit:
            out.append(_finding(node, f"sensor:{s['id']}", hit[0], "sensor_threshold",
                                f"{s['name']} = {s['reading']} {s['units'] or ''} crosses {hit[1]}"))
        elif s["status"]["health"] not in OK:
            out.append(_finding(node, f"sensor:{s['id']}", s["status"]["health"].lower(),
                                "sensor_status", f"{s['name']} health {s['status']['health']}"))

    # 2. Component status (fans, PSUs, DIMMs, CPUs).
    for kind, items in (("fan", snap["fans"]), ("psu", snap["psus"]),
                        ("memory", snap["memory"]), ("cpu", snap["processors"])):
        for c in items:
            h = c["status"]["health"]
            if c["status"]["state"] != "Absent" and h not in OK:
                out.append(_finding(node, f"{kind}:{c['id']}", h.lower(), "component_status",
                                    f"{kind.upper()} {c['id']} state={c['status']['state']} health={h}"))

    # 3. Populated parts against the golden manifest.
    present_psus = [p for p in snap["psus"] if p["status"]["state"] != "Absent"]
    if len(present_psus) < manifest["psus_present"]:
        for p in snap["psus"]:
            if p["status"]["state"] == "Absent":
                out.append(_finding(node, f"psu:{p['id']}", "warning", "population",
                                    f"PSU {p['id']} absent: {len(present_psus)}/{manifest['psus_present']} "
                                    "present, power redundancy lost"))
    for m in snap["memory"]:
        want = manifest["dimms"].get(m["id"])
        if want and m["status"]["state"] == "Absent":
            out.append(_finding(node, f"memory:{m['id']}", "warning", "population",
                                f"DIMM {m['id']} expected {want} MiB but slot is empty"))
    for s in snap["systems"]:
        if s["memory_gib"] is not None and s["memory_gib"] < manifest["memory_gib"]:
            out.append(_finding(node, "memory:total", "warning", "population",
                                f"Total memory {s['memory_gib']} GiB < expected {manifest['memory_gib']} GiB"))
    present_cpus = [p for p in snap["processors"] if p["status"]["state"] != "Absent"]
    if len(present_cpus) < manifest["cpus_present"]:
        out.append(_finding(node, "cpu:count", "critical", "population",
                            f"{len(present_cpus)} CPU(s) present, expected {manifest['cpus_present']}"))

    # 4. Firmware / BIOS against the golden versions.
    for m in snap["managers"]:
        if m["firmware_version"] != manifest["bmc_firmware"]:
            out.append(_finding(node, "firmware:BMC", "warning", "firmware",
                                f"BMC firmware {m['firmware_version']} != golden {manifest['bmc_firmware']}"))
    for s in snap["systems"]:
        if s["bios_version"] != manifest["bios_version"]:
            out.append(_finding(node, "firmware:BIOS", "warning", "firmware",
                                f"BIOS {s['bios_version']} != golden {manifest['bios_version']}"))

    # 5. Event log: critical or warning entries (optionally only new ones).
    for e in snap["log_entries"]:
        if e["severity"] not in ("Critical", "Warning"):
            continue
        if since and (e["created"] or "") < since:
            continue
        out.append(_finding(node, "log:sel", e["severity"].lower(), "event_log",
                            f"{e['source']} entry {e['id']} ({e['created']}): {e['message']}"))
    return out


# ---------------------------------------------------------------- fleet level

# Minimum absolute distance from the fleet median before a z-score counts,
# so tiny absolute spreads (a quiet rail) cannot raise alarms on their own.
MIN_DELTA = {"rise": 1.5, "fan": 5.0, "V12": 0.05, "V5": 0.03, "V3": 0.02}


def features(snap: dict) -> dict[str, float]:
    """Per-node values worth comparing across the fleet.

    Temperatures are compared as rise over intake, not raw: nodes near the
    top of a rack run warmer, and that should not look like a fault."""
    r = {s["id"]: s["reading"] for s in snap["sensors"]
         if s["reading"] is not None and s["status"]["state"] != "Absent"}
    f = {}
    intake = r.get("IntakeTemp")
    if intake is not None:
        for s in ("CPU1Temp", "DIMM1Temp", "DIMM2Temp", "DIMM3Temp", "ExhaustTemp"):
            if s in r:
                f[s.replace("Temp", "").lower() + "_rise"] = r[s] - intake
    for s in ("CPUFan1", "CPUFan2", "FanBay1", "FanBay2"):
        if s in r:
            f["fan_" + s] = r[s]
    for ps in ("PS1", "PS2"):
        for rail in ("Out12V", "Out5V", "Out3V"):
            if ps + rail in r:
                f[ps + rail] = r[ps + rail]
    return f


def _rail_delta(feature: str) -> float:
    if feature.endswith("12V"):
        return MIN_DELTA["V12"]
    if feature.endswith("5V"):
        return MIN_DELTA["V5"]
    if feature.endswith("3V"):
        return MIN_DELTA["V3"]
    return 0.0


def fleet_outliers(snaps: list[dict], z_threshold: float = 5.0,
                   raw_temps: bool = False) -> list[dict]:
    """Flag readings far from the fleet median (robust z = 0.6745*(x-med)/MAD)."""
    feats = {s["node"]: (raw_features(s) if raw_temps else features(s)) for s in snaps}
    names = sorted({k for f in feats.values() for k in f})
    out = []
    for name in names:
        vals = {n: f[name] for n, f in feats.items() if name in f}
        if len(vals) < 8:
            continue
        med = statistics.median(vals.values())
        mad = statistics.median(abs(v - med) for v in vals.values())
        if mad == 0:
            continue
        min_d = (MIN_DELTA["rise"] if name.endswith("_rise") or name.endswith("Temp")
                 else MIN_DELTA["fan"] if name.startswith("fan_") else _rail_delta(name))
        for node, v in vals.items():
            z = 0.6745 * (v - med) / mad
            if abs(z) >= z_threshold and abs(v - med) >= min_d:
                comp = "fleet:" + ("cpu1_rise" if name in ("cpu1_rise", "CPU1Temp") else name)
                out.append(_finding(node, comp, "warning", "fleet_outlier",
                                    f"{name} = {v:.3g} vs fleet median {med:.3g} (robust z {z:+.1f})"))
    return out


def raw_features(snap: dict) -> dict[str, float]:
    """Same as features() but with raw temperatures, for the ablation."""
    f = {k: v for k, v in features(snap).items() if not k.endswith("_rise")}
    for s in snap["sensors"]:
        if s["id"] in ("CPU1Temp", "DIMM1Temp", "DIMM2Temp", "DIMM3Temp", "ExhaustTemp") \
                and s["reading"] is not None:
            f[s["id"]] = s["reading"]
    return f


def diagnose(snap: dict, manifest: dict, since: str | None = None) -> list[dict]:
    """All single-node checks (roll-up is implied by the detailed rules)."""
    return rule_checks(snap, manifest, since=since)
