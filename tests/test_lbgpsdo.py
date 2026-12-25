"""
Offline tests for lbgpsdo. A fake `hid` module stands in for the device, so
no hardware or hidapi installation is needed.
"""

import json
import os
import struct
import sys
import types
from fractions import Fraction

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lbgpsdo                                         # noqa: E402
import lbgpsdo_sim                                     # noqa: E402
from lbgpsdo import GPSDO, GPSDOConfigurationException, UBXParser   # noqa: E402


# Factory-like configuration from the README: 25 MHz / 10 MHz from 6 MHz.
README_CONFIG = dict(out1 = True, out2 = True, level = 0, fin = 6000000, n3 = 3,
                     n2_hs = 10, n2_ls = 270, n1_hs = 9, nc1_ls = 24, nc2_ls = 60,
                     skew = 0, bw = 15)


class FakeHidDevice(object):
    """
    Emulates the feature report protocol of the GPS Reference Clock.

    The configuration report (read) uses the same byte positions as the
    PLL command (write) after the report ID and command byte.
    """

    def __init__(self, config = README_CONFIG, status = 0x00, loss = 1, frames = None, report_length = 64):
        self.serial = "G00000"
        self.state = bytearray(60)
        self.report_length = report_length
        self.sent = []
        self.status = status
        self.loss = loss
        self.frames = list(frames or [])
        self.closed = False
        dev = GPSDO()
        dev.update(**config)
        self._load(dev)

    def _load(self, dev):
        self.state[0] = (1 if dev.out1 else 0) | (2 if dev.out2 else 0)
        self.state[1] = dev.level
        self.state[2:5]   = struct.pack("<I", dev.fin)[0:3]
        self.state[5:8]   = struct.pack("<I", dev.n3 - 1)[0:3]
        self.state[8]     = dev.n2_hs - 4
        self.state[9:12]  = struct.pack("<I", dev.n2_ls - 1)[0:3]
        self.state[12]    = dev.n1_hs - 4
        self.state[13:16] = struct.pack("<I", dev.nc1_ls - 1)[0:3]
        self.state[16:19] = struct.pack("<I", dev.nc2_ls - 1)[0:3]
        self.state[19]    = dev.skew
        self.state[20]    = dev.bw

    def get_feature_report(self, report_id, size):
        return lbgpsdo_sim.feature_report(self.state, report_id, size)

    def send_feature_report(self, data):
        data = bytes(data)
        assert data[0] == 0, "report ID must be zero"
        self.sent.append(data)
        cmd = data[1]
        if cmd == 1:
            self.state[0] = data[2]
        elif cmd == 3:
            self.state[1] = data[2]
        elif cmd == 4:
            self.state[2:21] = data[2:21]
        return len(data)

    def read(self, size, timeout = None):
        if self.frames:
            return self.frames.pop(0)[:size]
        if self.status is None:
            return b""
        # 64 bytes as firmware 1.17 sends them, 2 for firmware 1.05.
        return bytes([ self.loss, self.status ]).ljust(self.report_length, b"\0")[:size]

    def close(self):
        self.closed = True


class FakeHid(object):
    def __init__(self, devices):
        self.devices = devices

    def enumerate(self):
        for i, ( pid, dev ) in enumerate(self.devices):
            yield {
                'path': ("/dev/hidraw%d" % i).encode(),
                'vendor_id': 0x1dd2,
                'product_id': pid,
                'manufacturer_string': "Leo Bodnar",
                'product_string': "GPS Reference Clock",
                'serial_number': "G%05d" % i,
                'release_number': 0x0117,
            }
        # Unrelated device must be ignored.
        yield dict(path = b"/dev/hidraw9", vendor_id = 0x046d, product_id = 0xc52b,
                   manufacturer_string = "x", product_string = "mouse",
                   serial_number = "", release_number = 0)

    def Device(self, path):
        return self.devices[int(path.decode()[-1])][1]


@pytest.fixture
def fake(monkeypatch):
    def install(*devices):
        fh = FakeHid(list(devices))
        monkeypatch.setattr(lbgpsdo, "hid", fh)
        return fh
    return install


#
# Configuration checks
#

def test_divider_one_is_allowed():
    g = GPSDO()
    g.update(nc1_ls = 1, nc2_ls = 1)
    assert g.nc1_ls == 1 and g.nc2_ls == 1


@pytest.mark.parametrize("value", [ 3, 13, 0 ])
def test_odd_or_zero_output_divider_rejected(value):
    with pytest.raises(GPSDOConfigurationException) as e:
        GPSDO().update(nc1_ls = value)
    assert 'nc1_ls' in e.value.args[0]


def test_feedback_divider_must_be_even():
    with pytest.raises(GPSDOConfigurationException) as e:
        GPSDO().update(n2_ls = 271)
    assert "even" in e.value.args[0]['n2_ls']


def test_readme_plan():
    g = GPSDO()
    g.update(**README_CONFIG)
    freq, err, flag = g.freqplan()
    assert not flag
    assert freq['fout1'] == 25000000 and freq['fout2'] == 10000000
    plan = g.plan()
    assert plan['valid'] and plan['config']['level_ma'] == 8
    assert plan['freq']['fosc'] == { 'value': 5.4e9, 'exact': "5400000000/1" }
    json.dumps(plan)


#
# compute / solve
#

@pytest.mark.parametrize("f1,f2", [
    ( 10000000, None ), ( 25000000, 10000000 ), ( "10e6", "27e6" ), ( 800000000, None ),
    ( 450, None ), ( "1000000/3", None ), ( 144300000, None ), ( 1234567, None ),
    ( 10000000, 10000000 ), ( 100000000, 25000000 ),
])
def test_solve_is_exact_and_valid(f1, f2):
    r = GPSDO.solve(f1, f2)
    g = GPSDO()
    g.update(out1 = True, out2 = True, **r)
    freq, err, flag = g.freqplan()
    assert not flag, err
    assert freq['fout1'] == Fraction(f1)
    assert freq['fout2'] == Fraction(f2 if f2 is not None else f1)


def test_solve_fixed_fin():
    r = GPSDO.solve(10000000, fin = 6000000)
    assert r['fin'] == 6000000


def test_solve_prefers_high_phase_detector_frequency():
    r = GPSDO.solve(10000000, 25000000)
    assert Fraction(r['fin'], r['n3']) == 2000000


def test_solve_impossible():
    with pytest.raises(GPSDOConfigurationException):
        GPSDO.solve(1234567, 7654321)
    with pytest.raises(GPSDOConfigurationException):
        GPSDO.solve(900000000)
    with pytest.raises(GPSDOConfigurationException):
        GPSDO.solve("abc")


