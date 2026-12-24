"""Passive classic clock diagnostic reports, without a USB backend."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lbgpsdo as cli
from lbgpsdo_sim import SimulatedHid


@pytest.fixture
def simulated(monkeypatch):
    def load(*models):
        backend = SimulatedHid(models)
        monkeypatch.setattr(cli, "hid", backend)
        for clock in backend.clocks:
            monkeypatch.setattr(clock, "send_feature_report", lambda *_: pytest.fail("unexpected send"))
        return backend.clocks[0]

    monkeypatch.setattr(cli.GPSDODevice, "RETRY_DELAY", 0)
    return load


def report(capsys, *args):
    rc = cli.main(["report", *args])
    output = capsys.readouterr()
    assert not output.err
    for private in ("SIM0000", "sim:", "private", "serial_number", "latitude", "longitude"):
        assert private not in output.out
    return rc, json.loads(output.out) if "--json" in args else output.out


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("model, length", [("fw105", 2), ("ublox7", 64), ("mini", 64)])
def test_status_and_settings_without_receiver_requests(simulated, monkeypatch, capsys, platform, model, length):
    monkeypatch.setattr(sys, "platform", platform)
    clock = simulated(model)
    clock.serial = "private"
    rc, data = report(capsys, "--serial", clock.serial, "--json")
    assert rc == 0 and data["ok"] and data["simulated"]
    assert data["backend"] == "simulator"
    assert data["firmware"] == ("1.05" if model == "fw105" else "1.17")
    assert data["status"] == dict(pll_lock=True, clock_gps_flag=model != "ublox7",
                                  loss_count=1, report_bytes=length)
    assert data["settings"]["restore_limit_errors"] == []
    assert set(data["settings"]) == {"oscillator_hz", "restore_limit_errors"}
    assert not clock.commands


def test_distinguish_existing_oscillator_warning_from_transfer_error(simulated, capsys):
    clock = simulated("ublox7")
    g = cli.GPSDO()
    g.update(out1=True, out2=True, level=3, fin=97600, n3=1, n2_hs=10,
             n2_ls=6250, n1_hs=5, nc1_ls=122, nc2_ls=122, skew=0, bw=9)
    clock._load(g)
    rc, data = report(capsys, "--json")
    assert rc == 0 and data["ok"]
    assert data["settings"] == dict(oscillator_hz=6100000000, restore_limit_errors=["fosc"])
    rc, text = report(capsys)
    assert rc == 0 and "SIMULATION" in text and "6.100 GHz" in text and "fosc" in text


@pytest.mark.parametrize("method, missing", [("read", "status"), ("get_feature_report", "settings")])
def test_partial_report_redacts_backend_errors(simulated, capsys, monkeypatch, method, missing):
    clock = simulated("normal")
    def fail(*args):
        raise OSError("private device sim:0 failed")
    monkeypatch.setattr(clock, method, fail)
    rc, data = report(capsys, "--json")
    assert rc == 1 and not data["ok"] and len(data["errors"]) == 1
    assert data[missing] is None and (data["settings"] or data["status"])


def test_multiple_clocks_require_selection(simulated, capsys):
    simulated("mini", "normal")
    rc, data = report(capsys, "--json")
    assert rc == 1 and "Select one" in data["errors"][0]
    rc, data = report(capsys, "--device", "sim:0", "--json")
    assert rc == 0 and "Mini" in data["model"]


def test_no_matching_clock(simulated, capsys):
    simulated("normal")
    rc, data = report(capsys, "--serial", "private", "--json")
    assert rc == 1 and "No matching" in data["errors"][0]


@pytest.mark.parametrize("args", [
    ["report", "--device", "/Users", "private/clock"],
    ["inspect-backup", "/Users", "private/file"],
    ["report", "--device"], ["inspect-backup"],
])
def test_diagnostic_usage_errors_are_private(args, capsys):
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert "private" not in output.err and "--help" in output.err and not output.out
    assert cli.main([*args, "--json"]) == 2
    output = capsys.readouterr()
    assert not output.err and "private" not in output.out
    assert not json.loads(output.out)["ok"]


def test_backend_failure_does_not_disclose_identifiers(simulated, capsys, monkeypatch):
    simulated("normal")
    def fail(*args, **kwargs):
        raise OSError("private SIM00001 on sim:0")
    monkeypatch.setattr(cli.hid, "enumerate", fail)
    assert report(capsys)[0] == 1
    assert report(capsys, "--json")[0] == 1
