"""
Tests for the desktop window (lbgpsdo_gui.py) and the simulated clock
(lbgpsdo_sim.py). The logic tests need neither a display nor tkinter; the
window test runs only where tkinter and a display are available.
"""

import json
import os
import shutil
import struct
import subprocess
import sys
from fractions import Fraction

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lbgpsdo                                         # noqa: E402
import lbgpsdo_gui as gui                              # noqa: E402
import lbgpsdo_sim                                     # noqa: E402
from lbgpsdo import GPSDO, GPSDOConfigurationException, UBXParser   # noqa: E402


ROOT = os.path.join(os.path.dirname(__file__), "..")


@pytest.fixture
def sim(monkeypatch):
    def install(*kinds):
        h = lbgpsdo_sim.SimulatedHid(kinds or ( "normal", ))
        monkeypatch.setattr(lbgpsdo, "hid", h)
        return h
    return install


@pytest.fixture
def backups(tmp_path, monkeypatch):
    monkeypatch.setenv("LBGPSDO_BACKUPS", str(tmp_path / "backups"))
    return tmp_path / "backups"


def session(h, index = 0):
    return gui.ClockSession(h.clocks[index].dinfo())


#
# Frequencies
#

@pytest.mark.parametrize("text, hz", [
    ( "10 MHz", 10000000 ),
    ( "10M", 10000000 ),
    ( "10mhz", 10000000 ),
    ( "28.8 MHz", 28800000 ),
    ( "28,8 MHz", 28800000 ),
    ( "10e6", 10000000 ),
    ( "25000000", 25000000 ),
    ( "25 000 000 Hz", 25000000 ),
    ( "1.5 kHz", 1500 ),
    ( "450", 450 ),
    ( "1000000/3", Fraction(1000000, 3) ),
    ( "1000000/3 Hz", Fraction(1000000, 3) ),
])
def test_parse_frequency(text, hz):
    assert gui.parse_frequency(text) == hz


@pytest.mark.parametrize("text", [ "", "MHz", "ten", "0", "-5 MHz", "10 MHzz" ])
def test_parse_frequency_rejects(text):
    with pytest.raises(GPSDOConfigurationException):
        gui.parse_frequency(text)


@pytest.mark.parametrize("value, text", [
    ( 10000000, "10 MHz" ),
    ( 28800000, "28.8 MHz" ),
    ( 10700001, "10.700001 MHz" ),
    ( 1500, "1.5 kHz" ),
    ( 450, "450 Hz" ),
    ( Fraction(1000000, 3), "1000000/3 Hz" ),
    ( None, "?" ),
])
def test_format_frequency(value, text):
    assert gui.format_frequency(value) == text


@pytest.mark.parametrize("value", [ 10000000, 28800000, 10700001, 1500, 450, Fraction(1000000, 3), 808000000 ])
def test_format_parse_round_trip(value):
    assert gui.parse_frequency(gui.format_frequency(value)) == value


def test_level_text_uses_measured_levels():
    assert gui.level_text(0) == "8 mA (1.06 V peak to peak into 50 Ω)"
    assert gui.level_text(3) == "32 mA (2.10 V peak to peak into 50 Ω)"
    assert gui.level_text(None) == "?"


#
# Planning a change
#

def current_config():
    g = GPSDO()
    g.update(out1 = True, out2 = True, level = 0, skew = 0, bw = 15, **GPSDO.solve(10000000, 25000000))
    return { k: getattr(g, k) for k in lbgpsdo.CONFIG_KEYS }, ( Fraction(10000000), Fraction(25000000) )


def test_level_and_output_change_keeps_the_pll():
    current, fout = current_config()
    new, changes, freq = gui.plan_change(current, fout, dict(out1 = True, out2 = False, f1 = fout[0], f2 = fout[1], level = 3))
    assert { k for k, _, _ in changes } == { 'out2', 'level' }
    assert not gui.changes_pll(changes)
    lines = gui.describe_changes(changes, { 'fout1': fout[0], 'fout2': fout[1] }, freq)
    assert lines == [ "Output 2: switch off",
                      "Drive level (both outputs): 8 mA (1.06 V peak to peak into 50 Ω) to 32 mA (2.10 V peak to peak into 50 Ω)" ]


