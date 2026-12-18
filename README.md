# server-bmc-diag-agent

Redfish/BMC diagnostics for server fleets. It reads each server's BMC over **Redfish**,
checks sensors, power supplies, fans, DIMMs, CPUs, firmware versions and the SEL / event
log, then compares every node with the rest of the fleet. An **MCP server** exposes the
same checks as tools, so an LLM agent (Claude Desktop, Claude Code or any MCP client)
can answer "which servers have a problem, and what is it?"

Personal project on public data: DMTF's `public-rackmount1` Redfish mockup plus
simulated fleets with labelled, injected faults. It has not been run against a
production BMC.

![Detection by fault group](docs/detection.png)

## Why

A quick health script usually reads one field: the BMC's health roll-up. That catches
a dead fan or a failed PSU, because the BMC itself marks those components red. It
misses everything the BMC does not mark red:

- **Silent faults.** A PSU or DIMM that is missing, BMC or BIOS firmware that differs
  from the release, or a new critical SEL event (PCIe uncorrectable error, CPU IERR).
  The roll-up stays `OK`.
- **Subtle faults.** A fan working harder than its neighbours, a CPU running hotter than
  identical nodes, or a 12 V rail drifting low. All readings are still inside their
  thresholds.

Even the unmodified DMTF example server shows the gap. Its roll-up says `OK`, yet PSU 1
is in `Warning`, PSU 2 is missing (no power redundancy) and three critical events are
in its logs.

## What it does

| Level | Checks | Catches |
|---|---|---|
| 1. Health roll-up | System, chassis and manager `Status` | Hard faults the BMC already flags |
| 2. Rule checks | Every sensor against its own Redfish `Thresholds` (caution, critical, fatal); every fan, PSU, DIMM and CPU `Status`; populated parts and total memory against a golden manifest; BMC firmware and BIOS against golden versions; Critical and Warning SEL / event-log entries (optionally only since a given time) | Silent faults |
| 3. Fleet comparison | A robust z-score (median and MAD) per feature across all nodes. A node is flagged when \|z\| ≥ 5 **and** its absolute distance from the median exceeds a floor (1.5 °C, 5 % fan, 50 mV on 12 V). Temperatures are compared as rise over intake, not raw, so nodes high in a rack do not look faulty. | Subtle faults inside thresholds |

The collector follows Redfish links from `/redfish/v1` (Systems → Memory, Processors,
LogServices; Chassis → Sensors, ThermalSubsystem, PowerSubsystem; Managers →
LogServices). It does not hard-code paths, so the same code reads a real BMC, the DMTF
Redfish Mockup Server, or a mockup folder on disk.

### Stack

- **Python**, `requests` for Redfish over HTTP
- **MCP Python SDK**: six tools (`list_nodes`, `fleet_scan`, `run_diagnostics`,
  `sensor_readings`, `event_log`, `firmware_inventory`)
- **pytest**: 40 tests, including HTTP against a local Redfish server and an MCP stdio
  round trip
- **Docker**
- **GitHub Actions**:
  - tests;
  - a detection quality gate;
  - a job that runs the checks over HTTP against **DMTF's official
    `dmtf/redfish-mockup-server` container**, both on the stock mockup and on faulty
    nodes served by that container;
  - a container check over MCP stdio.

## Results

The fleet thresholds were tuned on dev seeds 100–104. The numbers below come from
separate test seeds 0–9: 10 fleets × 32 nodes, 35 % of nodes with one fault each,
111 injected faults across 12 fault types and 209 healthy nodes
(`results/evaluation.json`).

| Level | Faults detected | False findings | Healthy nodes flagged |
|---|---|---|---|
| Health roll-up only | 40.5 % (45/111) | 0 | 0 |
| + rule checks | 82.0 % (91/111) | 0 | 0 |
| **+ fleet comparison** | **95.5 % (106/111)** | **0** | **0** |
| Fleet comparison on raw temperatures (ablation) | 92.8 % (103/111) | 1 | 1 |

Detection by fault group:

