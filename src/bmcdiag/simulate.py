"""Build a simulated server fleet from DMTF's public-rackmount1 Redfish mockup
and inject labelled faults, so detection can be measured against ground truth.

The DMTF mockup is a single example server that ships with a few problems
(PSU Bay1 in Warning, PSU Bay2 absent, three old critical log entries).
`golden_tree` first turns it into a healthy reference node; every fleet node
is a copy of it with small per-node sensor noise.

Fault types fall into three groups:
  * hard: the BMC itself marks a component unhealthy, so the health roll-up
    turns red (failed fan, failed PSU, failed DIMM, CPU over-temperature);
  * silent: the roll-up stays OK, but a rule against the golden config or the
    event log catches it (firmware or BIOS mismatch, PSU or DIMM missing,
    new critical SEL event);
  * subtle: every reading is still inside its thresholds; only a comparison
    with the rest of the fleet shows it (heatsink, fan wear, 12 V rail drift).
"""

from __future__ import annotations

import copy
import random
from pathlib import Path

from .transport import load_tree

DATA = Path(__file__).resolve().parents[2] / "data" / "public-rackmount1"

SYS = "/redfish/v1/Systems/437XR1138R2"
CH = "/redfish/v1/Chassis/1U"
MGR = "/redfish/v1/Managers/BMC"
SENS = CH + "/Sensors/"
PSU = CH + "/PowerSubsystem/PowerSupplies/"
FAN = CH + "/ThermalSubsystem/Fans/"
SYS_LOG = SYS + "/LogServices/Log1/Entries"
MGR_LOG = MGR + "/LogServices/Log/Entries"

HARD = ["fan_failed", "psu_failed", "dimm_failed", "cpu_overtemp"]
SILENT = ["bmc_fw_mismatch", "bios_mismatch", "psu_absent", "dimm_missing", "sel_critical"]
SUBTLE = ["heatsink_degraded", "fan_wear", "psu_rail_drift"]
FAULT_TYPES = HARD + SILENT + SUBTLE

# Which finding components count as catching each fault. "system:health" is
# what a roll-up-only check reports; it counts for every fault on that node.
FAULT_COMPONENTS = {
    "fan_failed": {"fan:CPU2", "sensor:CPUFan2", "fleet:fan_CPUFan2"},
    "psu_failed": {"psu:Bay2", "sensor:PS2Out12V", "sensor:PS2Out5V", "sensor:PS2Out3V",
                   "fleet:PS2Out12V", "fleet:PS2Out5V", "fleet:PS2Out3V"},
    "dimm_failed": {"memory:DIMM2", "memory:total"},
    "cpu_overtemp": {"sensor:CPU1Temp", "fleet:cpu1_rise"},
    "bmc_fw_mismatch": {"firmware:BMC"},
    "bios_mismatch": {"firmware:BIOS"},
    "psu_absent": {"psu:Bay2"},
    "dimm_missing": {"memory:DIMM3", "memory:total"},
    "sel_critical": {"log:sel"},
    "heatsink_degraded": {"sensor:CPU1Temp", "fleet:cpu1_rise"},
    "fan_wear": {"fleet:fan_CPUFan1", "sensor:CPUFan1"},
    "psu_rail_drift": {"fleet:PS2Out12V", "sensor:PS2Out12V"},
}

TEMP_SENSORS = ["AmbientTemp", "IntakeTemp", "ExhaustTemp", "CPU1Temp",
                "DIMM1Temp", "DIMM2Temp", "DIMM3Temp"]


