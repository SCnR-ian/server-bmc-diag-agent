"""Walk a Redfish service the way a diag tool would: start at /redfish/v1,
follow links to Systems, Chassis and Managers, and collect one flat snapshot
of everything the checks need (sensors, fans, PSUs, DIMMs, CPUs, logs,
firmware versions)."""

from __future__ import annotations

from .transport import RedfishError

ROOT = "/redfish/v1"


def _link(obj: dict, key: str) -> str | None:
    v = obj.get(key)
    if isinstance(v, dict):
        return v.get("@odata.id")
    return None


def _members(t, path: str | None) -> list[dict]:
    """Return the full payload of every member of a collection."""
    if not path:
        return []
    try:
        coll = t.get(path)
    except RedfishError:
        return []
    out = []
    for m in coll.get("Members", []):
        # Some services expand members inline (e.g. log entries); otherwise fetch.
        if len(m) > 2 and "Id" in m:
            out.append(m)
            continue
        try:
            out.append(t.get(m["@odata.id"]))
        except RedfishError:
            continue
    return out


def _status(obj: dict) -> dict:
    s = obj.get("Status") or {}
    return {"state": s.get("State"), "health": s.get("Health"),
            "health_rollup": s.get("HealthRollup")}


def collect(t, node: str = "node") -> dict:
    """Collect one node's snapshot through any transport."""
    root = t.get(ROOT)
    snap = {"node": node, "systems": [], "chassis": [], "managers": [],
            "sensors": [], "fans": [], "psus": [], "memory": [],
            "processors": [], "log_entries": []}

    for sysd in _members(t, _link(root, "Systems")):
        snap["systems"].append({
            "id": sysd.get("Id"), "power_state": sysd.get("PowerState"),
            "bios_version": sysd.get("BiosVersion"), "status": _status(sysd),
            "memory_gib": (sysd.get("MemorySummary") or {}).get("TotalSystemMemoryGiB"),
            "cpu_count": (sysd.get("ProcessorSummary") or {}).get("Count"),
        })
        for m in _members(t, _link(sysd, "Memory")):
            snap["memory"].append({"id": m.get("Id"), "capacity_mib": m.get("CapacityMiB"),
                                   "status": _status(m)})
        for p in _members(t, _link(sysd, "Processors")):
            if p.get("ProcessorType", "CPU") != "CPU":
                continue
            snap["processors"].append({"id": p.get("Id"), "model": p.get("Model"),
                                       "status": _status(p)})
        for ls in _members(t, _link(sysd, "LogServices")):
            for e in _members(t, _link(ls, "Entries")):
                snap["log_entries"].append(_entry(e, source=f"System {sysd.get('Id')}"))

    for ch in _members(t, _link(root, "Chassis")):
        snap["chassis"].append({"id": ch.get("Id"), "status": _status(ch)})
        for s in _members(t, _link(ch, "Sensors")):
            snap["sensors"].append({
                "id": s.get("Id"), "name": s.get("Name"), "reading": s.get("Reading"),
                "units": s.get("ReadingUnits"), "context": s.get("PhysicalContext"),
                "thresholds": {k: v.get("Reading") for k, v in (s.get("Thresholds") or {}).items()
                               if isinstance(v, dict) and v.get("Reading") is not None},
                "status": _status(s),
            })
        thermal = _link(ch, "ThermalSubsystem")
        if thermal:
            for f in _members(t, _link(t.get(thermal), "Fans")):
                sp = f.get("SpeedPercent") or {}
                snap["fans"].append({"id": f.get("Id"), "speed_percent": sp.get("Reading"),
                                     "speed_rpm": sp.get("SpeedRPM"), "status": _status(f)})
        power = _link(ch, "PowerSubsystem")
        if power:
            for p in _members(t, _link(t.get(power), "PowerSupplies")):
                snap["psus"].append({"id": p.get("Id"), "model": p.get("Model"),
                                     "firmware": p.get("FirmwareVersion"), "status": _status(p)})

    for mgr in _members(t, _link(root, "Managers")):
        snap["managers"].append({"id": mgr.get("Id"), "firmware_version": mgr.get("FirmwareVersion"),
                                 "status": _status(mgr)})
        for ls in _members(t, _link(mgr, "LogServices")):
            for e in _members(t, _link(ls, "Entries")):
                snap["log_entries"].append(_entry(e, source=f"Manager {mgr.get('Id')}"))
    return snap


def _entry(e: dict, source: str) -> dict:
    return {"source": source, "id": e.get("Id"), "severity": e.get("Severity"),
            "created": e.get("Created"), "message": e.get("Message"),
            "message_id": e.get("MessageId"), "sensor_type": e.get("SensorType")}