#
# UBX parser
#

def nav_pvt(lat = 47.3769, lon = 8.5417, fix = 3, numsv = 9):
    p = bytearray(92)
    struct.pack_into("<IHBBBBBBIiBBBBiiiiII", p, 0, 1000, 2026, 12, 20, 1, 2, 3, 0x07, 25, 0,
                     fix, 0x01, 0, numsv, int(lon * 1e7), int(lat * 1e7), 500000, 450000, 2000, 3000)
    return UBXParser.frame(0x01, 0x07, bytes(p))


def test_ubx_pvt_split_and_padding():
    msg = b"\xff\x00" + nav_pvt() + b"\xff" * 5 + UBXParser.frame(0x01, 0x22, struct.pack("<IiiII", 1, -12, 3, 20, 400))
    parser = UBXParser()
    out = []
    for i in range(0, len(msg), 7):
        out += parser.feed(msg[i:i + 7])
    assert [ m['type'] for m in out ] == [ "NAV-PVT", "NAV-CLOCK" ]
    pvt = out[0]
    assert pvt['utc'] == "2026-12-20T01:02:03Z" and pvt['utc_valid']
    assert pvt['fix'] == "3D" and pvt['num_sv'] == 9
    assert abs(pvt['lat'] - 47.3769) < 1e-6 and pvt['alt_msl_m'] == 450.0
    assert out[1]['clock_bias_ns'] == -12


def test_ubx_bad_checksum_skipped():
    good = nav_pvt()
    bad = bytearray(good)
    bad[10] ^= 0xff
    parser = UBXParser()
    out = parser.feed(bytes(bad) + good)
    assert len(out) == 1 and parser.stats['checksum_errors'] == 1


def test_ubx_nav_sat_and_mon_ver():
    sat = bytearray(8 + 24)
    sat[5] = 2
    struct.pack_into("<BBBbhhI", sat, 8,  0, 12, 40, 55, 180, 0, 0x08)
    struct.pack_into("<BBBbhhI", sat, 20, 6, 3, 22, 10, 90, 0, 0)
    m = UBXParser.decode(0x01, 0x35, bytes(sat))
    assert m['satellites'][0] == { 'gnss': "GPS", 'svid': 12, 'cno': 40, 'elev': 55, 'azim': 180, 'used': True, 'quality': 0, 'healthy': False }
    assert m['satellites'][1]['gnss'] == "GLONASS" and not m['satellites'][1]['used']

    ver = b"ROM CORE 3.01 (107888)".ljust(30, b"\0") + b"00080000".ljust(10, b"\0") + b"PROTVER=18.00".ljust(30, b"\0")
    m = UBXParser.decode(0x0a, 0x04, ver)
    assert m == { 'type': "MON-VER", 'sw_version': "ROM CORE 3.01 (107888)", 'hw_version': "00080000", 'extensions': [ "PROTVER=18.00" ] }


#
# Device access through the fake HID module
#

def test_read_config_and_status(fake):
    dev = FakeHidDevice(status = 0x01)
    fake(( 0x2210, dev ))
    with lbgpsdo.GPSDODevice.open() as d:
        info = d.info()
    assert dev.closed
    assert info['usb_id'] == "1dd2:2210" and info['firmware'] == "1.17"
    assert info['status'] == { 'loss_count': 1, 'sat_lock': False, 'pll_lock': True, 'locked': False }
    assert info['config']['nc1_ls'] == 24 and info['valid']
    assert "LBE-1418" in info['model']
    json.dumps(info)


def test_status_timeout(fake):
    fake(( 0x2210, FakeHidDevice(status = None) ))
    with lbgpsdo.GPSDODevice.open() as d:
        with pytest.raises(lbgpsdo.GPSDOTimeout):
            d.read_status(timeout_ms = 10)


def test_filter_accepts_str_path(fake):
    fake(( 0x2210, FakeHidDevice() ), ( 0x2211, FakeHidDevice() ))
    assert len(list(lbgpsdo.GPSDODevice.filter(device = "/dev/hidraw1"))) == 1
    assert len(list(lbgpsdo.GPSDODevice.filter(device = b"/dev/hidraw0"))) == 1
    with pytest.raises(lbgpsdo.GPSDONotFound):
        lbgpsdo.GPSDODevice.open()
    with pytest.raises(ValueError):          # backwards compatible
        lbgpsdo.GPSDODevice.open(serial = "nope")


def test_write_only_changed_and_verify(fake, monkeypatch):
    monkeypatch.setattr(lbgpsdo.time, "sleep", lambda s: None)
    dev = FakeHidDevice()
    fake(( 0x2210, dev ))
    with lbgpsdo.GPSDODevice.open() as d:
        d.read()
        d.compute(10000000, 25000000)
        d.write()
        assert [ s[1] for s in dev.sent ] == [ 4 ]
        assert d.verify() == {}
        d.update(level = 3)
        d.write()
        assert [ s[1] for s in dev.sent ] == [ 4, 3 ]
        d.read_config()
        freq = d.freqplan()[0]
        assert freq['fout1'] == 10000000 and freq['fout2'] == 25000000 and d.level == 3


def test_read_gps(fake):
    pvt = nav_pvt()
    frames = [ bytes([ 2, 0x80 ]) + pvt[0:62], bytes([ 2, 0x00 ]) + b"\xff" * 62,
               bytes([ 2, 0x80 ]) + pvt[62:].ljust(62, b"\xff") ]
    fake(( 0x2211, FakeHidDevice(frames = frames, status = 0x00, loss = 2) ))
    with lbgpsdo.GPSDODevice.open() as d:
        result = d.read_gps(duration = 0.05)
    assert result['messages']['NAV-PVT']['num_sv'] == 9
    assert result['stats']['ubx_reports'] == 2
    assert result['status'] == { 'loss_count': 2, 'sat_lock': True, 'pll_lock': True }


def test_enable_stream_commands(fake, monkeypatch):
    monkeypatch.setattr(lbgpsdo.time, "sleep", lambda s: None)
    dev = FakeHidDevice()
    fake(( 0x2211, dev ))
    with lbgpsdo.GPSDODevice.open() as d:
        d.enable_gps_stream()
    assert dev.sent[0][1:3] == bytes([ 0x0a, 0x04 ])
    assert [ s[1] for s in dev.sent[1:] ] == [ 0x08, 0x08, 0x08 ]
    assert dev.sent[-1][2:9] == bytes([ 0x06, 0x01, 0x08, 0x00, 0x01, 0x07, 0x0a ])


#
# Command line
#

