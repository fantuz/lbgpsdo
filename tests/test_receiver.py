"""
Offline tests for the receiver-based checks: status/monitor/doctor
--receiver, selftest, gps --survey, the firmware version and lbe142x with
cython-hidapi. They run against the simulated clocks of lbgpsdo_sim.py.
"""

import csv
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lbgpsdo                                      # noqa: E402
import lbgpsdo_sim                                  # noqa: E402
import lbe142x                                      # noqa: E402


@pytest.fixture
def sim(monkeypatch):
    def install(*scenarios):
        h = lbgpsdo_sim.SimulatedHid(scenarios or ( "normal", ))
        monkeypatch.setattr(lbgpsdo, "hid", h)
        return h
    return install


def run(capsys, *argv):
    rc = lbgpsdo.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


def no_position(text):
    return '"lat"' not in text and '"lon"' not in text and "height" not in text and "h_acc" not in text


def writes(clock):
    """Commands sent to a simulated clock other than receiver polls."""
    return [ c for c in clock.commands if not ( c[1] == 8 and c[4] == 0 and c[5] == 0 ) ]


#
# Firmware version (issue 5)
#

@pytest.mark.parametrize("release, text", [ ( 0x0117, "1.17" ), ( 0x0112, "1.12" ), ( 0x0109, "1.09" ),
                                            ( 0x0200, "2.00" ), ( 0x011a, "1.26" ) ])
def test_firmware_version_is_bcd(release, text):
    assert lbgpsdo.firmware_version(release) == text
    assert lbe142x.firmware_version(release) == text


def test_firmware_shown_as_the_vendor_numbers_it(sim, capsys):
    sim("ublox7")
    rc, out, _ = run(capsys, "detail")
    assert "Firmware:     1.17" in out
    rc, out, _ = run(capsys, "status", "--json")
    assert json.loads(out)[0]['firmware'] == "1.17"


#
# Receiver report and lock decision
#

def test_receiver_report_leaves_out_the_position(sim):
    sim("normal")
    with lbgpsdo.GPSDODevice.open() as d:
        raw = d.poll_gps_state(duration = 1)
        rep = d.read_receiver(version = True)
    assert 'lat' in raw['summary']         # the raw data has it ...
    text = json.dumps(rep)
    assert no_position(text)               # ... the report does not
    assert rep['fix_ok'] is True and rep['fix'] == "3D" and rep['satellites']['used'] == 9
    assert rep['time_acc_ns'] == 25 and rep['freq_acc_ppb'] == 0.31
    assert rep['antenna']['antenna'] == "OK" and rep['receiver']['hw_version'] == "00080000"


def test_receiver_report_without_fix_has_no_accuracy(sim):
    sim("nofix")
    with lbgpsdo.GPSDODevice.open() as d:
        rep = d.read_receiver()
    assert rep['fix_ok'] is False and 'time_acc_ns' not in rep and 'freq_acc_ppb' not in rep
    assert lbgpsdo.receiver_text(rep).startswith("no fix")


def test_receiver_report_when_nothing_answers():
    rep = lbgpsdo.receiver_report({ 'stats': { 'ubx_reports': 0 }, 'messages': {}, 'summary': {} })
    assert rep == { 'answered': False, 'fix': None, 'fix_ok': None }
    assert "no answer" in lbgpsdo.receiver_text(rep)


@pytest.mark.parametrize("sat, pll, fix, locked, source, disagrees", [
    ( False, True, True,  True,  "receiver",   True ),    # LBE-1418 with u-blox 7
    ( True,  True, False, False, "receiver",   True ),    # flag holds, receiver lost its fix
    ( True,  True, None,  True,  "clock flag", False ),   # receiver did not answer
    ( False, True, None,  False, "clock flag", False ),
    ( True,  False, True, False, "receiver",   False ),   # PLL decides as before
])
def test_lock_state(sat, pll, fix, locked, source, disagrees):
    status = { 'sat_lock': sat, 'pll_lock': pll, 'loss_count': 0 }
    rec = None if fix is None else { 'fix_ok': fix }
    ls = lbgpsdo.lock_state(status, rec)
    assert ls == { 'locked': locked, 'gps_from': source, 'flag_disagrees': disagrees }