def test_frequency_change_solves_and_warns():
    current, fout = current_config()
    new, changes, freq = gui.plan_change(current, fout, dict(out1 = True, out2 = True, f1 = 10000000, f2 = 27000000, level = 0))
    assert freq['fout1'] == 10000000 and freq['fout2'] == 27000000
    assert gui.changes_pll(changes)
    lines = gui.describe_changes(changes, { 'fout1': fout[0], 'fout2': fout[1] }, freq)
    assert lines[0] == "Output 2 frequency: 25 MHz to 27 MHz"
    assert lines[-1].startswith("PLL settings: ")


def test_no_change_gives_no_changes():
    current, fout = current_config()
    _, changes, _ = gui.plan_change(current, fout, dict(out1 = True, out2 = True, f1 = fout[0], f2 = fout[1], level = 0))
    assert changes == []


def test_impossible_pair_is_refused():
    current, fout = current_config()
    with pytest.raises(GPSDOConfigurationException):
        gui.plan_change(current, fout, dict(out1 = True, out2 = True, f1 = 10000000, f2 = 28800000, level = 0))


def test_mini_ignores_output_2():
    current, fout = current_config()
    new, changes, freq = gui.plan_change(current, fout, dict(out1 = True, out2 = False, f1 = 27000000, f2 = None, level = 0),
                                         single_output = True)
    assert new['out2'] is True
    assert freq['fout1'] == 27000000
    assert all(not line.startswith("Output 2") for line in gui.describe_changes(changes, {}, freq, single_output = True))


#
# Receiver view and verdict
#

def pvt_payload(lat, lon, fix = 3):
    head = struct.pack("<IHBBBBBBIiBBBBiiiiII", 1000, 2026, 12, 20, 12, 0, 0, 0x07, 30, 0,
                       fix, 0x01 if fix else 0, 0, 8, int(lon * 1e7), int(lat * 1e7), 512345, 498765, 2500, 4000)
    p = bytearray(92)
    p[0:48] = head
    return bytes(p)


def poll_result(messages, ubx = True):
    latest = { m['type']: m for m in messages }
    return { 'messages': latest, 'summary': UBXParser.summary(latest),
             'stats': { 'reports': 10, 'ubx_reports': 5 if ubx else 0 },
             'status': { 'loss_count': 1, 'sat_lock': False, 'pll_lock': True } }


def test_receiver_view_never_shows_the_position():
    pvt = UBXParser.decode(0x01, 0x07, pvt_payload(47.376887, 8.541694))
    view = gui.receiver_view(poll_result([ pvt ]))
    text = json.dumps(view)
    for secret in ( "47.37", "8.54", "512.3", "498.7" ):
        assert secret not in text
    assert view['fix_ok'] is True
    assert ( "Fix", "3D fix, valid" ) in view['rows']
    assert ( "UTC", "2026-12-20 12:00:00" ) in view['rows']


def test_receiver_view_without_answer():
    view = gui.receiver_view(poll_result([], ubx = False))
    assert view['answered'] is False and view['fix_ok'] is None


def test_receiver_view_from_simulated_clock(sim):
    h = sim("ublox7")
    s = session(h)
    try:
        r = s.read_receiver(duration = 0.6)
    finally:
        s.close()
    rows = dict(r['view']['rows'])
    assert r['view']['fix_ok'] is True
    assert rows['Satellites'].startswith("9 used of 11 tracked")
    assert rows['Antenna'] == "OK, power on"
    assert rows['Receiver'] == "software 1.00 (59842), hardware 00040007"
    assert rows['Accuracy'] == "time ±25 ns, frequency ±0.31 ppb (receiver's estimate)"


