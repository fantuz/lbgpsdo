"""
Offline tests for lbe142x.py against an emulated LBE-1420/1421/1423.
"""

import json
import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lbe142x                                      # noqa: E402


class Fake142x(object):
    """
    Emulates the feature report protocol: commands change a model of the
    device state, the status report 0x4b reflects it.
    """

    def __init__(self, pid):
        self.pid = pid
        self.serial = "SN0"
        self.spec = lbe142x.MODELS[pid]
        self.sent = []
        self.sat = self.pll = self.ant = True
        self.out1 = self.out2 = True
        self.pps = False
        self.f1, self.f2 = 10000000, 25000000
        self.fll = False
        self.low1 = self.low2 = False
        self.ignore = False

    def get_feature_report(self, report_id, size):
        assert report_id == 0x4b
        b = bytearray(60)
        b[0] = 0x4b
        st = (1 if self.sat else 0) | (2 if self.pll else 0) | (4 if self.ant else 0)
        if self.spec['outputs'] == 2:
            st |= (0x20 if self.out1 else 0) | (0x40 if self.out2 else 0) | (0x80 if self.pps else 0)
            b[14:18] = struct.pack("<I", self.f2)
            b[19], b[20] = int(self.low1), int(self.low2)
        else:
            b[10] = int(self.low1)
        b[1] = st
        b[6:10] = struct.pack("<I", self.f1)
        b[18] = int(self.fll)
        return bytes(b[:size])

    def send_feature_report(self, data):
        data = bytes(data)
        assert len(data) == 60
        self.sent.append(data)
        if self.ignore:
            return 60
        op = data[0]
        off = self.spec['freq_offset']
        f = struct.unpack("<I", data[off:off + 4])[0]
        if op == 0x01:
            if self.spec['outputs'] == 2:
                self.out1, self.out2 = bool(data[1] & 2), bool(data[1] & 1)
        elif op in ( self.spec['set_f'][1], self.spec['set_f_temp'][1] ):
            self.f1 = f
        elif op in ( self.spec['set_f'].get(2), self.spec['set_f_temp'].get(2) ):
            self.f2 = f
        elif op == 0x0b:
            self.fll = bool(data[1])
        elif op == 0x0c:
            self.pps = bool(data[1])
        elif op == self.spec['set_level'][1]:
            self.low1 = bool(data[1])
        elif op == self.spec['set_level'].get(2):
            self.low2 = bool(data[1])
        return 60

    def close(self):
        pass


class FakeHid(object):
    def __init__(self, *devs):
        self.devs = list(devs)

    def enumerate(self):
        for i, d in enumerate(self.devs):
            yield { 'path': ("/dev/hidraw%d" % i).encode(), 'vendor_id': 0x1dd2, 'product_id': d.pid,
                    'manufacturer_string': "Leo Bodnar Electronics", 'product_string': "LBE",
                    'serial_number': "SN%d" % i, 'release_number': 0x0109 }

    def Device(self, path):
        return self.devs[int(path.decode()[-1])]


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(lbe142x.time, "sleep", lambda s: None)
    def install(*devs):
        monkeypatch.setattr(lbe142x, "hid", FakeHid(*devs))
    return install


def run(capsys, *argv):
    rc = lbe142x.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


@pytest.mark.parametrize("pid", [ 0x2444, 0x226f ])
def test_1421_family_modify_and_verify(fake, capsys, pid):
    dev = Fake142x(pid)
    fake(dev)
    rc, out, err = run(capsys, "modify", "--f1", "10e6", "--f2", "27000000", "--save", "--level2-low", "--pps-enable", "--json")
    res = json.loads(out)
    assert rc == 0 and res['verified'], err
    assert dev.f2 == 27000000 and dev.low2 and dev.pps
    ops = [ s[0] for s in dev.sent ]
    assert 0x06 in ops and 0x0a in ops and 0x05 not in ops       # saved, not temporary
    f2cmd = [ s for s in dev.sent if s[0] == 0x0a ][0]
    assert struct.unpack("<I", f2cmd[5:9])[0] == 27000000          # u32 at offset 5