def run(capsys, *argv):
    rc = lbgpsdo.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_cli_compute_json(capsys):
    rc, out, _ = run(capsys, "compute", "--f1", "10e6", "--f2", "25e6", "--json")
    data = json.loads(out)
    assert rc == 0 and data['valid'] and not data['written']
    assert data['freq']['fout2']['value'] == 25e6
    assert data['config']['out1'] and data['config']['out2']


def test_cli_parameter_error_exit_code(capsys):
    rc, out, _ = run(capsys, "analyze", "--nc1-ls", "13")
    assert rc == 2 and "1 or even" in out
    rc, out, _ = run(capsys, "compute", "--f1", "1e9", "--json")
    assert rc == 2 and json.loads(out)['ok'] is False


def test_cli_compute_to_file(capsys, tmp_path):
    path = tmp_path / "cfg.json"
    rc, out, _ = run(capsys, "compute", "--f1", "10000000", "--level", "16", "-o", str(path))
    assert rc == 0
    cfg = json.loads(path.read_text())
    assert cfg['level'] == 1 and cfg['out1'] is True


def test_cli_status_and_check(fake, capsys):
    fake(( 0x2210, FakeHidDevice(status = 0x00) ))
    rc, out, _ = run(capsys, "status", "--check")
    assert rc == 0 and "SAT locked" in out
    fake(( 0x2210, FakeHidDevice(status = 0x02) ))
    rc, out, _ = run(capsys, "status", "--check", "--json")
    assert rc == 3 and json.loads(out)[0]['status']['pll_lock'] is False


def test_cli_list_and_detail_json(fake, capsys):
    fake(( 0x2210, FakeHidDevice() ))
    rc, out, _ = run(capsys, "list", "--json")
    assert json.loads(out) == [ { 'usb_id': "1dd2:2210", 'path': "/dev/hidraw0", 'serial': "G00000",
                                  'product': "GPS Reference Clock", 'model': lbgpsdo.MODELS[0x2210] } ]
    rc, out, _ = run(capsys, "detail", "--json")
    assert json.loads(out)[0]['freq']['fout1']['value'] == 25e6
    rc, out, _ = run(capsys, "detail")
    assert "Output 1:     25.000 MHz" in out and "Model:" in out


def test_cli_gps_refuses_untested_stream(fake, capsys):
    fake(( 0x2210, FakeHidDevice() ))
    rc, _, err = run(capsys, "gps", "--enable-stream", "-t", "0")
    assert rc == 1 and "--force" in err


def test_cli_no_hid(monkeypatch, capsys):
    monkeypatch.setattr(lbgpsdo, "hid", None)
    monkeypatch.setitem(sys.modules, "hid", None)
    rc, _, err = run(capsys, "list")
    assert rc == 1 and "hid" in err


#
# Second round: stability, presets, backups, monitor, doctor, GPS summary
#

class FlakyHidDevice(FakeHidDevice):
    """ Fails the first `failures` transfers, like a busy firmware. """

    def __init__(self, failures = 2, **kw):
        super().__init__(**kw)
        self.failures = failures

    def _maybe_fail(self):
        if self.failures:
            self.failures -= 1
            raise OSError("protocol error")

    def get_feature_report(self, report_id, size):
        self._maybe_fail()
        return super().get_feature_report(report_id, size)

    def send_feature_report(self, data):
        self._maybe_fail()
        return super().send_feature_report(data)


@pytest.fixture
def nosleep(monkeypatch):
    monkeypatch.setattr(lbgpsdo.time, "sleep", lambda s: None)


def test_transfer_retries(fake, nosleep):
    fake(( 0x2210, FlakyHidDevice(failures = 2) ))
    with lbgpsdo.GPSDODevice.open() as d:
        assert d.read_config()['nc1_ls'] == 24


def test_transfer_gives_up(fake, nosleep):
    fake(( 0x2210, FlakyHidDevice(failures = 10) ))
    with lbgpsdo.GPSDODevice.open() as d:
        with pytest.raises(lbgpsdo.GPSDODeviceError) as e:
            d.read_config()
    assert "3 attempts" in str(e.value)


@pytest.mark.parametrize("f1,f2", [ ( 800000000, None ), ( 808000000, None ), ( 710000000, 355000000 ) ])
def test_top_of_range_needs_divider_one(f1, f2):
    # Above fosc_max / (4 * 2) = 708.75 MHz only NC1_LS = 1 works.
    r = GPSDO.solve(f1, f2)
    assert r['nc1_ls'] == 1


def test_builtin_presets_solve():
    for name, p in lbgpsdo.PRESETS.items():
        g = GPSDO()
        lbgpsdo.apply_preset(g, p)
        freq, err, flag = g.freqplan()
        assert not flag, name
        assert freq['fout1'] == p['f1']
        assert freq['fout2'] == p.get('f2', p['f1'])


def test_config_from_json_type_checks():
    with pytest.raises(GPSDOConfigurationException) as e:
        lbgpsdo.config_from_json({ 'n3': True, 'out1': 1, 'fin': "6000000" })
    assert set(e.value.args[0]) == { 'n3', 'out1', 'fin' }
    assert lbgpsdo.config_from_json({ 'n3': 3, 'meta': {}, 'junk': 1 }) == { 'n3': 3 }
    with pytest.raises(GPSDOConfigurationException):
        lbgpsdo.config_from_json([ 1, 2 ])


def test_backup_restore_roundtrip(fake, nosleep, tmp_path, capsys):
    dev = FakeHidDevice()
    fake(( 0x2210, dev ))
    path = tmp_path / "b.json"
    rc, out, _ = run(capsys, "backup", "-o", str(path))
    assert rc == 0
    data = json.loads(path.read_text())
    assert data['meta']['serial'] == "G00000" and data['meta']['fout1']['exact'] == "25000000/1"
    assert data['nc1_ls'] == 24

    # Change the device, restore the backup, read back is checked by default.
    dev.state[13:16] = bytes([ 45, 0, 0 ])
    rc, out, err = run(capsys, "restore", "-i", str(path), "--json")
    res = json.loads(out)
    assert rc == 0 and res['written'] and res['verified']
    assert dev.state[13] == 23


@pytest.mark.parametrize("pair", [
    ("--disable-out1", "--enable-out1"), ("--enable-out2", "--disable-out2"),
    ("--verify", "--no-verify"), ("--no-verify", "--verify"),
])
def test_conflicting_modify_arguments_stop_before_hid(pair, monkeypatch, capsys):
    monkeypatch.setattr(lbgpsdo, "_hid", lambda: pytest.fail("unexpected HID access"))
    rc, out, err = run(capsys, "modify", *pair, "--json")
    result = json.loads(out)
    assert rc == 2 and not err and not result['ok']
    assert all(flag in result['error'] for flag in pair)