def test_receiver_view_on_a_clock_without_receiver_data(sim):
    h = sim("fw105")
    s = session(h)
    try:
        r = s.read_receiver(duration = 0.6)
    finally:
        s.close()
    assert r['view']['receiver_data'] is False and r['view']['fix_ok'] is None
    assert r['view']['rows'] == [ ( "Receiver", gui.NO_RECEIVER_DATA_ROW ) ]
    assert h.clocks[0].commands == []
    flag_off = dict(sat_lock = False, pll_lock = True)
    assert gui.verdict(flag_off, r['view'])[1] == "PLL locked, the clock reports no GPS lock"
    assert gui.verdict(dict(sat_lock = True, pll_lock = True), r['view'])[0] == "good"


def test_session_identity_shows_vendor_firmware_number(sim):
    h = sim("ublox7")
    s = session(h)
    try:
        assert s.identity['firmware'] == "1.17" and s.identity['bcd'] == "0x0117"
    finally:
        s.close()


@pytest.mark.parametrize("status, fix, level", [
    ( None, None, "unknown" ),
    ( dict(sat_lock = True, pll_lock = False), True, "bad" ),
    ( dict(sat_lock = False, pll_lock = True), True, "good" ),
    ( dict(sat_lock = True, pll_lock = True), False, "warn" ),
    ( dict(sat_lock = True, pll_lock = True), None, "good" ),
    ( dict(sat_lock = False, pll_lock = True), None, "warn" ),
])
def test_verdict(status, fix, level):
    receiver = None if fix is None else { 'fix_ok': fix }
    assert gui.verdict(status, receiver)[0] == level


def test_verdict_explains_a_wrong_gps_flag():
    _, _, note = gui.verdict(dict(sat_lock = False, pll_lock = True), { 'fix_ok': True })
    assert note == gui.FLAG_NOTE
    assert gui.verdict(dict(sat_lock = True, pll_lock = True), { 'fix_ok': True })[2] == ""


#
# Reconnecting
#

def test_reconnect_waits_longer_after_each_failed_read():
    assert [ gui.reconnect_delay(n) for n in ( 1, 2, 3, 4, 5, 6, 7 ) ] == [ 3, 6, 12, 24, 48, 60, 60 ]
    assert gui.reconnect_delay(2, first = 1) == 2


def test_lost_banner_tells_unplugged_from_unreadable():
    assert gui.lost_banner("gone", 1, 3)[0] == "Clock disconnected"
    head, text = gui.lost_banner("read error", 3, 12)
    assert head == "Cannot read the clock"
    assert "connected but could not be read 3 times in a row" in text and "12 s" in text


def test_simulated_clock_with_unreadable_settings(sim):
    h = sim()
    h.clocks[0].settings_read_fails = True
    s = session(h)
    try:
        with pytest.raises(lbgpsdo.GPSDODeviceError):
            s.snapshot()
    finally:
        s.close()


#
# Sessions on the simulated clock
#

@pytest.fixture
def high_oscillator(sim):
    # Both outputs are 10 MHz and only the oscillator check fails. 6.2 GHz
    # is above the chip's range and, unlike 6.1 GHz, no factory setting.
    h = sim("ublox7")
    g = GPSDO()
    g.update(out1=True, out2=True, level=3, fin=99200, n3=1, n2_hs=10,
             n2_ls=6250, n1_hs=5, nc1_ls=124, nc2_ls=124, skew=0, bw=9)
    h.clocks[0]._load(g)
    s = session(h)
    try:
        yield s, h.clocks[0]
    finally:
        s.close()


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("edit, commands", [
    (dict(out2=False), [1]), (dict(level=2), [3]), (dict(out1=False, level=1), [3, 1]),
])
def test_output_only_keeps_existing_oscillator(high_oscillator, backups, monkeypatch, platform, edit, commands):
    monkeypatch.setattr(sys, "platform", platform)
    s, dev = high_oscillator
    before = s.snapshot()
    assert set(before['errors']) == {'fosc'}
    assert before['freq']['fosc'] == 6200000000
    fout = before['freq']['fout1'], before['freq']['fout2']
    assert fout == (10000000, 10000000)
    wanted = dict(out1=True, out2=True, level=3, f1=fout[0], f2=fout[1])
    wanted.update(edit)
    target, changes, freq = gui.plan_change(before['config'], fout, wanted)
    assert not gui.changes_pll(changes) and freq == before['freq']
    warning = gui.review_warning(changes, freq, before['config'])
    assert 'Standard restore will reject' in warning and 'editor' in warning
    assert "6.200 GHz" in warning and "unchanged" in warning
    path = s.write(before['config'], target)
    assert [c[1] for c in dev.commands] == commands
    data, meta = gui.load_settings_file(path)
    assert data == before['config']
    assert '6.200 GHz' in meta['restore_warning']
    after = s.snapshot()
    assert after['config'] == dict(before['config'], **edit)
    assert after['errors'] == before['errors']