def test_temporary_is_default(fake, capsys):
    dev = Fake142x(0x2444)
    fake(dev)
    rc, _, _ = run(capsys, "modify", "--f1", "12000000")
    assert rc == 0 and [ s[0] for s in dev.sent ] == [ 0x05 ]


def test_1420(fake, capsys):
    dev = Fake142x(0x2443)
    fake(dev)
    rc, out, _ = run(capsys, "modify", "--f1", "1500000000", "--save", "--level1-low", "--fll")
    assert rc == 0
    cmd = [ s for s in dev.sent if s[0] == 0x04 ][0]
    assert struct.unpack("<I", cmd[1:5])[0] == 1500000000           # u32 at offset 1
    assert dev.low1 and dev.fll
    rc, out, _ = run(capsys, "detail", "--json")
    info = json.loads(out)[0]
    assert info['model'] == "LBE-1420" and len(info['outputs']) == 1 and info['status']['mode'] == "FLL"
    rc, out, _ = run(capsys, "modify", "--f2", "10e6")
    assert rc == 2 and "only one output" in out
    rc, out, _ = run(capsys, "modify", "--pps-enable")
    assert rc == 2


def test_range_and_fraction_checks(fake, capsys):
    fake(Fake142x(0x2444))
    rc, out, _ = run(capsys, "modify", "--f1", "1500000000")
    assert rc == 2 and "1400000000" in out
    rc, out, _ = run(capsys, "modify", "--f1", "1000000/3")
    assert rc == 2 and "whole number" in out
    rc, out, _ = run(capsys, "modify", "--f1", "0")
    assert rc == 2


def test_enable_flags_swapped(fake, capsys):
    dev = Fake142x(0x2444)
    fake(dev)
    rc, _, _ = run(capsys, "modify", "--disable2")
    assert rc == 0 and dev.sent[0][1] == 0x02 and dev.out1 and not dev.out2


@pytest.mark.parametrize("output", [1, 2])
@pytest.mark.parametrize("action", ["enable", "disable"])
def test_upstream_output_aliases_send_the_same_command(fake, capsys, output, action):
    reports = []
    for option in ["--%s%d" % (action, output), "--out%d-%s" % (output, action)]:
        dev = Fake142x(0x2444)
        dev.out1 = dev.out2 = action == "disable"
        fake(dev)
        rc, _, err = run(capsys, "modify", option)
        assert rc == 0, err
        assert len(dev.sent) == 1 and dev.sent[0][0] == 0x01
        reports.append(dev.sent[0])
    assert reports[0] == reports[1]


def test_output_alias_respects_1420_preflight(fake, capsys):
    dev = Fake142x(0x2443)
    fake(dev)
    rc, out, _ = run(capsys, "modify", "--f1", "12000000", "--out2-enable")
    assert rc == 2 and "only one output" in out
    assert not dev.sent


def test_1421_receiver_status_is_passive(fake, monkeypatch, capsys):
    dev = Fake142x(0x2444)
    fake(dev)
    report = bytearray(dev.get_feature_report(0x4b, 60))
    report[21:23] = bytes([0x4f, 0x02])
    monkeypatch.setattr(dev, "get_feature_report", lambda *_: bytes(report))
    rc, text, _ = run(capsys, "detail")
    assert rc == 0 and "GPS, SBAS, Galileo, BeiDou, GLONASS (0x4f)" in text
    assert "stationary (0x02)" in text
    rc, out, _ = run(capsys, "status", "--json", "--check")
    assert rc == 0
    assert json.loads(out)[0]['receiver'] == {
        'gnss_mask': 0x4f, 'systems': ["GPS", "SBAS", "Galileo", "BeiDou", "GLONASS"],
        'dynamic_code': 2, 'dynamic_model': "stationary",
    }
    report[21:23] = bytes([0x88, 0x04])
    rc, out, _ = run(capsys, "detail", "--json")
    assert rc == 0
    assert json.loads(out)[0]['receiver'] == {
        'gnss_mask': 0x88, 'systems': ["BeiDou"], 'dynamic_code': 4, 'dynamic_model': None,
    }
    assert not dev.sent