def test_backup_outside_limits_preserves_json_and_warns(fake, nosleep, capsys):
    dev = FakeHidDevice(dict(README_CONFIG, fin=99200, n3=1, n2_ls=6250, n1_hs=5,
                             nc1_ls=124, nc2_ls=124))
    fake((0x2210, dev))
    rc, out, err = run(capsys, "backup", "-o", "-", "--ignore-freq-limits")
    assert rc == 0 and not dev.sent
    warning = json.loads(out)['meta']['restore_warning']
    assert "6.200 GHz" in warning and warning in err


def test_backup_failure_keeps_old_file(fake, tmp_path, capsys):
    path = tmp_path / "b.json"
    path.write_text("old")
    fake()
    rc, _, _ = run(capsys, "backup", "-o", str(path))
    assert rc == 1 and path.read_text() == "old"


def test_restore_verify_mismatch(fake, nosleep, tmp_path, capsys):
    class Stubborn(FakeHidDevice):
        def send_feature_report(self, data):
            self.sent.append(bytes(data))     # accepts but ignores commands
            return len(data)
    dev = Stubborn()
    fake(( 0x2210, dev ))
    rc, out, err = run(capsys, "compute", "-I", "-O", "--f1", "10e6")
    assert rc == 1 and "Read back differs" in err
    rc, out, err = run(capsys, "compute", "-I", "-O", "--f1", "10e6", "--no-verify")
    assert rc == 0