def test_oscillator_limits_still_apply_to_restore_pll_and_cli(high_oscillator, backups):
    s, dev = high_oscillator
    current = s.snapshot()['config']
    with pytest.raises(GPSDOConfigurationException, match="fosc"):
        gui.plan_config(current, dict(current, out2=False))
    with pytest.raises(GPSDOConfigurationException, match="fosc"):
        s.write(current, dict(current, bw=8, out2=False))
    s.device.update(**dict(current, out2=False))
    with pytest.raises(GPSDOConfigurationException, match="fosc"):
        s.device.write()
    assert not dev.commands


def test_frequency_edit_from_high_oscillator_needs_valid_new_plan(high_oscillator, backups):
    s, dev = high_oscillator
    current = s.snapshot()['config']
    target, changes, freq = gui.plan_change(current, (10000000, 10000000),
                                            dict(out1=True, out2=True, level=3, f1=10000000, f2=25000000))
    assert GPSDO.LIMIT_FOSC_MIN <= freq['fosc'] <= GPSDO.LIMIT_FOSC_MAX
    warning = gui.review_warning(changes, freq, current)
    assert gui.PLL_WARNING in warning and 'reference only' in warning and '6.200 GHz' in warning
    path = s.write(current, target)
    assert 'restore_warning' in gui.load_settings_file(path)[1]
    assert [c[1] for c in dev.commands] == [4]
    assert not s.snapshot()['errors']


def test_manual_backup_reports_restore_limits(high_oscillator, tmp_path):
    s, dev = high_oscillator
    path = tmp_path / "manual.json"
    value = s.save_backup(path, report=True)
    data, meta = gui.load_settings_file(path)
    assert value == (path, meta['restore_warning'])
    app = object.__new__(gui.App)
    messages = []
    app.log = lambda text: None
    app.show_info = lambda title, text: messages.append((title, text))
    app._on_backup(True, value)
    assert messages == [("Backup saved for reference only", meta['restore_warning'])]
    assert "6.200 GHz" in messages[0][1]
    with pytest.raises(GPSDOConfigurationException, match="fosc"):
        gui.plan_config(s.snapshot()['config'], data)
    assert not dev.commands


def test_factory_setting_survives_change_and_restore(sim, backups):
    """A frequency change on a clock in factory state can be undone."""
    h = sim("factory")
    s = gui.ClockSession(h.clocks[0].dinfo(), only_clock=True)
    try:
        snap = s.snapshot()
        factory = snap['config']
        assert snap['freq']['fosc'] == 6100000000 and not snap['errors']
        new, changes, freq = gui.plan_change(factory, (10000000, 10000000),
                                             dict(out1=True, out2=True, level=3, f1=10000000, f2=25000000))
        # The solver itself stays inside the chip's range.
        assert GPSDO.LIMIT_FOSC_MIN <= freq['fosc'] <= GPSDO.LIMIT_FOSC_MAX
        assert gui.review_warning(changes, freq, factory) == gui.PLL_WARNING
        data, meta = gui.load_settings_file(s.write(factory, new))
        assert 'restore_warning' not in meta
        _, changes, freq = gui.plan_change(factory, (10000000, 10000000),
                                           dict(out1=True, out2=True, level=2, f1=10000000, f2=10000000))
        assert not gui.changes_pll(changes) and gui.review_warning(changes, freq, factory) == ""
        s.write(s.snapshot()['config'], gui.plan_config(new, gui.config_with(new, data))[0])
        assert s.snapshot()['config'] == factory
    finally:
        s.close()