def golden_tree(root: Path = DATA) -> dict[str, dict]:
    """The DMTF mockup turned into a healthy, fully populated reference node."""
    t = load_tree(root)
    t[PSU + "Bay1"]["Status"] = {"State": "Enabled", "Health": "OK"}
    bay2 = copy.deepcopy(t[PSU + "Bay1"])
    bay2["Id"], bay2["Name"] = "Bay2", "Power Supply Bay 2"
    bay2["@odata.id"] = PSU + "Bay2"
    bay2.pop("Assembly", None)
    bay2.pop("Metrics", None)
    t[PSU + "Bay2"] = bay2
    for name in ["Energy", "Frequency", "InputCurrent", "InputPower", "InputVoltage",
                 "Out12V", "Out12VCurrent", "Out3V", "Out3VCurrent", "Out5V", "Out5VCurrent"]:
        s = copy.deepcopy(t[SENS + "PS1" + name])
        s["Id"] = "PS2" + name
        s["Name"] = s.get("Name", s["Id"]).replace("#1", "#2")
        s["@odata.id"] = SENS + "PS2" + name
        t[SENS + "PS2" + name] = s
    t[CH + "/PowerSubsystem"]["PowerSupplyRedundancy"][0]["Status"] = {"State": "Enabled", "Health": "OK"}
    for coll in (SYS_LOG, MGR_LOG):
        t[coll]["Members"] = []
        t[coll]["Members@odata.count"] = 0
        t[coll].pop("@odata.nextLink", None)
    for k in [k for k in t if k.startswith(SYS_LOG + "/") or k.startswith(MGR_LOG + "/")]:
        del t[k]
    return t


def golden_manifest(t: dict[str, dict]) -> dict:
    """What every node should match: versions and populated components."""
    return {
        "bmc_firmware": t[MGR]["FirmwareVersion"],
        "bios_version": t[SYS]["BiosVersion"],
        "psus_present": 2,
        "dimms": {"DIMM1": 32768, "DIMM2": 32768, "DIMM3": 32768},
        "memory_gib": 96,
        "cpus_present": 1,
        "fans_present": 4,
    }


def _set_reading(t, sensor, value):
    t[SENS + sensor]["Reading"] = round(value, 3)


def _rollup(t, health):
    for path in (SYS,):
        t[path]["Status"]["HealthRollup"] = health
    t[CH]["Status"]["Health"] = health


def make_node(gold: dict, rng: random.Random) -> dict[str, dict]:
    """A healthy node: golden copy plus realistic per-node noise."""
    t = copy.deepcopy(gold)
    ambient = rng.gauss(0, 0.8)  # rack position shifts every temperature together
    for s in TEMP_SENSORS:
        base = t[SENS + s]["Reading"]
        _set_reading(t, s, base + ambient + rng.gauss(0, 0.35))
    for s in ["CPUFan1", "CPUFan2", "FanBay1", "FanBay2"]:
        _set_reading(t, s, t[SENS + s]["Reading"] + rng.gauss(0, 1.2))
    for ps in ["PS1", "PS2"]:
        _set_reading(t, ps + "Out12V", 12.08 + rng.gauss(0, 0.015))
        _set_reading(t, ps + "Out5V", 5.04 + rng.gauss(0, 0.01))
        _set_reading(t, ps + "Out3V", 3.32 + rng.gauss(0, 0.006))
        _set_reading(t, ps + "InputPower", 374 + rng.gauss(0, 8))
    return t


def _log_entry(coll: str, idx: int, message: str, message_id: str, sensor_type: str) -> dict:
    return {"@odata.id": f"{coll}/{idx}", "@odata.type": "#LogEntry.v1_16_0.LogEntry",
            "Id": str(idx), "Name": f"Log Entry {idx}", "EntryType": "SEL",
            "Severity": "Critical", "Created": "2026-11-30T03:12:00Z",
            "Message": message, "MessageId": message_id, "SensorType": sensor_type}