def test_poll_asks_nav_sat_when_svinfo_gets_no_answer(sim, monkeypatch):
    h = sim("normal")
    clock = h.clocks[0]
    original = clock._ubx_payload
    monkeypatch.setattr(clock, "_ubx_payload", lambda c, i: None if ( c, i ) == ( 0x01, 0x30 ) else original(c, i))
    with lbgpsdo.GPSDODevice.open() as d:
        d.POLL_MIN_WAIT_S = 0.2
        rep = d.read_receiver(duration = 0.8)
    asked = [ ( c[2], c[3] ) for c in clock.commands if c[1] == 8 ]
    assert ( 0x01, 0x35 ) in asked and rep['satellites']['tracked'] == 6


def test_poll_stops_waiting_once_answered(sim):
    import time
    sim("ublox7")
    with lbgpsdo.GPSDODevice.open() as d:
        start = time.monotonic()
        d.poll_gps_state(duration = 10)
    # Five messages with up to 2 s each; the simulated receiver answers at once.
    assert time.monotonic() - start < 2


#
# status --receiver (issue 7)
#

def test_status_receiver_check_passes_on_a_clock_with_a_wrong_flag(sim, capsys):
    sim("ublox7")
    rc, out, _ = run(capsys, "status", "--check")
    assert rc == 3 and "SAT unlocked" in out
    rc, out, _ = run(capsys, "status", "--receiver", "--check")
    assert rc == 0
    assert "SAT unlocked" in out and "receiver: 3D fix (valid), 9 of 12 satellites used" in out
    assert "disagrees" in out and "LOCKED" in out


def test_status_receiver_check_fails_without_fix(sim, capsys):
    sim("nofix")
    rc, out, _ = run(capsys, "status", "-r", "--check")
    assert rc == 3 and "NOT LOCKED" in out and "receiver: no fix" in out


def test_status_receiver_json_shows_both_values(sim, capsys):
    sim("ublox7", "normal")
    rc, out, _ = run(capsys, "status", "--receiver", "--json")
    data = json.loads(out)
    assert no_position(out)
    first, second = data
    assert first['status']['sat_lock'] is False and first['receiver']['fix_ok'] is True
    assert first['status']['locked'] is True and first['status']['gps_from'] == "receiver"
    assert first['status']['flag_disagrees'] is True
    assert second['status']['flag_disagrees'] is False


def test_status_receiver_writes_nothing(sim, capsys):
    h = sim("ublox7")
    run(capsys, "status", "--receiver")
    assert writes(h.clocks[0]) == []


#
# monitor and doctor --receiver
#

def test_monitor_receiver(sim, capsys, tmp_path):
    sim("ublox7")
    prom = tmp_path / "lbgpsdo.prom"
    rc, out, _ = run(capsys, "monitor", "--receiver", "-n", "2", "-i", "0.05", "--prometheus-file", str(prom))
    assert rc == 0
    assert "SAT UNLOCKED" in out and "RX 3D 9 sats tAcc 25 ns  LOCKED" in out
    metrics = prom.read_text()
    assert 'lbgpsdo_locked{serial="SIM00001"} 1' in metrics
    assert 'lbgpsdo_sat_locked{serial="SIM00001"} 0' in metrics
    assert 'lbgpsdo_receiver_fix{serial="SIM00001"} 1' in metrics
    assert 'lbgpsdo_receiver_satellites_used{serial="SIM00001"} 9' in metrics
    assert 'lbgpsdo_receiver_time_accuracy_seconds{serial="SIM00001"} 2.5e-08' in metrics
    assert 'lbgpsdo_receiver_frequency_accuracy_ppb{serial="SIM00001"} 0.31' in metrics


def test_monitor_without_receiver_is_unchanged(sim, capsys, tmp_path):
    sim("ublox7")
    prom = tmp_path / "lbgpsdo.prom"
    rc, out, _ = run(capsys, "monitor", "-n", "1", "-i", "0.05", "--prometheus-file", str(prom))
    assert rc == 3 and "RX" not in out and "lbgpsdo_receiver" not in prom.read_text()


