#!/usr/bin/env python3

#
# Simulated Leo Bodnar GPS Reference Clock for lbgpsdo
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
#

"""
A simulated GPS Reference Clock that stands in for the `hid` module.

It answers the same feature reports and interrupt reports as a real clock,
so the command line tool and the desktop app can be tried, tested and
demonstrated without hardware. Settings live in memory only.

Use it from the command line with the environment variable
`LBGPSDO_SIMULATE`, or from Python:

    import lbgpsdo, lbgpsdo_sim
    lbgpsdo.hid = lbgpsdo_sim.SimulatedHid()

`LBGPSDO_SIMULATE` (and `SimulatedHid.from_spec()`) takes a comma
separated list of clocks:

    normal   dual output clock, receiver fix and GPS lock reported
    ublox7   dual output clock whose own GPS flag says "unlocked" although
             its receiver has a fix (seen on an LBE-1418 with a u-blox 7)
    nofix    dual output clock, receiver without fix, PLL locked
    fw105    dual output clock on firmware 1.05: status reports of 2 bytes,
             without room for receiver data, GPS and PLL locked
    factory  like ublox7, in the state after a firmware flash: Leo Bodnar's
             setting for 10 MHz (oscillator at 6.1 GHz), 32 mA, and the USB
             serial 0000000000 such clocks can report
    mini     Mini GPS Reference Clock (single output)

"1", "yes" and "true" mean "normal".
"""

import struct
import sys
import threading
import time

import lbgpsdo


# Settings of a new simulated clock: both outputs on at 8 mA. The dividers
# for 10 MHz on output 1 and 25 MHz on output 2 come from the solver.
DEFAULT_CONFIG = dict(out1 = True, out2 = True, level = 0, skew = 0, bw = 15)

# Dividers reported in hamarituc/lbgpsdo#3, with both outputs at 10 MHz.
FACTORY_CONFIG = dict(out1 = True, out2 = True, level = 3, fin = 97600, n3 = 1, n2_hs = 10, n2_ls = 6250,
                      n1_hs = 5, nc1_ls = 122, nc2_ls = 122, skew = 0, bw = 9)

SCENARIOS = ( "normal", "ublox7", "nofix", "fw105", "factory", "mini" )

# Length of the status reports on the interrupt endpoint: 64 bytes with
# firmware 1.17, 2 bytes (loss count and status) with firmware 1.05.
REPORT_LENGTH = 64
REPORT_LENGTH_FW105 = 2

# Time the simulated PLL needs to lock again after a PLL change.
PLL_RELOCK_S = 1.5

# Interval of the status reports on the interrupt endpoint.
REPORT_INTERVAL_S = 0.05


def simulation_names(spec):
    """Validate the whole list before building clocks or starting discovery."""
    names = []
    for part in spec.split(","):
        name = part.strip().lower()
        if name in ( "1", "yes", "true", "on" ):
            name = "normal"
        if name not in SCENARIOS:
            raise ValueError("Unknown simulated clock %r, use one of %s" % ( name, ", ".join(SCENARIOS) ))
        names.append(name)
    return names


def _default_config():
    config = dict(DEFAULT_CONFIG)
    config.update(lbgpsdo.GPSDO.solve(10000000, 25000000))
    return config


def feature_report(state, report_id, size):
    """
    Answer to a request for the 60 byte settings report, as the system's HID
    driver gives it. Windows refuses a buffer without room for the report ID
    byte and puts that byte first; Linux returns the settings alone.
    """

    if sys.platform == "win32":
        if size < len(state) + 1:
            raise OSError("read error")
        return bytes([ report_id ]) + bytes(state)
    return bytes(state[:size])


