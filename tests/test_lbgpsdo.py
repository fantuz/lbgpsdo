"""
Offline tests for lbgpsdo. A fake `hid` module stands in for the device, so
no hardware or hidapi installation is needed.
"""

import json
import os
import struct
import sys
from fractions import Fraction

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lbgpsdo                                         # noqa: E402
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

    def __init__(self, config = README_CONFIG, status = 0x00, loss = 1, frames = None):
        self.state = bytearray(60)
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
        return bytes(self.state[:size])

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
        return bytes([ self.loss, self.status ])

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
                'release_number': 0x0112,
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
    assert m['satellites'][0] == { 'gnss': "GPS", 'svid': 12, 'cno': 40, 'elev': 55, 'azim': 180, 'used': True }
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
    assert info['usb_id'] == "1dd2:2210" and info['firmware'] == "1.18"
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