def test_monitor_reports_receiver_fix_changes(sim, capsys):
    h = sim("normal")
    m = lbgpsdo.Monitor(receiver = True)
    try:
        m.sample()
        h.clocks[0].receiver_fix = False
        samples, events = m.sample()
    finally:
        m.close()
    kinds = [ e['event'] for e in events ]
    assert "receiver_fix_lost" in kinds and samples[0]['locked'] is False
    assert no_position(json.dumps(samples))


def test_doctor_receiver(sim, capsys, monkeypatch):
    sim("ublox7")
    monkeypatch.setattr(os, "access", lambda p, m: True)
    rc, out, _ = run(capsys, "doctor", "--receiver", "--json")
    checks = { c['check']: c for c in json.loads(out) }
    assert checks['device SIM00001 (sim:0)']['status'] == "ok"
    assert "GPS flag NOT locked" in checks['device SIM00001 (sim:0)']['detail']
    assert checks['receiver SIM00001']['status'] == "ok"
    assert "disagrees" in checks['receiver SIM00001']['detail']
    rc, out, _ = run(capsys, "doctor", "--json")
    checks = { c['check']: c for c in json.loads(out) }
    assert checks['device SIM00001 (sim:0)']['status'] == "warn" and 'receiver SIM00001' not in checks


#
# selftest
#

def test_selftest_passes_and_writes_nothing(sim, capsys):
    h = sim("normal")
    rc, out, _ = run(capsys, "selftest", "--json")
    assert rc == 0 and no_position(out)
    checks = { c['check']: c for c in json.loads(out)[0]['checks'] }
    assert all(c['status'] == "ok" for c in checks.values()), checks
    assert set(checks) >= { "device", "status reports", "PLL lock", "settings", "frequency plan", "backup",
                            "receiver", "antenna", "fix", "satellites", "reference accuracy", "GPS flag", "lock" }
    assert checks['reference accuracy']['value'] == { 'time_acc_ns': 25, 'freq_acc_ppb': 0.31 }
    assert "0.0031 Hz at 10000000 Hz" in checks['reference accuracy']['detail']
    assert writes(h.clocks[0]) == []


def test_selftest_on_a_clock_with_a_wrong_flag(sim, capsys):
    sim("ublox7")
    rc, out, _ = run(capsys, "selftest")
    assert rc == 0 and "PASSED: 0 failed, 1 warnings" in out
    assert "[WARN] GPS flag" in out and "Known fault" in out and "[OK  ] lock" in out
    rc, out, _ = run(capsys, "selftest", "--strict")
    assert rc == 3


def test_selftest_without_fix_warns(sim, capsys):
    sim("nofix")
    rc, out, _ = run(capsys, "selftest", "--json")
    checks = { c['check']: c for c in json.loads(out)[0]['checks'] }
    assert rc == 0 and checks['fix']['status'] == "warn" and checks['lock']['status'] == "warn"
    assert "reference accuracy" not in checks


def test_selftest_fails_on_unlocked_pll(sim, capsys):
    import time
    h = sim("normal")
    h.clocks[0].pll_locked_at = time.monotonic() + 60
    rc, out, _ = run(capsys, "selftest", "--reports", "3")
    assert rc == 1 and "[FAIL] PLL lock" in out and "FAILED" in out


def test_selftest_fails_when_settings_reads_differ(sim, capsys, monkeypatch):
    h = sim("normal")
    clock = h.clocks[0]
    reads = []
    original = clock.get_feature_report

    def flaky(report_id, size):
        data = bytearray(original(report_id, size))
        reads.append(1)
        if len(reads) == 2:
            data[len(data) - 60 + 19] ^= 1      # skew differs in one read (Windows adds an ID byte)
        return bytes(data)

    monkeypatch.setattr(clock, "get_feature_report", flaky)
    rc, out, _ = run(capsys, "selftest", "--reports", "2")
    assert rc == 1 and "[FAIL] settings" in out and "skew" in out


@pytest.mark.parametrize("serial", [None, "", "0", "0000000000"])
def test_selftest_warns_about_zero_serial(sim, capsys, serial):
    h = sim("normal")
    h.clocks[0].serial = serial
    rc, out, _ = run(capsys, "selftest", "--reports", "2")
    assert "[WARN] device" in out and "no serial number" in out