def test_valid_settings_get_no_restore_warning(sim, tmp_path):
    h = sim()
    s = session(h)
    try:
        current = s.snapshot()['config']
        new, changes, freq = gui.plan_config(current, dict(current, bw=8))
        assert gui.review_warning(changes, freq, current) == gui.PLL_WARNING
        path = tmp_path / "valid.json"
        assert s.save_backup(path, report=True) == (path, None)
    finally:
        s.close()


def test_output_only_does_not_hide_other_errors(high_oscillator):
    s, dev = high_oscillator
    current = dict(s.snapshot()['config'], skew=123)
    with pytest.raises(GPSDOConfigurationException, match="skew"):
        gui.plan_change(current, (10000000, 10000000),
                        dict(out1=True, out2=False, level=3, f1=10000000, f2=10000000))
    assert not dev.commands


def test_stale_controls_after_backup_send_nothing(high_oscillator, backups, monkeypatch):
    s, dev = high_oscillator
    current = s.snapshot()['config']
    original = gui.write_backup
    def change_during_backup(*args, **kwargs):
        path = original(*args, **kwargs)
        dev.state[20] = 8  # PLL bandwidth changed after the review
        return path
    monkeypatch.setattr(gui, "write_backup", change_during_backup)
    with pytest.raises(gui.WriteCheckError, match="changed"):
        s.write(current, dict(current, out2=False))
    assert not dev.commands


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("operation", ["frequency", "restore"])
def test_stale_pll_change_after_backup_sends_nothing(sim, backups, tmp_path, monkeypatch, platform, operation):
    monkeypatch.setattr(sys, "platform", platform)
    h = sim()
    dev = h.clocks[0]
    s = session(h)
    try:
        if operation == "restore":
            path = s.save_backup(tmp_path / "original.json")
            dev.state[20] = 8  # The backup now has a different PLL bandwidth.
        snap = s.snapshot()
        current = snap['config']
        if operation == "restore":
            data, _ = gui.load_settings_file(path)
            target, changes, _ = gui.plan_config(current, gui.config_with(current, data))
        else:
            fout = snap['freq']['fout1'], snap['freq']['fout2']
            target, changes, _ = gui.plan_change(current, fout, dict(
                out1=True, out2=True, f1=fout[0], f2=27000000, level=current['level']))
        assert gui.changes_pll(changes) and target['level'] == current['level']

        original = gui.write_backup

        def change_during_backup(*args, **kwargs):
            path = original(*args, **kwargs)
            dev.state[1] = 1  # An unrelated drive change after the user's review.
            return path

        monkeypatch.setattr(gui, "write_backup", change_during_backup)
        with pytest.raises(gui.WriteCheckError, match="changed"):
            s.write(current, target)
        assert not dev.commands
        assert s.snapshot()['config'] == dict(current, level=1)
    finally:
        s.close()