@pytest.mark.parametrize("pid", [0x2443, 0x2444, 0x226f])
def test_receiver_extension_is_model_and_length_specific(fake, monkeypatch, pid):
    dev = Fake142x(pid)
    fake(dev)
    report = dev.get_feature_report(0x4b, 60)
    data = report[:21] + bytes([0x01, 0x00])
    monkeypatch.setattr(dev, "get_feature_report", lambda *_: data)
    with lbe142x.GPSDODevice.open() as clock:
        if pid == 0x2444:
            assert clock.asdict()['receiver']['dynamic_model'] == "portable"
        else:
            assert 'receiver' not in clock.asdict()
        for data in (data[:22], data[:21], report):
            assert 'receiver' not in clock.read()
            assert "GNSS systems" not in clock.infotext()
    assert not dev.sent


@pytest.mark.parametrize("flags", [
    ("--disable1", "--out1-enable"),
    ("--out1-enable", "--disable1"),
    ("--enable2", "--out2-disable"),
    ("--out2-disable", "--out2-enable"),
    ("--enable1", "--disable1"),
    ("--pll", "--fll"),
    ("--pps-enable", "--pps-disable"),
    ("--level1-low", "--level1-normal"),
    ("--level2-normal", "--level2-low"),
])
def test_opposing_flags_rejected_before_hid_access(monkeypatch, capsys, flags):
    monkeypatch.setattr(lbe142x, "_hid", lambda: pytest.fail("unexpected HID access"))
    rc, out, err = run(capsys, "modify", "--f1", "12000000", *flags, "--json")
    result = json.loads(out)
    assert rc == 2 and not err and not result["ok"]
    assert all(flag in result["error"] for flag in flags)
    rc, out, err = run(capsys, "m", *flags)
    assert rc == 2 and not out and all(flag in err for flag in flags)


def test_repeated_alias_and_independent_switches(fake, capsys):
    dev = Fake142x(0x2444)
    fake(dev)
    rc, out, err = run(capsys, "modify", "--disable1", "--out1-disable", "--enable2", "-j")
    result = json.loads(out)
    assert rc == 0 and not err and result["ok"]
    assert result["verified"] and result["verification"] == "verified"
    assert result["unverifiable"] == [] and result["mismatch"] == {}
    assert len(dev.sent) == 1 and not dev.out1 and dev.out2


@pytest.mark.parametrize("flags, state, unknown", [
    (["--disable1"], "unavailable", ["out1"]),
    (["--out1-enable", "--level1-normal"], "partial", ["out1"]),
    (["--out1-disable", "--f1", "12000000"], "partial", ["out1"]),
    (["--disable1", "--no-verify"], "skipped", ["out1"]),
    (["--f1", "12000000", "--no-verify"], "skipped", []),
    (["--f1", "12000000"], "verified", []),
    ([], "skipped", []),
])
def test_1420_verification_scope(fake, capsys, flags, state, unknown):
    dev = Fake142x(0x2443)
    fake(dev)
    rc, out, err = run(capsys, "modify", "--json", *flags)
    result = json.loads(out)
    assert rc == 0 and not err and result["ok"]
    assert result["outputs"][0]["enabled"] is None
    assert result["verified"] is (state == "verified")
    assert result["verification"] == state
    assert result["unverifiable"] == unknown and result["mismatch"] == {}


def test_1420_output_change_warns_in_text_mode(fake, capsys):
    dev = Fake142x(0x2443)
    fake(dev)
    rc, out, err = run(capsys, "modify", "--out1-disable")
    assert rc == 0 and not out and "LBE-1420" in err and "cannot report" in err
    assert len(dev.sent) == 1
    rc, out, err = run(capsys, "modify", "--f1", "12000000")
    assert rc == 0 and not out and not err