#
# gps --survey
#

def test_survey_summary_and_csv(sim, capsys, tmp_path):
    h = sim("ublox7")
    path = tmp_path / "survey.csv"
    rc, out, _ = run(capsys, "gps", "--survey", "0.3", "--interval", "0.1", "--csv", str(path))
    assert rc == 0
    assert "Survey: 4 samples" in out and "fix 100.0 % of the time" in out
    assert "time accuracy      min / median / max  25 / 25 / 25 ns" in out
    assert "sky, mean C/N0     N 41" in out
    assert "GPS flag said unlocked all the time" in out
    rows = list(csv.DictReader(path.open()))
    assert len(rows) == 4 and rows[0]['fix'] == "3D" and rows[0]['sats_used'] == "9"
    assert set(rows[0]) == set(lbgpsdo.SURVEY_CSV_FIELDS) and no_position(path.read_text())
    assert writes(h.clocks[0]) == []


def test_survey_json_counts_fix_loss(sim, capsys, monkeypatch):
    h = sim("normal")
    clock = h.clocks[0]
    samples = []

    def callback(sample):
        samples.append(sample)
        clock.receiver_fix = len(samples) not in ( 2, 3 )

    with lbgpsdo.GPSDODevice.open() as d:
        result = lbgpsdo.survey(d, 0.4, interval = 0.1, callback = callback, poll_duration = 0.5)
    s = result['summary']
    assert s['samples'] == 5 and s['fix_lost'] == 1 and s['fix_percent'] == 60.0
    assert "no valid fix in 2 of 5 samples" in " ".join(s['notes'])
    assert no_position(json.dumps(result))


def test_survey_says_when_an_answer_is_missing(sim, capsys, monkeypatch):
    h = sim("ublox7")
    clock = h.clocks[0]
    original = clock._ubx_payload
    polls = []

    def payload(c, i):
        if ( c, i ) == ( 0x01, 0x30 ):
            polls.append(1)
            if len(polls) == 2:
                return None         # the second satellite answer gets lost
        return original(c, i)

    monkeypatch.setattr(clock, "_ubx_payload", payload)
    monkeypatch.setattr(lbgpsdo.GPSDODevice, "POLL_MIN_WAIT_S", 0.1)
    rc, out, _ = run(capsys, "gps", "--survey", "0.2", "--interval", "0.1", "-t", "0.4")
    assert rc == 0
    assert "no satellite answer" in out
    assert "receiver answered 3 (1 incompletely)" in out
    assert "miss part of the receiver's answer" in out


def test_survey_names_weak_sky_sectors():
    sky = lbgpsdo._Sky()
    sats = [ { 'cno': 40, 'elev': 40, 'azim': az, 'used': True } for az in ( 0, 90, 180 ) ] + \
           [ { 'cno': 20, 'elev': 10, 'azim': 270, 'used': False } ]
    for _ in range(3):
        sky.add(sats + [ { 'cno': 30, 'elev': -91, 'azim': 0, 'used': False } ])   # unknown elevation is skipped
    sample = dict(elapsed_s = 0, answered = True, fix = "3D", fix_ok = True, pll_lock = True, sat_lock = True,
                  locked = True, loss_count = 0, sats_used = 3, sats_tracked = 4, cno_used_mean = 40, cno_max = 40,
                  pdop = 1.2, antenna = "OK", jamming = "ok", time_acc_ns = 20, freq_acc_ppb = 0.2)
    s = lbgpsdo.survey_summary([ sample ], sky.result())
    az = { r['sector']: r for r in s['sky']['azimuth'] }
    assert az['N']['readings'] == 3 and az['W']['cno_mean'] == 20 and az['W']['used_percent'] == 0
    assert az['NE']['readings'] == 0 and az['NE']['cno_mean'] is None
    el = { r['band'].split()[0]: r for r in s['sky']['elevation'] }
    assert el['low']['readings'] == 3 and el['middle']['readings'] == 9
    assert any("Signals from W" in n for n in s['notes'])


def test_survey_rejects_bad_numbers(sim, capsys):
    sim("normal")
    rc, out, _ = run(capsys, "gps", "--survey", "0")
    assert rc == 2 and "positive" in out