def test_forced_write_still_checks_reviewed_settings(sim):
    h = sim()
    s = session(h)
    try:
        current = s.device.read_config()
        h.clocks[0].state[20] = 8
        with pytest.raises(lbgpsdo.GPSDOSettingsChanged):
            s.device.write(overwrite=True, expected=current)
        assert not h.clocks[0].commands
    finally:
        s.close()


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_write_backs_up_writes_and_reads_back(sim, backups, platform, monkeypatch):
    monkeypatch.setattr(sys, "platform", platform)
    h = sim()
    s = session(h)
    try:
        snap = s.snapshot()
        new, changes, _ = gui.plan_change(snap['config'], ( snap['freq']['fout1'], snap['freq']['fout2'] ),
                                          dict(out1 = True, out2 = True, f1 = 10000000, f2 = 27000000, level = 2))
        path = s.write(snap['config'], new)
        after = s.snapshot()
        data, meta = gui.load_settings_file(path)
        lbgpsdo.check_backup_target(meta, s.identity['serial'], s.identity['usb_id'])
        restore, _, _ = gui.plan_config(after['config'], gui.config_with(after['config'], data))
        assert s.write(after['config'], restore) != path
        assert s.snapshot()['config'] == snap['config']
    finally:
        s.close()
    assert after['freq']['fout1'] == snap['freq']['fout1']
    assert after['freq']['fout2'] == 27000000 and after['config']['level'] == 2
    with open(path) as f:
        saved = json.load(f)
    assert lbgpsdo.config_from_json(saved) == snap['config']
    assert 'restore_warning' not in saved['meta']
    assert saved['meta']['serial'] == "SIM00001"
    assert saved['meta']['fout2'] == { 'value': 25000000.0, 'exact': "25000000/1" }
    assert os.path.dirname(path) == str(backups)


def test_level_change_sends_no_pll_command(sim, backups):
    h = sim()
    s = session(h)
    try:
        snap = s.snapshot()
        new, _, _ = gui.plan_change(snap['config'], ( snap['freq']['fout1'], snap['freq']['fout2'] ),
                                    dict(out1 = True, out2 = True, f1 = snap['freq']['fout1'], f2 = snap['freq']['fout2'], level = 3))
        sent = len(h.clocks[0].commands)
        s.write(snap['config'], new)
    finally:
        s.close()
    assert [ c[1] for c in h.clocks[0].commands[sent:] ] == [ 3 ]


def test_write_refuses_when_the_clock_changed_meanwhile(sim, backups):
    h = sim()
    s = session(h)
    try:
        snap = s.snapshot()
        h.clocks[0].state[1] = 2            # someone else changed the level
        new = dict(snap['config'], level = 3)
        sent = len(h.clocks[0].commands)
        with pytest.raises(gui.WriteCheckError):
            s.write(snap['config'], new)
    finally:
        s.close()
    assert h.clocks[0].commands[sent:] == []
    assert not backups.exists()


def test_write_reports_a_read_back_mismatch(sim, backups, monkeypatch):
    h = sim()
    clock = h.clocks[0]
    original = clock.send_feature_report

    def lossy(data):
        result = original(data)
        if data[1] == 3:
            clock.state[1] = 0              # the clock ignores the level
        return result

    monkeypatch.setattr(clock, "send_feature_report", lossy)
    s = session(h)
    try:
        snap = s.snapshot()
        with pytest.raises(gui.WriteCheckError) as e:
            s.write(snap['config'], dict(snap['config'], level = 3))
    finally:
        s.close()
    assert "level expected 3, clock has 0" in str(e.value)
    assert str(backups) in str(e.value)


def test_backup_names_are_unique(sim, backups):
    h = sim()
    s = session(h)
    try:
        config = s.snapshot()['config']
        paths = { gui.write_backup(s.device, config) for _ in range(3) }
    finally:
        s.close()
    assert len(paths) == 3


def test_restore_file_and_preset(sim, backups, tmp_path):
    h = sim()
    s = session(h)
    try:
        snap = s.snapshot()
        saved = s.save_backup(str(tmp_path / "saved.json"))
    finally:
        s.close()
    data, meta = gui.load_settings_file(saved)
    assert meta['serial'] == "SIM00001"
    new, changes, _ = gui.plan_config(snap['config'], gui.config_with(snap['config'], data))
    assert changes == []

    preset = tmp_path / "preset.json"
    preset.write_text(json.dumps({ 'f1': 27000000, 'description': "27 MHz" }))
    data, meta = gui.load_settings_file(str(preset))
    new, changes, freq = gui.plan_config(snap['config'], gui.config_with(snap['config'], data))
    assert freq['fout1'] == 27000000 and freq['fout2'] == 27000000