def test_user_presets(fake, nosleep, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LBGPSDO_PRESETS", str(tmp_path))
    fake(( 0x2210, FakeHidDevice() ))
    rc, out, _ = run(capsys, "preset", "save", "mine", "--description", "factory")
    assert rc == 0 and (tmp_path / "mine.json").exists()
    rc, out, _ = run(capsys, "preset", "list", "--json")
    presets = json.loads(out)
    assert presets['mine']['description'] == "factory" and presets['10m']['source'] == "builtin"
    rc, out, _ = run(capsys, "preset", "show", "mine", "--json")
    assert json.loads(out)['freq']['fout1']['value'] == 25e6
    rc, out, _ = run(capsys, "preset", "apply", "10m-25m", "-I", "-O", "--json")
    res = json.loads(out)
    assert rc == 0 and res['verified'] and res['freq']['fout2']['value'] == 25e6
    rc, out, _ = run(capsys, "preset", "save", "../evil")
    assert rc == 2


def test_monitor_events_and_metrics(fake, nosleep):
    dev = FakeHidDevice(status = 0x00, loss = 1)
    fh = fake(( 0x2210, dev ))
    m = lbgpsdo.Monitor()
    samples, events = m.sample()
    assert samples[0]['locked'] and [ e['event'] for e in events ] == [ "device_up" ]

    dev.status, dev.loss = 0x01, 2
    samples, events = m.sample()
    assert { e['event'] for e in events } == { "sat_lock_lost", "loss_count_changed" }

    fh.devices = []                                   # unplugged
    samples, events = m.sample()
    assert [ e['event'] for e in events ] == [ "device_down" ]
    text = m.prometheus()
    assert 'lbgpsdo_up{serial="G00000"} 0' in text
    assert 'lbgpsdo_lock_lost_total{serial="G00000"} 1' in text

    dev.status = 0x00
    fh.devices = [ ( 0x2210, dev ) ]                  # plugged in again
    samples, events = m.sample()
    assert [ e['event'] for e in events ] == [ "device_up" ]
    text = m.prometheus()
    assert 'lbgpsdo_locked{serial="G00000"} 1' in text
    assert 'lbgpsdo_output_frequency_hz{serial="G00000",output="1"} 25000000.0' in text
    m.close()


def test_monitor_cli(fake, nosleep, tmp_path, capsys):
    fake(( 0x2210, FakeHidDevice(status = 0x00) ))
    prom = tmp_path / "gpsdo.prom"
    rc, out, _ = run(capsys, "monitor", "-n", "2", "-i", "0", "--json", "--prometheus-file", str(prom))
    lines = [ json.loads(l) for l in out.splitlines() ]
    assert rc == 0 and lines[0]['event'] == "device_up" and len(lines) == 3
    assert "lbgpsdo_sat_locked" in prom.read_text()
    fake(( 0x2210, FakeHidDevice(status = 0x02) ))
    rc, out, _ = run(capsys, "monitor", "-n", "1", "-i", "0")
    assert rc == 3 and "PLL UNLOCKED" in out


def test_metrics_http(fake, nosleep):
    import urllib.request
    fake(( 0x2210, FakeHidDevice() ))
    m = lbgpsdo.Monitor()
    m.sample()
    server = lbgpsdo._start_metrics_server("127.0.0.1:0", m)
    try:
        port = server.server_address[1]
        body = urllib.request.urlopen("http://127.0.0.1:%d/metrics" % port, timeout = 5).read().decode()
        assert "lbgpsdo_up" in body
    finally:
        server.shutdown()
        m.close()


def test_doctor(fake, capsys, monkeypatch):
    fake(( 0x2210, FakeHidDevice(status = 0x00) ))
    monkeypatch.setattr(os, "access", lambda p, m: True)
    rc, out, _ = run(capsys, "doctor", "--json")
    checks = { c['check']: c for c in json.loads(out) }
    assert checks['hidapi']['status'] == "ok"
    dev = [ c for k, c in checks.items() if k.startswith("device") ][0]
    assert dev['status'] == "ok" and "25000000 Hz" in dev['detail']
    fake()
    rc, out, _ = run(capsys, "doctor")
    assert "no Leo Bodnar" in out


def test_gps_summary():
    sat = bytearray(8 + 24)
    sat[5] = 2
    struct.pack_into("<BBBbhhI", sat, 8,  0, 12, 40, 55, 180, 0, 0x08 | 0x10 | 7)
    struct.pack_into("<BBBbhhI", sat, 20, 6, 3, 22, 10, 90, 0, 0)
    msgs = UBXParser().feed(nav_pvt() + UBXParser.frame(0x01, 0x35, bytes(sat)))
    summary = UBXParser.summary({ m['type']: m for m in msgs })
    assert summary['fix'] == "3D" and summary['satellites']['used'] == 1
    assert summary['satellites']['per_system'] == { 'GPS': { 'tracked': 1, 'used': 1 }, 'GLONASS': { 'tracked': 1, 'used': 0 } }
    assert summary['satellites']['cno_used_mean'] == 40.0


def test_ubx_timeutc_status_dop():
    t = UBXParser.decode(0x01, 0x21, struct.pack("<IIiHBBBBBB", 5, 30, 123, 2026, 12, 20, 1, 2, 3, 0x07))
    assert t['utc'] == "2026-12-20T01:02:03.000000123Z" and t['utc_valid'] and t['time_acc_ns'] == 30
    s = UBXParser.decode(0x01, 0x03, struct.pack("<IBBBBII", 5, 3, 1, 0, 0, 31000, 99))
    assert s['fix'] == "3D" and s['ttff_ms'] == 31000
    d = UBXParser.decode(0x01, 0x04, struct.pack("<IHHHHHHH", 5, 250, 180, 120, 150, 90, 60, 70))
    assert d['pdop'] == 1.8 and d['type'] == "NAV-DOP"


#
# cython-hidapi (Debian: python3-hid) instead of pyhidapi
#

class FakeCythonDevice(object):
    """Same device behind the calling convention of cython-hidapi."""

    def __init__(self, dev):
        self.dev = dev
        self.timeouts = []

    def open_path(self, path):
        assert path == b"/dev/hidraw0"

    def get_serial_number_string(self):
        return self.dev.serial

    def send_feature_report(self, data):
        return self.dev.send_feature_report(data)

    def get_feature_report(self, report_id, size):
        return list(self.dev.get_feature_report(report_id, size))

    def read(self, size, timeout_ms = 0):
        self.timeouts.append(timeout_ms)
        return list(self.dev.read(size, timeout_ms))

    def error(self):
        return "it broke"

    def close(self):
        self.dev.close()


def cython_module(name, dev):
    m = types.ModuleType(name)
    m.device = lambda: dev
    m.enumerate = lambda vid = 0, pid = 0: list(FakeHid([ ( 0x2210, None ) ]).enumerate())
    return m


@pytest.fixture
def cython(monkeypatch):
    def install(dev, hidraw = True):
        monkeypatch.setattr(lbgpsdo, "hid", None)
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setitem(sys.modules, "hid", cython_module("hid", None if hidraw else dev))
        monkeypatch.setitem(sys.modules, "hidraw", cython_module("hidraw", dev) if hidraw else None)
    return install


@pytest.mark.parametrize("hidraw", [ True, False ])
def test_cython_hidapi_reads_status_and_config(cython, capsys, hidraw):
    dev = FakeCythonDevice(FakeHidDevice(status = 0x01))
    cython(dev, hidraw)
    rc, out, _ = run(capsys, "status", "--json")
    assert json.loads(out)[0]['status']['sat_lock'] is False
    rc, out, _ = run(capsys, "detail", "--json")
    assert rc == 0 and "25000000" in out
    # 0 would block forever there.
    assert dev.timeouts and all(t > 0 for t in dev.timeouts)


def test_cython_hidapi_negative_result_is_an_error(cython):
    dev = FakeCythonDevice(FakeHidDevice())
    dev.send_feature_report = lambda data: -1
    cython(dev)
    with lbgpsdo.GPSDODevice.open() as d:
        d.RETRY_DELAY = 0
        with pytest.raises(lbgpsdo.GPSDODeviceError) as e:
            d._send([ 0, 1, 1 ])
    assert "it broke" in str(e.value)


def test_doctor_names_cython_hidapi(cython, capsys, monkeypatch):
    cython(FakeCythonDevice(FakeHidDevice()))
    monkeypatch.setattr(os, "access", lambda p, m: True)
    rc, out, _ = run(capsys, "doctor", "--json")
    checks = { c['check']: c for c in json.loads(out) }
    assert "hidraw module" in checks['hidapi']['detail']


def test_doctor_udev_rule_matches_vendor_attribute_only(fake, capsys, monkeypatch, tmp_path):
    real = tmp_path / "usr"
    real.mkdir()
    link = tmp_path / "lib"
    link.symlink_to(real)
    ( real / "60-clock.rules" ).write_text('SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1dd2", MODE="0660"\n')
    ( real / "80-disks.rules" ).write_text('ENV{ID_PART_ENTRY_TYPE}=="6a898cc3-1dd2-11b2-99a6-080020736631"\n')
    monkeypatch.setattr(lbgpsdo, "UDEV_RULE_DIRS", [ str(real), str(link) ])
    fake()
    rc, out, _ = run(capsys, "doctor", "--json")
    rule = [ c for c in json.loads(out) if c['check'] == "udev rule" ][0]
    assert rule['detail'] == "found %s" % ( real / "60-clock.rules" )


def test_companion_udev_policy(fake, capsys, monkeypatch, tmp_path):
    from pathlib import Path
    raw = (Path(__file__).resolve().parents[1] / "99-lbgpsdo.rules").read_text()
    rules = [line for line in raw.splitlines() if line and not line.startswith("#")]
    assert rules[0] == 'ENV{.SDR_BOX_CLOCK}=="1", GOTO="lbgpsdo_end"'
    assert rules[-1] == 'LABEL="lbgpsdo_end"'
    assert [line.split(', GROUP')[0] for line in rules if 'SUBSYSTEM=="tty"' in line] == [
        'SUBSYSTEM=="tty", ATTRS{idVendor}=="1dd2", ATTRS{idProduct}=="2444|226f"']
    (tmp_path / "99-lbgpsdo.rules").write_text(raw)
    (tmp_path / "60-sdr-box.rules").write_text('ATTRS{idVendor}=="1dd2", GROUP:="plugdev"')
    monkeypatch.setattr(lbgpsdo, "UDEV_RULE_DIRS", [str(tmp_path)])
    fake()
    _, out, _ = run(capsys, "doctor", "--json")
    rule = next(c for c in json.loads(out) if c['check'] == "udev rule")
    assert "plugdev" in rule["detail"] and "99-lbgpsdo.rules" in rule["detail"]


def test_doctor_marks_disabled_output(fake, capsys, monkeypatch):
    dev = FakeHidDevice()
    dev.state[0] = 0x01
    fake(( 0x2210, dev ))
    monkeypatch.setattr(os, "access", lambda p, m: True)
    rc, out, _ = run(capsys, "doctor", "--json")
    detail = json.loads(out)[-1]['detail']
    assert "output 1 25000000 Hz," in detail and "output 2 10000000 Hz (off)" in detail


#
# Windows
#

class FakeWindowsDevice(FakeHidDevice):
    """
    The same clock behind the Windows HID driver, as measured on an LBE-1418:
    a buffer shorter than the 61 byte report (ID byte and 60 data bytes) is
    refused, and the answer starts with the ID byte.
    """

    def get_feature_report(self, report_id, size):
        if size < 61:
            raise OSError("read error")
        return bytes([ report_id ]) + bytes(self.state)


@pytest.fixture
def windows(fake, monkeypatch):
    def install(dev):
        monkeypatch.setattr(sys, "platform", "win32")
        # os.access() cannot judge a Windows HID path and says no.
        monkeypatch.setattr(os.path, "exists", lambda p: True)
        monkeypatch.setattr(os, "access", lambda p, m: False)
        fake(( 0x2210, dev ))
        return dev
    return install


def test_windows_reads_the_settings(windows):
    windows(FakeWindowsDevice())
    with lbgpsdo.GPSDODevice.open() as d:
        assert d.read_config() == README_CONFIG


def test_windows_doctor_opens_the_clock(windows):
    windows(FakeWindowsDevice(status = 0x00))
    dev = [ c for c in lbgpsdo.doctor() if c['check'].startswith("device") ][0]
    assert dev['status'] == "ok" and "25000000 Hz" in dev['detail']


def test_windows_open_error_gives_no_udev_advice(windows, monkeypatch):
    windows(FakeWindowsDevice())

    def refuse(path):
        raise OSError("open failed")
    monkeypatch.setattr(lbgpsdo.hid, "Device", refuse)
    with pytest.raises(lbgpsdo.GPSDODeviceError) as e:
        lbgpsdo.GPSDODevice.open()
    assert "open failed" in str(e.value) and "udev" not in str(e.value)


@pytest.mark.parametrize("platform", [ "linux", "win32" ])
def test_simulated_clock_answers_like_the_platform(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    sim = lbgpsdo_sim.SimulatedHid()
    monkeypatch.setattr(lbgpsdo, "hid", sim)
    raw = sim.Device(b"sim:0")
    if platform == "win32":
        with pytest.raises(OSError):
            raw.get_feature_report(0, 60)
        assert len(raw.get_feature_report(0, 61)) == 61
    else:
        assert len(raw.get_feature_report(9, 60)) == 60
    with lbgpsdo.GPSDODevice.open() as d:
        assert d.read_config()['fin'] == lbgpsdo_sim._default_config()['fin']


#
# Antenna supervisor (UBX MON-HW)
#

def mon_hw(antenna = 2, power = 1, flags = 0x05):
    p = bytearray(60)
    struct.pack_into("<HHBBB", p, 16, 95, 4100, antenna, power, flags)
    p[45] = 12
    return bytes(p)


def test_ubx_mon_hw():
    m = UBXParser.decode(0x0a, 0x09, mon_hw())
    assert m == { 'type': "MON-HW", 'noise': 95, 'agc': 4100, 'agc_percent': 50.1, 'antenna': "OK", 'antenna_power': "on",
                  'rtc_calibrated': True, 'safe_boot': False, 'jamming': "ok", 'crystal_absent': False, 'cw_jamming': 12 }
    assert UBXParser.decode(0x0a, 0x09, mon_hw(antenna = 4))['antenna'] == "open"
    assert UBXParser.decode(0x0a, 0x09, mon_hw(antenna = 9))['antenna'] == "9"


def in_frames(msg):
    return [ bytes([ 1, 0x81 ]) + msg[i:i + 62].ljust(62, b"\xff") for i in range(0, len(msg), 62) ]


def svinfo(*sats):
    p = struct.pack("<IBBH", 1000, len(sats), 3, 0)
    for svid, flags, cno in sats:
        p += struct.pack("<BBBBBbhi", 1, svid, flags, 4, cno, 45, 120, 0)
    return UBXParser.frame(0x01, 0x30, p)


def test_ubx_7_messages():
    # NAV-PVT has 84 bytes on a u-blox 7 (protocol version 14).
    pvt = UBXParser.decode(0x01, 0x07, nav_pvt()[6:6 + 84])
    assert pvt['fix'] == "3D" and pvt['num_sv'] == 9 and pvt['pdop'] == 0
    sat = UBXParser().feed(svinfo(( 28, 0x0d, 41 ), ( 120, 0x10, 0 ), ( 196, 0x00, 0 ), ( 255, 0x00, 7 )))[0]
    assert [ x['gnss'] for x in sat['satellites'] ] == [ "GPS", "SBAS", "QZSS", "GLONASS" ]
    assert [ x['used'] for x in sat['satellites'] ] == [ True, False, False, False ]
    assert [ x['healthy'] for x in sat['satellites'] ] == [ True, False, True, True ]
    summary = UBXParser.summary({ 'NAV-SVINFO': sat })
    assert summary['satellites']['used'] == 1 and summary['satellites']['cno_max'] == 41
    # SBAS 120 and QZSS 196 have no signal: the receiver is still searching.
    assert summary['satellites']['tracked'] == 2
    assert summary['satellites']['per_system'] == { 'GPS': { 'tracked': 1, 'used': 1 }, 'GLONASS': { 'tracked': 1, 'used': 0 } }


def test_cli_gps_poll(fake, capsys, monkeypatch):
    monkeypatch.setattr(lbgpsdo.GPSDODevice, "POLL_MIN_WAIT_S", 0)
    frames = in_frames(UBXParser.frame(0x0a, 0x09, mon_hw(antenna = 3))) + in_frames(nav_pvt()) + in_frames(svinfo(( 28, 0x0d, 41 )))
    # The status report read first shows room for receiver data (64 bytes).
    status = bytes([ 1, 0x01 ]).ljust(64, b"\0")
    dev = FakeHidDevice(status = 0x01, frames = [ status ] + frames)
    fake(( 0x2210, dev ))
    rc, out, _ = run(capsys, "gps", "--poll", "-t", "0.5")
    assert rc == 0 and "antenna: short, power on" in out and "sats  9" in out and "1 used" in out
    assert "messages: 3," in out
    # NAV-SVINFO was answered, so NAV-SAT is not asked for.
    assert dev.sent == [ bytes([ 0, 8, c, i, 0, 0 ]) + bytes(54)
                         for c, i in (( 0x0a, 4 ), ( 0x0a, 9 ), ( 1, 7 ), ( 1, 0x30 ), ( 1, 0x22 )) ]


#
# Firmware 1.05: status reports without room for receiver data (issue 16)
#

@pytest.mark.parametrize("length, expected", [ ( 64, True ), ( 2, False ) ])
def test_receiver_data_judged_by_report_length(fake, length, expected):
    fake(( 0x2210, FakeHidDevice(report_length = length) ))
    with lbgpsdo.GPSDODevice.open() as d:
        assert d.receiver_data() is expected
        assert d.report_length == length


def test_no_receiver_query_without_room_for_the_answer(fake, monkeypatch):
    monkeypatch.setattr(lbgpsdo.time, "sleep", lambda s: None)
    dev = FakeHidDevice(report_length = 2, status = 0x0c)
    fake(( 0x2210, dev ))
    with lbgpsdo.GPSDODevice.open() as d:
        result = d.poll_gps_state(duration = 0.1)
        assert result['receiver_data'] is False and result['messages'] == {}
        assert result['status'] == { 'loss_count': 1, 'sat_lock': True, 'pll_lock': True }
        rec = d.read_receiver()
        assert rec['receiver_data'] is False and rec['fix_ok'] is None
        assert lbgpsdo.receiver_text(rec).startswith("not asked: this clock cannot pass receiver data on")
        assert lbgpsdo.lock_state(result['status'], rec) == \
            { 'locked': True, 'gps_from': "clock flag", 'flag_disagrees': False }
        for call in ( d.poll_gps_version, d.enable_gps_stream ):
            with pytest.raises(lbgpsdo.GPSDONoReceiverData):
                call()
    assert dev.sent == []


@pytest.mark.parametrize("argv", [ ( "gps", "--poll" ), ( "gps", "--version" ),
                                   ( "gps", "--enable-stream", "--force" ), ( "gps", "--survey", "10" ) ])
def test_cli_receiver_commands_refuse_short_reports(fake, capsys, argv):
    dev = FakeHidDevice(report_length = 2)
    fake(( 0x2210, dev ))
    rc, out, err = run(capsys, *argv)
    assert rc == 1 and "cannot be asked" in err and "status reports have 2 bytes" in err
    assert dev.sent == []


@pytest.mark.parametrize("serial", [ None, "", "0000000000", "   ", " 000", "G\n123", "bad/path", "A B", "A" * 41 ])
def test_unknown_serial_keeps_reads_but_blocks_commands(fake, monkeypatch, serial):
    dev = FakeHidDevice()
    backend = fake(( 0x2210, dev ))
    desc = next(backend.enumerate())
    if serial is None:
        desc.pop('serial_number')
    else:
        desc['serial_number'] = serial
    dev.serial = serial
    monkeypatch.setattr(backend, "enumerate", lambda: [ desc ])
    with lbgpsdo.GPSDODevice.open() as d:
        assert d.read_config() == README_CONFIG
        assert d.read_status()['sat_lock']
        d.update(level = 3)
        for change in ( d.write, lambda: d.identify(1), d.enable_gps_stream ):
            with pytest.raises(lbgpsdo.GPSDOIdentityError, match="serial"):
                change()
        d.poll_gps_version()
        assert [ c[1] for c in dev.sent ] == [ 8 ]   # read-only UBX version poll


def test_factory_oscillator_is_accepted_and_explained(fake, nosleep, capsys):
    factory = dict(README_CONFIG, fin = 97600, n3 = 1, n2_hs = 10, n2_ls = 6250, n1_hs = 5, nc1_ls = 122, nc2_ls = 122)
    dev = FakeHidDevice(factory)
    fake(( 0x2210, dev ))
    rc, out, _ = run(capsys, "detail")
    assert rc == 0 and "Errors" not in out and "!!" not in out
    assert "Leo Bodnar's factory setting" in out and "4.85 to 5.67 GHz" in out
    rc, out, _ = run(capsys, "detail", "--json")
    data = json.loads(out)[0]
    assert data['valid'] and not data['errors'] and "factory setting" in data['notes']['fosc']
    # One step away from it is an error again.
    g = lbgpsdo.GPSDO()
    g.update(**dict(factory, n2_ls = 6252))
    assert g.freqplan()[1]['fosc'] and not g.plan()['notes']
    # Never chosen by the solver, whose plans stay inside the chip's range.
    g.compute(10000000, fin = 97600)
    assert g.freqplan()[0]['fosc'] == 4880000000


@pytest.mark.parametrize("serial", [ None, "", "0000000000" ])
def test_only_clock_option_allows_changes_without_serial(fake, nosleep, monkeypatch, capsys, tmp_path, serial):
    dev = FakeHidDevice()
    dev.serial = serial
    backend = fake(( 0x2210, dev ))
    desc = dict(next(backend.enumerate()), serial_number = serial)
    devices = [ desc ]
    monkeypatch.setattr(backend, "enumerate", lambda: devices)
    rc, _, err = run(capsys, "modify", "--level", "32")
    assert rc == 1 and "--only-clock" in err and not dev.sent
    # Reading a backup needs no option. It names the model, not a serial.
    path = tmp_path / "b.json"
    assert run(capsys, "backup", "-o", str(path))[0] == 0
    meta = json.loads(path.read_text())['meta']
    assert 'serial' not in meta and meta['usb_id'] == "1dd2:2210"
    assert run(capsys, "modify", "--level", "32", "--only-clock")[0] == 0
    assert run(capsys, "restore", "-i", str(path), "--only-clock")[0] == 0
    assert run(capsys, "identify", "--out1", "--only-clock")[0] == 0
    assert [ c[1] for c in dev.sent ] == [ 3, 3, 2 ]
    # A backup with a serial needs the migration option, as for any clock.
    data = dict(json.loads(path.read_text()), meta = dict(meta, serial = "G00049"))
    path.write_text(json.dumps(data))
    argv = [ "restore", "-i", str(path), "--only-clock" ]
    assert run(capsys, *argv)[0] == 2
    assert run(capsys, *argv, "--allow-different-clock")[0] == 0
    # Another clock of the model, with or without a serial, ends it.
    for other in ( "G00001", serial ):
        devices[1:] = [ dict(desc, path = b"/dev/hidraw1", serial_number = other) ]
        rc, _, err = run(capsys, "modify", "--level", "16", "--only-clock", "-d", desc['path'].decode())
        assert rc == 1 and "only clock" in err
    assert len(dev.sent) == 3
    # A clock of another model does not matter.
    devices[1:] = [ dict(desc, path = b"/dev/hidraw1", product_id = 0x2211) ]
    assert run(capsys, "modify", "--level", "16", "--only-clock", "-d", desc['path'].decode())[0] == 0


def test_only_clock_option_does_not_weaken_the_serial_check(fake, capsys, monkeypatch):
    dev = FakeHidDevice()
    backend = fake(( 0x2210, dev ))
    desc = next(backend.enumerate())
    twin = dict(desc, path = b"/dev/hidraw1")
    monkeypatch.setattr(backend, "enumerate", lambda: [ desc, twin ])
    rc, _, err = run(capsys, "modify", "--level", "32", "--only-clock", "-d", desc['path'].decode())
    assert rc == 1 and "Duplicate" in err and not dev.sent


@pytest.mark.parametrize("fault", [ "duplicate", "case-collision", "path", "serial", "model", "handle", "scan" ])
def test_recheck_identity_even_with_explicit_path(fake, monkeypatch, fault):
    dev = FakeHidDevice()
    backend = fake(( 0x2210, dev ))
    desc = next(backend.enumerate())
    with lbgpsdo.GPSDODevice.open(device = "/dev/hidraw0") as d:
        new = [ desc ]
        if fault == "duplicate":
            new.append(dict(desc, path = b"/dev/hidraw1"))
        elif fault == "case-collision":
            new.append(dict(desc, path = b"/dev/hidraw1", serial_number = desc['serial_number'].lower()))
        elif fault == "path":
            desc['path'] = b"/dev/hidraw1"
        elif fault == "serial":
            desc['serial_number'] = "OTHER"
        elif fault == "model":
            desc['product_id'] = 0x2211
        elif fault == "handle":
            dev.serial = "OTHER"
        def scan():
            if fault == "scan":
                raise OSError("device unavailable")
            return new
        monkeypatch.setattr(backend, "enumerate", scan)
        with pytest.raises(lbgpsdo.GPSDOIdentityError):
            d.identify(1)
    assert dev.sent == []


@pytest.mark.parametrize("result", [ "short", "lost", "unknown" ])
def test_uncertain_write_not_replayed(fake, monkeypatch, result):
    dev = FakeHidDevice()
    fake(( 0x2210, dev ))
    def uncertain(data):
        dev.sent.append(data)
        if result == "lost":
            raise OSError("unplugged")
        return None if result == "unknown" else 17
    monkeypatch.setattr(dev, "send_feature_report", uncertain)
    with lbgpsdo.GPSDODevice.open() as d:
        d.update(**README_CONFIG)
        with pytest.raises(lbgpsdo.GPSDODeviceError, match="Read back"):
            d.write(overwrite = True)
    assert len(dev.sent) == 1


def test_foreign_backup_requires_explicit_same_model_target(fake, capsys, tmp_path, monkeypatch):
    dev = FakeHidDevice()
    fake(( 0x2210, dev ))
    path = tmp_path / "other.json"
    data = dict(README_CONFIG, level = 3, meta = dict(serial = "OTHER", usb_id = "1dd2:2210"))
    path.write_text(json.dumps(data))
    argv = [ "restore", "-i", str(path), "--json" ]
    assert run(capsys, *argv, "--pretend")[0] == 0
    assert run(capsys, *argv, "--no-verify")[0] == 2
    assert run(capsys, *argv, "--allow-different-clock")[0] == 2
    assert run(capsys, "analyze", "-i", str(path), "-O")[0] == 2
    monkeypatch.setenv("LBGPSDO_PRESETS", str(tmp_path))
    assert run(capsys, "preset", "apply", "other", "-I", "-O")[0] == 2
    assert dev.sent == []
    target = [ "--allow-different-clock", "--serial", "G00000" ]
    data['meta']['usb_id'] = "1dd2:2211"
    path.write_text(json.dumps(data))
    assert run(capsys, *argv, *target)[0] == 2 and dev.sent == []
    data['meta']['usb_id'] = "1dd2:2210"
    path.write_text(json.dumps(data))
    rc, out, _ = run(capsys, *argv, *target)
    assert rc == 0 and json.loads(out)['verified']
    assert [ c[1] for c in dev.sent ] == [ 3 ]


def test_windows_classic_modify_readback(windows, capsys):
    dev = windows(FakeWindowsDevice())
    rc, out, _ = run(capsys, "modify", "--disable-out2", "--json")
    assert rc == 0 and json.loads(out)['verified']
    assert len(dev.sent) == 1 and len(dev.sent[0]) == 60 and dev.sent[0][:2] == b"\x00\x01"


@pytest.mark.parametrize("report", [ b"", bytes(19), b"\x4b" + bytes(60) ])
def test_windows_bad_settings_fail_closed(windows, monkeypatch, report):
    dev = windows(FakeWindowsDevice())
    monkeypatch.setattr(dev, "get_feature_report", lambda *args: report)
    with lbgpsdo.GPSDODevice.open() as d:
        d.update(**README_CONFIG)
        with pytest.raises(lbgpsdo.GPSDODeviceError, match="report"):
            d.write()
    assert not dev.sent


def test_foreign_preset_cannot_be_relabelled(fake, monkeypatch, capsys, tmp_path):
    dev = FakeHidDevice()
    fake(( 0x2210, dev ))
    monkeypatch.setenv("LBGPSDO_PRESETS", str(tmp_path))
    meta = dict(serial = "OTHER", usb_id = "1dd2:2211")
    preset = dict(README_CONFIG, meta = dict(meta, fout1 = 1))
    (tmp_path / "other.json").write_text(json.dumps(preset))
    target = tmp_path / "planned.json"
    with lbgpsdo.GPSDODevice.open() as d:
        with pytest.raises(lbgpsdo.GPSDOConfigurationException):
            lbgpsdo.apply_preset(d, preset)
    cmd = [ "preset", "apply", "other", "-o", str(target) ]
    assert run(capsys, *cmd, "-I")[0] == 2
    assert not target.exists()
    assert run(capsys, *cmd)[0] == 0
    assert json.loads(target.read_text())['meta'] == meta
    copy = tmp_path / "copy.json"
    assert run(capsys, "analyze", "-i", str(target), "-o", str(copy))[0] == 0
    assert json.loads(copy.read_text())['meta'] == meta
    assert run(capsys, "restore", "-i", str(copy))[0] == 2
    assert not dev.sent


def test_changed_handle_cannot_label_backup(fake, tmp_path, capsys, monkeypatch):
    dev = FakeHidDevice()
    fake(( 0x2210, dev ))
    dev.serial = "OTHER"
    path = tmp_path / "saved.json"
    monkeypatch.setenv("LBGPSDO_PRESETS", str(tmp_path))
    assert run(capsys, "backup", "-o", str(path))[0] == 1
    assert run(capsys, "preset", "save", "saved")[0] == 1
    assert not dev.sent and not path.exists()


def test_metrics_with_missing_and_valid_serials(fake, monkeypatch):
    backend = fake(( 0x2210, FakeHidDevice() ), ( 0x2210, FakeHidDevice() ))
    devices = list(backend.enumerate())
    del devices[0]['serial_number']
    monkeypatch.setattr(backend, 'enumerate', lambda: devices)
    monitor = lbgpsdo.Monitor()
    try:
        samples, _ = monitor.sample()
        assert len(samples) == 2
        text = monitor.prometheus()
        assert 'lbgpsdo_up{serial="G00001"} 1' in text
        assert text.count('lbgpsdo_up{') == 2
    finally:
        monitor.close()