#
# lbe142x with cython-hidapi (issue 9)
#

class FakeCython142x(object):
    """An LBE-1421 behind the calling convention of cython-hidapi."""

    def __init__(self):
        import test_lbe142x
        self.dev = test_lbe142x.Fake142x(0x2444)

    def open_path(self, path):
        assert path == b"/dev/hidraw7"

    def get_serial_number_string(self):
        return "SN7"

    def send_feature_report(self, data):
        return self.dev.send_feature_report(data)

    def get_feature_report(self, report_id, size):
        return list(self.dev.get_feature_report(report_id, size))

    def close(self):
        pass


@pytest.mark.parametrize("hidraw", [ True, False ])
def test_lbe142x_works_with_cython_hidapi(monkeypatch, capsys, hidraw):
    sys.path.insert(0, os.path.dirname(__file__))
    dev = FakeCython142x()
    infos = [ { 'path': b"/dev/hidraw7", 'vendor_id': 0x1dd2, 'product_id': 0x2444,
                'manufacturer_string': "Leo Bodnar Electronics", 'product_string': "LBE-1421",
                'serial_number': "SN7", 'release_number': 0x0109 } ]

    def module(name, real):
        m = types.ModuleType(name)
        m.device = lambda: dev if real else None
        m.enumerate = lambda vid = 0, pid = 0: list(infos)
        return m

    monkeypatch.setattr(lbe142x, "hid", None)
    monkeypatch.setattr(lbgpsdo.sys, "platform", "linux")
    monkeypatch.setattr(lbe142x.time, "sleep", lambda s: None)
    monkeypatch.setitem(sys.modules, "hid", module("hid", not hidraw))
    monkeypatch.setitem(sys.modules, "hidraw", module("hidraw", True) if hidraw else None)

    rc = lbe142x.main([ "status", "--json" ])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data[0]['model'] == "LBE-1421" and data[0]['firmware'] == "1.09"
    rc = lbe142x.main([ "modify", "--f1", "12e6", "--json" ])
    capsys.readouterr()
    assert rc == 0 and dev.dev.f1 == 12000000
    assert isinstance(lbe142x.hid, lbgpsdo._CythonHidapi)
    assert lbe142x.hid.module.__name__ == ( "hidraw" if hidraw else "hid" )


#
# Firmware 1.05: no room for receiver data (issue 16)
#

def test_fw105_simulated_clock(sim):
    h = sim("fw105")
    clock = h.clocks[0]
    assert clock.dinfo()['release_number'] == 0x0105
    assert len(clock.read(64, 10)) == 2
    assert len(lbgpsdo_sim.SimulatedClock(0, "normal").read(64, 10)) == 64


def test_status_receiver_on_fw105_goes_by_the_flag(sim, capsys):
    h = sim("fw105")
    rc, out, _ = run(capsys, "status", "--receiver", "--check")
    assert rc == 0 and "receiver: not asked: this clock cannot pass receiver data on" in out and "LOCKED" in out
    rc, out, _ = run(capsys, "status", "--receiver", "--json")
    st = json.loads(out)[0]
    assert st['receiver']['receiver_data'] is False and st['status']['gps_from'] == "clock flag"
    assert h.clocks[0].commands == []


def test_doctor_selftest_monitor_send_no_receiver_query_on_fw105(sim, capsys, tmp_path):
    h = sim("fw105")
    checks = lbgpsdo.doctor(receiver = True)
    rec = [ c for c in checks if c['check'].startswith("receiver") ][0]
    assert rec['status'] == "warn" and rec['detail'].startswith("not asked")
    with lbgpsdo.GPSDODevice.open() as d:
        checks = lbgpsdo.selftest(d, reports = 3)
    rec = [ c for c in checks if c['check'] == "receiver" ][0]
    assert rec['status'] == "warn" and rec['value'] == { 'report_length': 2 }
    assert [ c for c in checks if c['check'] == "lock" ][0]['status'] == "ok"
    rc, out, _ = run(capsys, "monitor", "--receiver", "-n", "1", "-i", "0.05")
    assert rc == 0 and "RX cannot be asked  LOCKED" in out
    assert h.clocks[0].commands == []