class SimulatedClock(object):
    """
    One simulated clock. Implements the methods of `hid.Device` that
    lbgpsdo uses.
    """

    def __init__(self, index = 0, scenario = "normal", config = None):
        if scenario not in SCENARIOS:
            raise ValueError("Unknown simulated clock %r, use one of %s" % ( scenario, ", ".join(SCENARIOS) ))
        self.index = index
        self.scenario = scenario
        self.pid = 0x2211 if scenario == "mini" else 0x2210
        self.serial = "0000000000" if scenario == "factory" else "SIM%05d" % ( index + 1 )
        self.loss_count = 1
        self.receiver_fix = scenario != "nofix"
        self.sat_flag = scenario in ( "normal", "fw105", "mini" )
        self.release = 0x0105 if scenario == "fw105" else 0x0117
        self.report_length = REPORT_LENGTH_FW105 if scenario == "fw105" else REPORT_LENGTH
        self.state = bytearray(60)
        self.pll_locked_at = 0.0   # running for a while: locked
        self.ubx = []
        self.commands = []
        self.lock = threading.Lock()
        self.opened = 0
        # Set to False to simulate pulling the USB cable.
        self.connected = True
        # Set to True for a clock that stays connected but whose settings
        # cannot be read (as the 0.4.0 Windows build saw on a real clock).
        self.settings_read_fails = False
        g = lbgpsdo.GPSDO()
        g.update(**(config or ( FACTORY_CONFIG if scenario == "factory" else _default_config() )))
        self._load(g)


    def dinfo(self):
        return \
        {
            'path':                ( "sim:%d" % self.index ).encode(),
            'vendor_id':           lbgpsdo.USB_VENDOR_ID,
            'product_id':          self.pid,
            'manufacturer_string': "Leo Bodnar (simulated)",
            'product_string':      "Mini GPS Reference Clock" if self.pid == 0x2211 else "GPS Reference Clock",
            'serial_number':       self.serial,
            'release_number':      self.release,
        }


    def _load(self, g):
        s = self.state
        s[0] = ( 1 if g.out1 else 0 ) | ( 2 if g.out2 else 0 )
        s[1] = g.level
        s[2:5]   = struct.pack("<I", g.fin)[0:3]
        s[5:8]   = struct.pack("<I", g.n3 - 1)[0:3]
        s[8]     = g.n2_hs - 4
        s[9:12]  = struct.pack("<I", g.n2_ls - 1)[0:3]
        s[12]    = g.n1_hs - 4
        s[13:16] = struct.pack("<I", g.nc1_ls - 1)[0:3]
        s[16:19] = struct.pack("<I", g.nc2_ls - 1)[0:3]
        s[19]    = g.skew
        s[20]    = g.bw


    # hid.Device interface

    def _check_connected(self):
        if not self.connected:
            raise OSError("simulated clock unplugged")


    def get_feature_report(self, report_id, size):
        self._check_connected()
        if self.settings_read_fails:
            raise OSError("read error")
        with self.lock:
            return feature_report(self.state, report_id, size)


    def send_feature_report(self, data):
        self._check_connected()
        data = bytes(data)
        if not data or data[0] != 0:
            raise OSError("report ID must be zero")
        with self.lock:
            self.commands.append(data)
            cmd = data[1]
            if cmd == 1:
                self.state[0] = data[2] & 0x03
            elif cmd == 3:
                if data[2] > 3:
                    raise OSError("invalid drive level")
                self.state[1] = data[2]
            elif cmd == 4:
                self.state[2:21] = data[2:21]
                self.pll_locked_at = time.monotonic() + PLL_RELOCK_S
            elif cmd == 8 and self.report_length > 2:
                # Firmware 1.05 has no room for the answers. What it does
                # with the command is unknown; lbgpsdo never sends it there.
                self._answer_ubx(data[2], data[3], data[4] | ( data[5] << 8 ))
            # 2 (identify) and 0x0a (stream enable) change no setting.
        return len(data)


    def read(self, size, timeout = None):
        self._check_connected()
        with self.lock:
            if self.ubx:
                return self._report(self._status() | 0x80, self.ubx.pop(0))[:size]
        wait = REPORT_INTERVAL_S if timeout is None else min(REPORT_INTERVAL_S, timeout / 1000)
        time.sleep(wait)
        with self.lock:
            return self._report(self._status())[:size]


    def _report(self, status, data = b""):
        # Reports have a fixed length; the rest after UBX data is padding.
        return ( bytes([ self.loss_count, status ]) + data ).ljust(self.report_length, b"\0")


    def close(self):
        pass


    # Simulation

    def _status(self):
        pll = time.monotonic() >= self.pll_locked_at
        status = 0
        if not self.sat_flag:
            status |= 0x01
        if not pll:
            status |= 0x02
        if self.scenario == "fw105":
            status |= 0x0c      # as a real clock on 1.05 sends it; meaning unknown
        return status


    def _answer_ubx(self, msg_class, msg_id, length):
        if length:
            return  # A message with payload would change a receiver setting.
        payload = self._ubx_payload(msg_class, msg_id)
        if payload is None:
            return
        frame = lbgpsdo.UBXParser.frame(msg_class, msg_id, payload)
        for i in range(0, len(frame), 62):
            self.ubx.append(frame[i:i + 62])


    def _ubx_payload(self, msg_class, msg_id):
        ublox7 = self.scenario in ( "ublox7", "factory", "mini" )
        if ( msg_class, msg_id ) == ( 0x0a, 0x04 ):
            # MON-VER
            sw, hw = ( b"1.00 (59842)", b"00040007" ) if ublox7 else ( b"ROM CORE 3.01 (107888)", b"00080000" )
            ext = [ b"PROTVER 14.00", b"GPS;SBAS;GLO;QZSS" ] if ublox7 else [ b"FWVER=SPG 3.01", b"PROTVER=18.00" ]
            return sw.ljust(30, b"\0") + hw.ljust(10, b"\0") + b"".join(e.ljust(30, b"\0") for e in ext)
        if ( msg_class, msg_id ) == ( 0x0a, 0x09 ):
            # MON-HW: antenna OK and powered, jamming indicator "ok".
            p = bytearray(60)
            p[16:23] = struct.pack("<HHBBB", 82, 3400, 2, 1, 0x01 | ( 1 << 2 ))
            p[45] = 12
            return bytes(p)
        if ( msg_class, msg_id ) == ( 0x01, 0x07 ):
            # NAV-PVT. The simulated position is 0/0: real positions must
            # never end up in screenshots or logs.
            t = time.gmtime()
            fix = 3 if self.receiver_fix else 0
            numsv = 9 if self.receiver_fix else 0
            head = struct.pack("<IHBBBBBBIiBBBBiiiiII",
                               ( int(time.time()) % 604800 ) * 1000, t.tm_year, t.tm_mon, t.tm_mday,
                               t.tm_hour, t.tm_min, t.tm_sec, 0x07, 25 if fix else 0xffffffff, 0,
                               fix, 0x01 if fix else 0, 0, numsv, 0, 0, 0, 0,
                               2500 if fix else 0xffffffff, 4000 if fix else 0xffffffff)
            p = bytearray(84 if ublox7 else 92)
            p[0:48] = head
            p[76:78] = struct.pack("<H", 145 if fix else 9999)
            return bytes(p)
        if ( msg_class, msg_id ) == ( 0x01, 0x30 ):
            # NAV-SVINFO: twelve GPS satellites, eleven with a signal, nine
            # used if there is a fix.
            sats = [ ( 2, 41 ), ( 5, 38 ), ( 7, 35 ), ( 9, 33 ), ( 13, 31 ), ( 15, 29 ),
                     ( 18, 27 ), ( 20, 24 ), ( 24, 22 ), ( 27, 18 ), ( 29, 16 ), ( 30, 0 ) ]
            p = struct.pack("<IBBH", 0, len(sats), 0x04, 0)
            for i, ( svid, cno ) in enumerate(sats):
                used = self.receiver_fix and i < 9
                p += struct.pack("<BBBBBbhi", i, svid, 0x01 if used else 0, 7 if cno else 1,
                                 cno, 20 + 5 * i, 30 * i, 0)
            return p
        if ( msg_class, msg_id ) == ( 0x01, 0x35 ) and not ublox7:
            # NAV-SAT (M8 and later)
            sats = [ ( 0, 2, 41 ), ( 0, 5, 38 ), ( 0, 7, 35 ), ( 6, 3, 33 ), ( 6, 11, 30 ), ( 2, 4, 28 ) ]
            p = struct.pack("<IBBH", 0, 1, len(sats), 0)
            for i, ( gnss, svid, cno ) in enumerate(sats):
                flags = ( 0x08 if self.receiver_fix else 0 ) | 0x07 | ( 1 << 4 )
                p += struct.pack("<BBBbhhI", gnss, svid, cno, 30 + 5 * i, 40 * i, 0, flags)
            return p
        if ( msg_class, msg_id ) == ( 0x01, 0x22 ):
            # NAV-CLOCK
            return struct.pack("<IiiII", 0, 51234, -1530, 25, 310)
        return None


class SimulatedHid(object):
    """
    Drop-in replacement for the `hid` module (pyhidapi interface) that
    serves simulated clocks.
    """

    def __init__(self, scenarios = ( "normal", )):
        self.clocks = [ SimulatedClock(i, s) for i, s in enumerate(scenarios) ]


    @classmethod
    def from_spec(cls, spec):
        """
        Build from the value of `LBGPSDO_SIMULATE`, e.g. "1" or "ublox7,mini".
        """

        return cls(simulation_names(spec))


    def enumerate(self, vid = 0, pid = 0):
        for clock in self.clocks:
            if not clock.connected:
                continue
            d = clock.dinfo()
            if vid and vid != d['vendor_id']:
                continue
            if pid and pid != d['product_id']:
                continue
            yield d


    def Device(self, path = None):
        if isinstance(path, str):
            path = path.encode()
        for clock in self.clocks:
            if clock.connected and clock.dinfo()['path'] == path:
                clock.opened += 1
                return clock
        raise OSError("no simulated clock at %r" % ( path, ))