| Group | Fault types | Roll-up | Rules | Rules + fleet |
|---|---|---|---|---|
| Hard | fan failed, PSU failed, DIMM failed, CPU over-temperature | 100 % | 100 % | 100 % |
| Silent | BMC firmware mismatch, BIOS mismatch, PSU absent, DIMM missing, critical SEL event | 0 % | 100 % | 100 % |
| Subtle | heatsink degraded (+2.4 to +3.4 °C), fan wear (+9 to +15 %), 12 V rail drift (11.88 to 11.95 V) | 0 % | 9 % | 77 % |

Within the subtle group:

- **Fan wear**: 4/4 detected.
- **12 V drift**: 8/8 detected.
- **Heatsink degradation**: 5/10 detected. This is the smallest signal, about five times
  the per-node noise, and on some fleets the noise estimate (MAD) is wide enough to hide
  it.

Comparing rise over intake instead of raw temperature found 3 more heatsink faults and
removed the one false alarm.

Other results:

- **Stock DMTF mockup, over HTTP.** The roll-up reports `OK`. The rule checks return 5
  findings: PSU Bay1 in Warning, PSU Bay2 absent, and 3 critical log entries. CI
  asserts exactly these.
- **Healthy fleets.** 5 fault-free 32-node fleets produce 0 findings (a pytest case).
- **Speed.** Collecting one node from an in-memory tree takes about 1.2 ms. Over HTTP,
  the time is dominated by the BMC's response time.

## Run it

```bash
pip install -e .            # or: pip install -r requirements.txt

# one node: a live BMC or the DMTF mockup server, or a mockup folder
bmcdiag check --url http://127.0.0.1:8000
bmcdiag check --dir data/public-rackmount1 --since 2020-01-01

# simulated fleet with injected faults, then fleet-wide checks
bmcdiag make-fleet --out fleet --nodes 32 --seed 0
bmcdiag fleet --fleet-dir fleet

# reproduce the evaluation
python -m bmcdiag.evaluate --seeds 0-9

# against DMTF's official Redfish Mockup Server
docker run -d -p 8000:8000 dmtf/redfish-mockup-server:latest
bmcdiag check --url http://127.0.0.1:8000
bmcdiag export-node --fault psu_absent --out /tmp/node
docker run -d -p 8001:8000 -v /tmp/node:/mockup dmtf/redfish-mockup-server:latest -S -D /mockup
bmcdiag check --url http://127.0.0.1:8001
```

`check` exits with 1 when there are findings, so it can serve as a pass/fail step in a
test station or CI.

### Use it from an LLM agent (MCP)

```json
{
  "mcpServers": {
    "server-bmc-diag": {
      "command": "bmcdiag-mcp",
      "env": { "BMCDIAG_FLEET": "http://10.0.0.11,http://10.0.0.12" }
    }
  }
}
```

`BMCDIAG_FLEET` takes either a comma-separated list of Redfish URLs or a folder made by
`make-fleet`. If it is unset, the server uses a simulated 32-node fleet. Tool input
errors, such as an unknown node, return an MCP tool error so the model can correct the
call. This repo does not include an LLM accuracy evaluation.

## Limitations

- **Simulated faults.** The faults are simulated on one example server model (DMTF
  `public-rackmount1`). Real BMCs differ in sensor names, which thresholds they expose,
  and how they set health. Real hardware may need per-vendor mappings.
- **Redfish only.** There is no IPMI and no authentication or TLS handling beyond basic
  auth in `HttpTransport`. It only reads; it never changes BMC settings.
- **Fleet size and model.** The fleet comparison assumes nodes of the same model under
  similar load, and needs at least 8 nodes reporting a feature.
- **Small subtle faults are missed.** A heatsink fault of about 2.5 °C is caught only
  about half the time at the chosen thresholds.

## Data and license

- **Code:** MIT.
- **Mockup data:** `data/public-rackmount1` comes from
  [DMTF Redfish-Mockup-Server](https://github.com/DMTF/Redfish-Mockup-Server) (commit
  `23d21f9`), BSD 3-Clause (`data/DMTF-LICENSE.md`). Security-only resources were left
  out.
- **Golden node.** `golden_tree()` builds a healthy reference from the mockup: PSU 1 set
  to OK, PSU 2 populated, and old log entries cleared.
