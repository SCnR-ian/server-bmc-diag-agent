import random

import pytest

from bmcdiag.checks import fleet_outliers, rollup_check, rule_checks
from bmcdiag.collect import collect
from bmcdiag.simulate import (FAULT_COMPONENTS, FAULT_TYPES, HARD, SILENT, SUBTLE,
                              golden_manifest, golden_tree, inject, make_fleet, make_node)
from bmcdiag.transport import DirTransport, HttpTransport, TreeTransport

from conftest import MOCKUP

GOLD = golden_tree()
MANIFEST = golden_manifest(GOLD)


def test_collects_dmtf_mockup():
    s = collect(DirTransport(MOCKUP))
    assert len(s["sensors"]) == 41
    assert {f["id"] for f in s["fans"]} == {"Bay1", "Bay2", "CPU1", "CPU2"}
    assert len(s["log_entries"]) == 3
    assert s["managers"][0]["firmware_version"] == "1.45.455b66-rev4"


def test_unmodified_mockup_rollup_ok_but_rules_find_problems():
    s = collect(DirTransport(MOCKUP))
    assert rollup_check(s) == []  # the health light says OK ...
    comps = sorted(f["component"] for f in rule_checks(s, MANIFEST))
    # ... but PSU1 is in Warning, PSU2 is missing and three critical events are logged.
    assert comps == ["log:sel", "log:sel", "log:sel", "psu:Bay1", "psu:Bay2"]


def test_since_filters_old_log_entries():
    s = collect(DirTransport(MOCKUP))
    comps = [f["component"] for f in rule_checks(s, MANIFEST, since="2020-01-01")]
    assert "log:sel" not in comps


def test_golden_node_is_clean():
    s = collect(TreeTransport(GOLD))
    assert rollup_check(s) == [] and rule_checks(s, MANIFEST) == []


@pytest.mark.parametrize("fault", HARD + SILENT)
def test_rules_catch_hard_and_silent_faults(fault):
    rng = random.Random(1)
    t = make_node(GOLD, rng)
    inject(t, fault, rng)
    found = {f["component"] for f in rule_checks(collect(TreeTransport(t)), MANIFEST)}
    assert found & FAULT_COMPONENTS[fault], (fault, found)


@pytest.mark.parametrize("fault", HARD)
def test_rollup_sees_hard_faults_only(fault):
    rng = random.Random(2)
    t = make_node(GOLD, rng)
    inject(t, fault, rng)
    assert rollup_check(collect(TreeTransport(t)))


@pytest.mark.parametrize("fault", SILENT + SUBTLE)
def test_rollup_misses_silent_and_subtle_faults(fault):
    rng = random.Random(3)
    t = make_node(GOLD, rng)
    inject(t, fault, rng)
    assert rollup_check(collect(TreeTransport(t))) == []


@pytest.mark.parametrize("fault", ["fan_wear", "psu_rail_drift"])
def test_fleet_catches_subtle_faults_inside_thresholds(fault):
    rng = random.Random(4)
    nodes = [make_node(GOLD, rng) for _ in range(24)]
    inject(nodes[5], fault, rng)
    snaps = [collect(TreeTransport(t), f"n{i}") for i, t in enumerate(nodes)]
    assert not {f["component"] for f in rule_checks(snaps[5], MANIFEST)} & FAULT_COMPONENTS[fault]
    hits = fleet_outliers(snaps)
    assert {f["node"] for f in hits} == {"n5"}
    assert {f["component"] for f in hits} & FAULT_COMPONENTS[fault]


@pytest.mark.parametrize("seed", range(5))
def test_healthy_fleet_has_no_false_findings(seed):
    fleet, labels = make_fleet(32, fault_rate=0.0, seed=seed, gold=GOLD)
    assert labels == {}
    snaps = [collect(TreeTransport(t), n) for n, t in fleet.items()]
    findings = [f for s in snaps for f in rule_checks(s, MANIFEST)] + fleet_outliers(snaps)
    assert findings == []


def test_unknown_fault_rejected():
    with pytest.raises(ValueError):
        inject(golden_tree(), "melted", random.Random(0))
    assert set(FAULT_TYPES) == set(FAULT_COMPONENTS)


def test_http_transport_matches_folder(redfish_server):
    url = redfish_server(MOCKUP)
    over_http = collect(HttpTransport(url), "n")
    from_disk = collect(DirTransport(MOCKUP), "n")
    assert over_http == from_disk