@pytest.mark.parametrize("content", [ "not json", "[1, 2]", "{\"meta\": {}}", "{\"level\": true}" ])
def test_bad_settings_files_are_refused(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content)
    with pytest.raises(GPSDOConfigurationException):
        gui.load_settings_file(str(path))


#
# Simulated clock
#

def test_simulated_clock_relocks_after_a_pll_change(sim, monkeypatch):
    h = sim()
    clock = h.clocks[0]
    assert clock._status() & 0x02 == 0
    d = lbgpsdo.GPSDODevice(clock.dinfo())
    try:
        d.read_config()
        d.compute(10000000, 27000000)
        d.write()
    finally:
        d.close()
    assert clock._status() & 0x02
    monkeypatch.setattr(lbgpsdo_sim, "time", type("T", (), { 'monotonic': staticmethod(lambda: clock.pll_locked_at + 1), 'sleep': staticmethod(lambda s: None) }))
    assert clock._status() & 0x02 == 0


def test_simulate_environment_variable(monkeypatch):
    monkeypatch.setattr(lbgpsdo, "hid", None)
    monkeypatch.setenv("LBGPSDO_SIMULATE", "ublox7,mini")
    devices = list(lbgpsdo.GPSDODevice.enumerate())
    assert [ ( d['serial_number'], d['product_id'] ) for d in devices ] == [ ( "SIM00001", 0x2210 ), ( "SIM00002", 0x2211 ) ]
    assert lbgpsdo.doctor()[1]['detail'].startswith("simulated clocks")


def test_unknown_simulation_is_refused():
    with pytest.raises(ValueError):
        lbgpsdo_sim.SimulatedHid.from_spec("rubidium")