def inject(t: dict[str, dict], fault: str, rng: random.Random) -> None:
    """Apply one fault in place, the way a BMC would report it."""
    if fault == "fan_failed":
        _set_reading(t, "CPUFan2", 0)
        t[SENS + "CPUFan2"]["Status"]["Health"] = "Critical"
        t[FAN + "CPU2"]["Status"]["Health"] = "Critical"
        t[FAN + "CPU2"]["SpeedPercent"]["Reading"] = 0
        _rollup(t, "Critical")
    elif fault == "psu_failed":
        t[PSU + "Bay2"]["Status"] = {"State": "UnavailableOffline", "Health": "Critical"}
        for r in ["Out12V", "Out5V", "Out3V"]:
            _set_reading(t, "PS2" + r, 0)
            t[SENS + "PS2" + r]["Status"]["Health"] = "Critical"
        _rollup(t, "Warning")
    elif fault == "dimm_failed":
        t[SYS + "/Memory/DIMM2"]["Status"] = {"State": "Enabled", "Health": "Critical"}
        t[SYS]["MemorySummary"]["Status"]["HealthRollup"] = "Critical"
        _rollup(t, "Critical")
    elif fault == "cpu_overtemp":
        _set_reading(t, "CPU1Temp", rng.uniform(45.5, 49))
        t[SENS + "CPU1Temp"]["Status"]["Health"] = "Critical"
        _rollup(t, "Critical")
    elif fault == "bmc_fw_mismatch":
        t[MGR]["FirmwareVersion"] = rng.choice(["1.44.211a03-rev2", "1.43.9c01e2-rev1"])
    elif fault == "bios_mismatch":
        t[SYS]["BiosVersion"] = rng.choice(["P79 v1.40 (03/22/2017)", "P79 v1.33 (10/02/2016)"])
    elif fault == "psu_absent":
        t[PSU + "Bay2"] = {"@odata.id": PSU + "Bay2", "Id": "Bay2", "Name": "Power Supply Bay 2",
                           "Status": {"State": "Absent"}}
        for r in ["Out12V", "Out5V", "Out3V", "InputPower"]:
            t[SENS + "PS2" + r]["Reading"] = None
            t[SENS + "PS2" + r]["Status"] = {"State": "Absent"}
    elif fault == "dimm_missing":
        t[SYS + "/Memory/DIMM3"] = {"@odata.id": SYS + "/Memory/DIMM3", "Id": "DIMM3",
                                    "Name": "DIMM Slot 3", "Status": {"State": "Absent"}}
        t[SYS]["MemorySummary"]["TotalSystemMemoryGiB"] = 64
    elif fault == "sel_critical":
        msg, mid, stype = rng.choice([
            ("PCIe uncorrectable error on slot 3", "PCIe.1.0.UncorrectableError", "Critical Interrupt"),
            ("Correctable ECC logging limit reached on DIMM2", "Memory.1.0.ECCLimit", "Memory"),
            ("Processor IERR detected on CPU1", "Processor.1.0.IERR", "Processor"),
        ])
        coll = t[SYS_LOG]
        idx = len(coll["Members"]) + 1
        e = _log_entry(SYS_LOG, idx, msg, mid, stype)
        t[f"{SYS_LOG}/{idx}"] = e
        coll["Members"].append({"@odata.id": e["@odata.id"]})
        coll["Members@odata.count"] = len(coll["Members"])
    elif fault == "heatsink_degraded":
        _set_reading(t, "CPU1Temp", t[SENS + "CPU1Temp"]["Reading"] + rng.uniform(2.4, 3.4))
    elif fault == "fan_wear":
        _set_reading(t, "CPUFan1", t[SENS + "CPUFan1"]["Reading"] + rng.uniform(9, 15))
    elif fault == "psu_rail_drift":
        _set_reading(t, "PS2Out12V", rng.uniform(11.88, 11.95))
    else:
        raise ValueError(f"unknown fault {fault}")


def make_fleet(n_nodes: int = 32, fault_rate: float = 0.35, seed: int = 0,
               gold: dict | None = None) -> tuple[dict[str, dict], dict[str, str]]:
    """Return ({node: tree}, {node: fault}) with at most one fault per node."""
    rng = random.Random(seed)
    gold = gold or golden_tree()
    fleet, labels = {}, {}
    for i in range(n_nodes):
        name = f"node{i:03d}"
        t = make_node(gold, rng)
        if rng.random() < fault_rate:
            fault = rng.choice(FAULT_TYPES)
            inject(t, fault, rng)
            labels[name] = fault
        fleet[name] = t
    return fleet, labels