@pytest.mark.parametrize("pid", [0x2443, 0x2444, 0x226f])
def test_json_mismatch_is_one_result_with_readback(fake, capsys, pid):
    dev = Fake142x(pid)
    dev.ignore = True
    fake(dev)
    rc, out, err = run(capsys, "modify", "--out1-disable", "--f1", "12000000", "--json")
    result = json.loads(out)
    assert rc == 1 and not err and not result["ok"] and not result["verified"]
    assert result["verification"] == "mismatch" and "Read back differs" in result["error"]
    assert result["outputs"][0]["frequency"] == dev.f1
    assert result["mismatch"]["f1"] == {"expected": 12000000, "device": 10000000}
    if pid == 0x2443:
        assert result["unverifiable"] == ["out1"] and "out1" not in result["mismatch"]
    else:
        assert result["unverifiable"] == []
        assert result["mismatch"]["out1"] == {"expected": False, "device": True}
    assert len(dev.sent) == 2


def test_verify_mismatch(fake, capsys):
    dev = Fake142x(0x2444)
    dev.ignore = True
    fake(dev)
    rc, _, err = run(capsys, "modify", "--f1", "12000000")
    assert rc == 1 and "Read back differs" in err
    rc, _, _ = run(capsys, "modify", "--f1", "12000000", "--no-verify")
    assert rc == 0


def test_status_check_and_text(fake, capsys):
    dev = Fake142x(0x2444)
    dev.pll = False
    fake(dev)
    rc, out, _ = run(capsys, "status", "--check")
    assert rc == 3 and "PLL unlocked" in out
    rc, out, _ = run(capsys, "detail")
    assert "Output 2:      25000000 Hz  level: NORMAL" in out
    dev.low2 = True
    rc, out, _ = run(capsys, "detail")
    assert "Output 2:      25000000 Hz  level: LOW" in out           # was showing output 1's level


def test_nmea_parser():
    def s(body):
        x = 0
        for c in body:
            x ^= ord(c)
        return "$%s*%02X" % ( body, x )
    p = lbe142x.NMEAParser()
    p.feed(s("GPRMC,123519.00,A,4722.6140,N,00832.5020,E,0.0,0.0,201226,,,A"))
    p.feed(s("GPGGA,123519.00,4722.6140,N,00832.5020,E,1,08,0.9,450.2,M,48.0,M,,"))
    p.feed(s("GPGSA,A,3,04,05,09,12,,,,,,,,,1.8,0.9,1.5"))
    p.feed(s("GPGSV,2,1,05,04,40,083,46,05,20,150,40,09,70,300,44,12,10,010,30"))
    st = p.feed(s("GPGSV,2,2,05,25,05,200,"))
    assert st['date'] == "2026-12-20" and st['utc'] == "12:35:19.00" and st['valid']
    assert abs(st['lat'] - 47.3769) < 1e-4 and abs(st['lon'] - 8.54170) < 1e-4
    assert st['sats_used'] == 8 and st['alt_msl_m'] == 450.2 and st['fix_type'] == "3D"
    assert st['used_prns'] == [ 4, 5, 9, 12 ] and st['pdop'] == 1.8
    assert len(st['satellites']['GPS']) == 5 and st['satellites']['GPS'][0]['cno'] == 46
    assert p.feed("$GPGGA,bad*00") is None and p.stats['checksum_errors'] == 1


def test_pps_tracker():
    t = lbe142x.PPSTracker(history = 3)
    for x in ( 0.0, 1.0, 2.002, 2.999, 4.0 ):
        t.edge(x)
    st = t.stats()
    assert st['edges'] == 5 and st['samples'] == 3
    assert st['min_ms'] == 997.0 and st['max_ms'] == 1002.0 and st['jitter_ms'] == 5.0


def test_list_json(fake, capsys):
    fake(Fake142x(0x2444), Fake142x(0x2443))
    rc, out, _ = run(capsys, "list", "--json")
    assert [ d['model'] for d in json.loads(out) ] == [ "LBE-1421", "LBE-1420" ]