def test_cli_against_simulated_clock(monkeypatch, capsys, backups, tmp_path):
    monkeypatch.setattr(lbgpsdo, "hid", None)
    monkeypatch.setenv("LBGPSDO_SIMULATE", "1")
    assert lbgpsdo.main([ "compute", "-I", "-O", "--f1", "10e6", "--f2", "27e6", "--level", "16", "--json" ]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out['written'] and out['verified'] and out['config']['level_ma'] == 16


#
# Window
#

def _have_display():
    if gui.tk is None:
        return False
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False
    return True


@pytest.mark.skipif(not _have_display(), reason = "needs tkinter and a display")
def test_window_smoke_test():
    result = subprocess.run([ sys.executable, os.path.join(ROOT, "lbgpsdo_gui.py"), "--smoke-test" ],
                            capture_output = True, text = True, timeout = 120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "smoke test passed" in result.stdout


def test_gui_help_without_display():
    result = subprocess.run([ sys.executable, os.path.join(ROOT, "lbgpsdo_gui.py"), "--help" ],
                            capture_output = True, text = True, timeout = 60)
    assert result.returncode == 0 and "--simulate" in result.stdout


@pytest.mark.skipif(shutil.which("xvfb-run") is None or gui.tk is None, reason = "needs xvfb-run and tkinter")
def test_window_smoke_test_under_xvfb():
    if os.environ.get("DISPLAY"):
        pytest.skip("covered by test_window_smoke_test")
    result = subprocess.run([ "xvfb-run", "-a", sys.executable, os.path.join(ROOT, "lbgpsdo_gui.py"), "--smoke-test" ],
                            capture_output = True, text = True, timeout = 120)
    assert result.returncode == 0, result.stdout + result.stderr


def test_session_refuses_changed_identity_before_backup(sim, backups):
    h = sim()
    s = session(h)
    try:
        snap = s.snapshot()
        h.clocks[0].serial = "0000000000"
        with pytest.raises(lbgpsdo.GPSDOIdentityError):
            s.write(snap['config'], dict(snap['config'], level = 3))
        assert s.snapshot()['config'] == snap['config']
        assert not h.clocks[0].commands and not backups.exists()
    finally:
        s.close()


def test_foreign_restore_never_reaches_desktop_review(sim, tmp_path):
    h = sim()
    app = object.__new__(gui.App)
    app.session = session(h)
    errors = []
    app.show_error = lambda title, msg: errors.append(msg)
    try:
        file = tmp_path / "foreign.json"
        file.write_text(json.dumps(dict(level = 2, meta = dict(serial = "OTHER"))))
        app.restore_file(str(file))
        assert len(errors) == 1 and "another clock" in errors[0]
        assert not h.clocks[0].commands
    finally:
        app.session.close()


def test_review_cannot_cross_a_session_switch(sim):
    from types import SimpleNamespace
    h = sim("normal", "normal")
    old, new = session(h), session(h, 1)
    try:
        app = object.__new__(gui.App)
        app._plan_source = None
        app._plan_session = app.session = old
        app.snapshot = old.snapshot()
        app._plan_base = config = app.snapshot['config']
        app.write_button = SimpleNamespace(configure = lambda **kw: None)
        app.log = lambda text: None
        calls = []
        app.submit = lambda *args: calls.append(args)
        def swap(*args):
            app.session = new
            return True
        app.confirm = swap
        app._on_plan(True, gui.plan_config(config, dict(config, level = 3)))
        assert app.session is new and not calls
    finally:
        old.close()
        new.close()


def test_backup_dialog_cannot_cross_a_session_switch(sim, monkeypatch, tmp_path):
    h = sim("normal", "mini")
    old, new = session(h), session(h, 1)
    try:
        app = object.__new__(gui.App)
        app.root = None
        app.busy = lambda: False
        calls = []
        app.submit = lambda *args: calls.append(args)
        from types import SimpleNamespace
        def select(**kwargs):
            app.session = replacement
            return str(tmp_path / "settings.json")
        dialog = SimpleNamespace(asksaveasfilename = select)
        monkeypatch.setattr(gui, 'filedialog', dialog, raising = False)
        for replacement in (None, new, old):
            app.session = old
            app.backup_to_file()
        assert calls == [ ( 'backup', old.save_backup, str(tmp_path / "settings.json"), True ) ]
        h.clocks[0].serial = "OTHER"
        with pytest.raises(lbgpsdo.GPSDOIdentityError):
            old.save_backup(str(tmp_path / "settings.json"))
        assert not (tmp_path / "settings.json").exists()
    finally:
        old.close()
        new.close()


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_desktop_backup_survives_cli_roundtrip(sim, backups, tmp_path, monkeypatch, capsys, platform):
    """Exercise both driver report layouts, using the same simulated clock throughout."""
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("LBGPSDO_PRESETS", str(tmp_path / "presets"))
    h = sim()
    clock = h.clocks[0]
    initial = bytes(clock.state)
    s = session(h)
    try:
        snap = s.snapshot()
        backup = s.write(snap['config'], dict(snap['config'], level = 1))
        assert [c[1] for c in clock.commands] == [3]  # drive only
        assert s.snapshot()['config']['level'] == 1
    finally:
        s.close()

    def checked(*args):
        rc = lbgpsdo.main([*args, "--serial", clock.serial, "--json"])
        captured = capsys.readouterr()
        assert rc == 0, captured.err or captured.out
        return json.loads(captured.out)

    assert checked("preset", "save", "enabled")['ok']
    assert checked("modify", "--disable-out2")['verified']
    assert clock.state[0] == 1
    assert checked("preset", "apply", "enabled", "-I", "-O")['verified']
    assert clock.state[0] == 3
    assert [c[1] for c in clock.commands] == [3, 1, 1]
    before = bytes(clock.state)
    assert not checked("restore", "-i", backup, "--pretend")['written']
    assert bytes(clock.state) == before
    assert checked("restore", "-i", backup)['verified']
    assert bytes(clock.state) == initial
    assert [c[1] for c in clock.commands] == [3, 1, 1, 3]