@pytest.mark.parametrize("platform, udev", [ ( "linux", True ), ( "win32", False ) ])
def test_open_error_gives_udev_advice_only_with_device_nodes(fake, monkeypatch, platform, udev):
    # os.access() says no for every HID path of Windows, also for a clock
    # that opens fine (lbgpsdo issue 15).
    fake(Fake142x(0x2444))

    def refuse(path):
        raise OSError("open failed")
    monkeypatch.setattr(lbe142x.hid, "Device", refuse)
    monkeypatch.setattr(lbe142x.sys, "platform", platform)
    monkeypatch.setattr(lbe142x.os.path, "exists", lambda p: True)
    monkeypatch.setattr(lbe142x.os, "access", lambda p, m: False)
    with pytest.raises(lbe142x.GPSDODeviceError) as e:
        lbe142x.GPSDODevice.open()
    assert "open failed" in str(e.value) and ( "udev" in str(e.value) ) == udev


@pytest.mark.parametrize("pid", [ 0x2443, 0x2444, 0x226f ])
def test_windows_numbered_report_and_readback(fake, monkeypatch, pid):
    dev = Fake142x(pid)
    fake(dev)
    monkeypatch.setattr(lbe142x.sys, "platform", "win32")
    get = dev.get_feature_report
    requests = []
    def numbered(report, size):
        requests.append(( report, size ))
        return get(report, size)
    monkeypatch.setattr(dev, "get_feature_report", numbered)
    with lbe142x.GPSDODevice.open() as d:
        assert d.f1 == 10000000 and d.pll_lock
        assert d.modify(f1 = 12000000) == {}
    assert requests == [ ( 0x4b, 60 ), ( 0x4b, 60 ) ]
    assert len(dev.sent) == 1 and dev.sent[0][0] == dev.spec['set_f_temp'][1]


@pytest.mark.parametrize("bad", [ b"", b"\x4b" + bytes(19), b"\x00\x4b" + bytes(58) ])
def test_malformed_numbered_report_closes_handle(fake, monkeypatch, bad):
    dev = Fake142x(0x2444)
    fake(dev)
    monkeypatch.setattr(lbe142x.sys, "platform", "win32")
    monkeypatch.setattr(dev, "get_feature_report", lambda *args: bad)
    closed = []
    monkeypatch.setattr(dev, "close", lambda: closed.append(True))
    with pytest.raises(lbe142x.GPSDODeviceError, match="report"):
        lbe142x.GPSDODevice.open()
    assert closed == [ True ] and not dev.sent


@pytest.mark.parametrize("serial", [ "", "0000000000", "WRONG" ])
def test_142x_identity_failure_keeps_status_available(fake, serial):
    dev = Fake142x(0x2444)
    dev.serial = serial
    fake(dev)
    with lbe142x.GPSDODevice.open() as d:
        assert d.read()['status']['locked']
        with pytest.raises(lbe142x.GPSDODeviceError):
            d.modify(f1 = 12000000, verify = False)
        with pytest.raises(lbe142x.GPSDODeviceError):
            d.identify()
    assert not dev.sent


def test_142x_rechecks_each_command(fake, monkeypatch):
    dev = Fake142x(0x2444)
    fake(dev)
    send = dev.send_feature_report
    def unplug(data):
        n = send(data)
        dev.serial = "OTHER"
        return n
    monkeypatch.setattr(dev, "send_feature_report", unplug)
    with lbe142x.GPSDODevice.open() as d:
        with pytest.raises(lbe142x.GPSDODeviceError, match="identity changed"):
            d.modify(f1 = 12000000, f2 = 27000000)
    assert len(dev.sent) == 1 and dev.f1 == 12000000 and dev.f2 == 25000000


@pytest.mark.parametrize("argv", [ ["list"], ["monitor"], ["modify", "--f1", "12000000"] ])
@pytest.mark.parametrize("scenario", ["normal", ""])
def test_classic_simulation_never_opens_a_real_clock(monkeypatch, capsys, argv, scenario):
    monkeypatch.setenv("LBGPSDO_SIMULATE", scenario)
    monkeypatch.setattr(lbe142x, "_hid", lambda: pytest.fail("unexpected HID access"))
    monkeypatch.setattr(lbe142x, "find_nmea_port", lambda _: pytest.fail("unexpected port access"))
    rc, _, err = run(capsys, *argv)
    assert rc == 1 and "LBGPSDO_SIMULATE" in err
