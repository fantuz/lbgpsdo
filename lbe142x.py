#!/usr/bin/env python3

#
# Configuration Utility für Leo Bodnar GPSDO
#
# Copyright (C) 2020-2026  Mario Haustein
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
# Support for the LBE-1420 and LBE-1423, temporary frequencies, the NMEA
# monitor and the 1PPS chronometer follow the protocol notes of the lbe-142x
# project by Benjamin Vernoux (https://github.com/bvernoux/lbe-142x, MIT
# licence). The code here is a new implementation.
#

import argparse
from fractions import Fraction
import json
import os
import struct
import sys
import time


__version__ = "0.4.4"


hid = None

def _hid():
    global hid
    if hid is None:
        try:
            import hid as _hidmodule
        except ImportError as e:
            raise GPSDODeviceError(
                "The python 'hid' package (and the hidapi library) is required "
                "to access a device: %s" % e)
        if not hasattr(_hidmodule, "Device") and hasattr(_hidmodule, "device"):
            # PyPI's 'hidapi' (Debian and Ubuntu: python3-hid) has another
            # interface than PyPI's 'hid'. lbgpsdo.py has the adapter, which
            # also prefers the hidraw module on Linux.
            from lbgpsdo import _CythonHidapi
            _hidmodule = _CythonHidapi(_hidmodule)
        hid = _hidmodule
    return hid


def firmware_version(release):
    """
    Firmware version from the USB release number (bcdDevice), which is
    binary coded decimal: 0x0109 is version 1.09.
    """

    if all(c in "0123456789" for c in "%04x" % release):
        return "%x.%02x" % ( release >> 8, release & 0xff )
    return "%d.%d" % ( release >> 8, release & 0xff )



USB_VENDOR_ID = 0x1dd2

#
# Model table. The LBE-1421 and LBE-1423 share one protocol, the LBE-1420 is
# a single output device with different opcodes and status layout.
#
# Each command is a feature report whose first byte is the opcode, which
# doubles as the HID report ID. Frequencies are 32 bit little endian at
# `freq_offset`. The status is feature report 0x4b.
#
MODELS = \
{
    0x2443:
    {
        'name':        "LBE-1420",
        'outputs':     1,
        'fmax':        1600000000,
        'freq_offset': 1,
        'set_f':       { 1: 0x04 },
        'set_f_temp':  { 1: 0x03 },
        'set_level':   { 1: 0x07 },
        'pps':         False,
    },
    0x2444:
    {
        'name':        "LBE-1421",
        'outputs':     2,
        'fmax':        1400000000,
        'freq_offset': 5,
        'set_f':       { 1: 0x06, 2: 0x0a },
        'set_f_temp':  { 1: 0x05, 2: 0x09 },
        'set_level':   { 1: 0x0d, 2: 0x0e },
        'pps':         True,
    },
    0x226f:
    {
        'name':        "LBE-1423",
        'outputs':     2,
        'fmax':        1400000000,
        'freq_offset': 5,
        'set_f':       { 1: 0x06, 2: 0x0a },
        'set_f_temp':  { 1: 0x05, 2: 0x09 },
        'set_level':   { 1: 0x0d, 2: 0x0e },
        'pps':         True,
    },
}

USBIDS = [ ( USB_VENDOR_ID, pid ) for pid in MODELS ]

FMIN = 1

_OP_ENABLE   = 0x01
_OP_IDENTIFY = 0x02
_OP_PLL      = 0x0b
_OP_PPS      = 0x0c
_STATUS_REPORT = 0x4b

# LBE-1421 status report bytes 21 and 22, as read by upstream lbe142x.py.
_GNSS_SYSTEMS = { 0x01: "GPS", 0x02: "SBAS", 0x04: "Galileo", 0x08: "BeiDou", 0x40: "GLONASS" }
# Upstream uses different airborne codes when reading and writing. Keep
# unconfirmed model codes numeric until a device capture resolves them.
_DYNAMIC_MODELS = { 0x00: "portable", 0x02: "stationary" }



class GPSDODeviceError(RuntimeError):
    """
    Exception raised when a device cannot be found, opened or accessed.
    """


class GPSDONotFound(GPSDODeviceError, ValueError):
    """
    No device or more than one device matches a filter.
    """


class GPSDOParameterError(ValueError):
    """
    Invalid setting. The first argument maps setting names to messages.
    """

    def errortext(self):
        return "".join("%-7s %s\n" % ( k + ":", v ) for k, v in self.args[0].items())



def parse_frequency(value, name = "frequency"):
    """
    Parse a frequency in Hz given as int or string ("10000000", "10e6").
    The devices take whole Hz only, so fractional values are rejected.
    """

    try:
        f = Fraction(value.strip() if isinstance(value, str) else value)
    except (ValueError, TypeError, ZeroDivisionError):
        raise GPSDOParameterError({ name: "Invalid frequency %r." % ( value, ) })
    if f.denominator != 1:
        raise GPSDOParameterError({ name: "Frequency must be a whole number of Hz, got %s." % value })
    return int(f)



class GPSDODevice(object):
    """
    LBE-1420, LBE-1421 or LBE-1423 bound to an USB HID device.
    """

    RETRIES = 3
    RETRY_DELAY = 0.05
    COMMAND_DELAY = 0.02

    @classmethod
    def enumerate(cls):
        """
        Returns the USB device information descriptors of all detected
        devices as they are returned by the HID library.
        """

        for d in _hid().enumerate():
            if ( d['vendor_id'], d['product_id'] ) in USBIDS:
                yield d


    @classmethod
    def filter(cls, serial = None, device = None):
        """
        Filters the result of `enumerate()` by serial number and/or device
        path (str or bytes).
        """

        if isinstance(device, str):
            device = device.encode()
        for d in cls.enumerate():
            if serial is not None and serial != d.get('serial_number'):
                continue
            if device is not None and device != d['path']:
                continue
            yield d


    @classmethod
    def open(cls, serial = None, device = None):
        """
        Opens the single device matching the filter.

        :raises: :class:`GPSDONotFound`: none or more than one device found.
        """

        ds = list(cls.filter(serial = serial, device = device))
        if len(ds) == 0:
            raise GPSDONotFound("No LBE-142x device found")
        elif len(ds) > 1:
            raise GPSDONotFound("More than one LBE-142x device found. Please specify device path or serial number.")
        return cls(ds[0])


    @classmethod
    def openall(cls, serial = None, device = None):
        """
        Opens all devices matching the filter.
        """

        for dinfo in list(cls.filter(serial = serial, device = device)):
            yield cls(dinfo)


    def __init__(self, dinfo):
        """
        Opens a device. Use `open()` or `openall()` instead.
        """

        self.device = None

        self.path          =  dinfo['path'].decode()
        self.vid           =  dinfo['vendor_id']
        self.pid           =  dinfo['product_id']
        self.manufacturer  =  dinfo['manufacturer_string']
        self.product       =  dinfo['product_string']
        self.serial        =  dinfo.get('serial_number')
        self.version_major = (dinfo['release_number'] & 0xff00) >> 8
        self.version_minor =  dinfo['release_number'] & 0x00ff
        self.firmware      =  firmware_version(dinfo['release_number'])
        self.spec          =  MODELS[self.pid]
        self.model         =  self.spec['name']

        try:
            self.device = _hid().Device(path = dinfo['path'])
        except Exception as e:
            text = "Cannot open %s: %s." % ( self.path, e )
            # Only where there are device nodes: os.access() says no for
            # every HID path of Windows.
            if sys.platform != "win32" and os.path.exists(self.path) and not os.access(self.path, os.R_OK | os.W_OK):
                text += (" You have no read/write permission on it. Install 99-lbgpsdo.rules "
                         "into /etc/udev/rules.d, reload udev and replug the device.")
            raise GPSDODeviceError(text)

        try:
            self.read()
        except Exception:
            self.close()
            raise


    def close(self):
        if getattr(self, 'device', None) is not None:
            try:
                self.device.close()
            finally:
                self.device = None


    def __enter__(self):
        return self


    def __exit__(self, *exc):
        self.close()
        return False


    def __del__(self):
        self.close()


    def _transfer(self, what, method, *args):
        if self.device is None:
            raise GPSDODeviceError("Device %s is closed" % self.path)
        error = None
        for attempt in range(self.RETRIES):
            try:
                return getattr(self.device, method)(*args)
            except Exception as e:
                error = e
                time.sleep(self.RETRY_DELAY * (attempt + 1))
        raise GPSDODeviceError("%s on %s failed after %d attempts: %s (device unplugged?)" %
                               ( what, self.path, self.RETRIES, error ))


    def _command(self, opcode, payload = b"", offset = 1):
        buf = bytearray(60)
        buf[0] = opcode
        buf[offset:offset + len(payload)] = payload
        import lbgpsdo
        try:
            lbgpsdo._send_change(self, _hid(), buf)
        except lbgpsdo.GPSDODeviceError as e:
            raise GPSDODeviceError(str(e)) from e
        time.sleep(self.COMMAND_DELAY)


    def read(self):
        """
        Read status and configuration from the device.

        :returns: Status and configuration
        :rtype: dict
        """

        buf = self._transfer("Reading the status", "get_feature_report", _STATUS_REPORT, 60)
        if len(buf) < 21:
            raise GPSDODeviceError("Short status report from %s (%d bytes)" % ( self.path, len(buf) ))

        if buf[0] != _STATUS_REPORT:
            raise GPSDODeviceError("Unexpected status report ID from %s (expected 0x4B)" % self.path)

        status = buf[1]
        self.raw_status = status
        self.sat_lock   = bool(status & 0x01)
        self.pll_lock   = bool(status & 0x02)
        self.ant_ok     = bool(status & 0x04)
        self.f1         = struct.unpack("<I", buf[6:10])[0]
        self.fll        = bool(buf[18])

        # Older firmware can return a short report or pad unused bytes.
        # Clear the extension on every read so stale values cannot survive.
        self.gnss = self.dynamic = None
        if self.pid == 0x2444 and len(buf) >= 23 and buf[21:23] != b'\x00\x00':
            self.gnss, self.dynamic = buf[21:23]

        if self.spec['outputs'] == 2:
            self.out1    = bool(status & 0x20)
            self.out2    = bool(status & 0x40)
            self.pps1    = bool(status & 0x80)
            self.f2      = struct.unpack("<I", buf[14:18])[0]
            self.out1low = bool(buf[19])
            self.out2low = bool(buf[20])
        else:
            # The LBE-1420 doesn't report its output enable state.
            self.out1    = None
            self.out2    = None
            self.pps1    = False
            self.f2      = None
            self.out1low = bool(buf[10])
            self.out2low = None

        return self.asdict()


    def gnss_systems(self):
        """Names of the configured constellations and augmentation systems."""

        if self.gnss is None:
            return []
        return [ name for bit, name in _GNSS_SYSTEMS.items() if self.gnss & bit ]


    def asdict(self):
        """
        Identity, status and configuration as JSON-ready data.
        """

        info = \
        {
            'vid':          self.vid,
            'pid':          self.pid,
            'usb_id':       "%04x:%04x" % ( self.vid, self.pid ),
            'model':        self.model,
            'path':         self.path,
            'product':      self.product,
            'manufacturer': self.manufacturer,
            'serial':       self.serial,
            'firmware':     self.firmware,
            'status':
            {
                'sat_lock':    self.sat_lock,
                'pll_lock':    self.pll_lock,
                'locked':      self.sat_lock and self.pll_lock,
                'antenna_ok':  self.ant_ok,
                'mode':        "FLL" if self.fll else "PLL",
                'raw':         self.raw_status,
            },
            'outputs':
            [
                {
                    'output':    1,
                    'enabled':   self.out1,
                    'frequency': self.f1,
                    'pps':       self.pps1,
                    'low_level': self.out1low,
                },
            ] + ([
                {
                    'output':    2,
                    'enabled':   self.out2,
                    'frequency': self.f2,
                    'low_level': self.out2low,
                },
            ] if self.spec['outputs'] == 2 else []),
        }
        if self.gnss is not None:
            info['receiver'] = {
                'gnss_mask': self.gnss,
                'systems': self.gnss_systems(),
                'dynamic_code': self.dynamic,
                'dynamic_model': _DYNAMIC_MODELS.get(self.dynamic),
            }
        return info


    def enable(self, out1, out2):
        """
        Enable (`True`) or disable (`False`) the output drivers; `None` keeps
        the current state. The 1PPS mode works even with a disabled driver.
        """

        if out1 is None and out2 is None:
            return

        if self.spec['outputs'] == 1:
            if out2 is not None:
                raise GPSDOParameterError({ 'out2': "%s has only one output." % self.model })
            self._command(_OP_ENABLE, bytes([ 0x01 if out1 else 0x00 ]))
            return

        # As of firmware version 1.9 the flags are swapped in regards of output
        # assignment. 0x02 will configure output 1, but sets LED 2. 0x01 will
        # configure output 2, but sets LED 1.
        flags = 0
        if out1 or (out1 is None and self.out1):
            flags |= 0x02
        if out2 or (out2 is None and self.out2):
            flags |= 0x01
        self._command(_OP_ENABLE, bytes([ flags ]))


    def identify(self):
        """
        Blink the LEDs of the device.
        """

        self._command(_OP_IDENTIFY)


    def check_freq(self, output, f):
        if output > self.spec['outputs']:
            raise GPSDOParameterError({ 'f%d' % output: "%s has only one output." % self.model })
        if not FMIN <= f <= self.spec['fmax']:
            raise GPSDOParameterError({ 'f%d' % output: "Output %d frequency must be in the range of %d Hz to %d Hz for the %s." %
                                        ( output, FMIN, self.spec['fmax'], self.model ) })


    def set_freq(self, output, f, save):
        """
        Set the frequency of output 1 or 2 in Hz. If `save` is true it is
        stored in flash, otherwise it is temporary until power off.
        `None` leaves the output unchanged.
        """

        if f is None:
            return
        self.check_freq(output, f)
        opcode = self.spec['set_f' if save else 'set_f_temp'][output]
        self._command(opcode, struct.pack("<I", f), offset = self.spec['freq_offset'])


    def set_pll(self, pll):
        """
        PLL mode if `pll` is true, FLL mode if false, unchanged if `None`.
        """

        if pll is None:
            return
        self._command(_OP_PLL, bytes([ 0 if pll else 1 ]))


    def set_pps(self, pps):
        """
        Enable or disable the 1PPS signal on output 1 (LBE-1421/1423).
        """

        if pps is None:
            return
        if not self.spec['pps']:
            raise GPSDOParameterError({ 'pps': "%s has no 1PPS mode." % self.model })
        self._command(_OP_PPS, bytes([ 1 if pps else 0 ]))


    def set_level(self, output, lowlevel):
        """
        Low (`True`) or normal (`False`) drive level for an output.
        """

        if lowlevel is None:
            return
        if output not in self.spec['set_level']:
            raise GPSDOParameterError({ 'level%d' % output: "%s has only one output." % self.model })
        self._command(self.spec['set_level'][output], bytes([ 1 if lowlevel else 0 ]))


    def modify(self, out1 = None, out2 = None, f1 = None, f2 = None, save = False,
               pll = None, pps = None, out1low = None, out2low = None, verify = True,
               settle = 0.3):
        """
        Apply several settings at once. Everything is checked before the first
        command is sent. With `verify` the status is read back afterwards
        (after `settle` seconds) and compared.

        :raises: :class:`GPSDOParameterError`, :class:`GPSDODeviceError`
        :returns: Differences for settings the device can report. The LBE-1420
                  cannot confirm the enable state of output 1. An empty result
                  also occurs when verification is disabled.
        """

        for output, f in ( ( 1, f1 ), ( 2, f2 ) ):
            if f is not None:
                self.check_freq(output, f)
        if pps is not None and not self.spec['pps']:
            raise GPSDOParameterError({ 'pps': "%s has no 1PPS mode." % self.model })
        if self.spec['outputs'] == 1 and ( out2 is not None or out2low is not None ):
            raise GPSDOParameterError({ 'out2': "%s has only one output." % self.model })

        self.enable(out1, out2)
        self.set_freq(1, f1, save)
        self.set_freq(2, f2, save)
        self.set_pll(pll)
        self.set_pps(pps)
        self.set_level(1, out1low)
        self.set_level(2, out2low)

        if not verify:
            return {}

        time.sleep(settle)
        self.read()
        expected = { 'f1': f1, 'f2': f2, 'out1low': out1low, 'out2low': out2low, 'pps1': pps }
        if self.spec['outputs'] == 2:
            expected.update(out1 = out1, out2 = out2)
        if pll is not None:
            expected['fll'] = not pll
        return { k: ( v, getattr(self, k) ) for k, v in expected.items() if v is not None and getattr(self, k) != v }


    def infotext(self):
        """
        Returns current device status and configuration as formatted text.
        """

        result = ""

        result += "Device information\n"
        result += "------------------\n"
        result += "VID, PID:     0x%04x:0x%04x\n" % ( self.vid, self.pid )
        result += "Device:       %s\n"            % self.path
        result += "Product:      %s\n"            % self.product
        result += "Model:        %s\n"            % self.model
        result += "Manufacturer: %s\n"            % self.manufacturer
        result += "S/N:          %s\n"            % self.serial
        result += "Firmware:     %s\n"            % self.firmware
        result += "\n"

        result += "Device status\n"
        result += "-------------\n"
        result += "SAT lock:     %s\n" % ( "LOCKED"  if self.sat_lock else "unlocked" )
        result += "PLL lock:     %s\n" % ( "LOCKED"  if self.pll_lock else "unlocked" )
        result += "Antenna:      %s\n" % ( "OK"      if self.ant_ok   else "short-circuit" )
        result += "Mode:         %s\n" % ( "FLL"     if self.fll      else "PLL" )
        if self.gnss is not None:
            systems = ", ".join(self.gnss_systems()) or "none recognized"
            result += "GNSS systems: %s (0x%02x)\n" % ( systems, self.gnss )
            result += "Dyn. model:   %s (0x%02x)\n" % ( _DYNAMIC_MODELS.get(self.dynamic, "unknown"), self.dynamic )
        result += "\n"

        result += "Output settings\n"
        result += "---------------\n"

        result += "Output 1:    "
        if self.pps1:
            result += "     1 PPS   "
        elif self.out1 is False:
            result += "       ---   "
        else:
            result += "%10d Hz" % self.f1
        result += "  level: %s\n" % ( "LOW" if self.out1low else "NORMAL" )

        if self.spec['outputs'] == 2:
            result += "Output 2:    "
            if not self.out2:
                result += "       ---   "
            else:
                result += "%10d Hz" % self.f2
            result += "  level: %s\n" % ( "LOW" if self.out2low else "NORMAL" )

        return result



#
# NMEA stream and 1PPS (LBE-1421/1423)
#
# These models also enumerate as a USB CDC serial port (/dev/ttyACM*) which
# carries the NMEA output of the GPS receiver. The receiver's 1PPS drives the
# DCD line of that port.
#

class NMEAParser(object):
    """
    Parser for RMC, GGA, GSA and GSV sentences. `feed()` takes one line and
    returns the updated state, or `None` if the line was ignored.
    """

    SYSTEMS = { 'GP': "GPS", 'GL': "GLONASS", 'GA': "Galileo", 'GB': "BeiDou", 'BD': "BeiDou", 'GQ': "QZSS", 'GN': "GNSS" }

    def __init__(self):
        self.state = { 'utc': None, 'date': None, 'valid': False, 'lat': None, 'lon': None,
                       'alt_msl_m': None, 'fix_quality': 0, 'sats_used': 0, 'hdop': None,
                       'pdop': None, 'fix_type': None, 'used_prns': [], 'satellites': {} }
        self._gsv = {}
        self.stats = { 'lines': 0, 'checksum_errors': 0, 'ignored': 0 }

    @staticmethod
    def checksum_ok(line):
        if not line.startswith("$") or "*" not in line:
            return False
        body, _, cs = line[1:].partition("*")
        x = 0
        for c in body:
            x ^= ord(c)
        try:
            return int(cs[:2], 16) == x
        except ValueError:
            return False

    @staticmethod
    def _coord(value, hemi):
        if not value:
            return None
        v = float(value)
        deg = int(v // 100)
        r = deg + (v - deg * 100) / 60
        return -r if hemi in ( "S", "W" ) else r

    @staticmethod
    def _num(value, kind = float):
        try:
            return kind(value) if value != "" else None
        except ValueError:
            return None

    def feed(self, line):
        line = line.strip()
        if not line.startswith("$"):
            return None
        self.stats['lines'] += 1
        if "*" in line and not self.checksum_ok(line):
            self.stats['checksum_errors'] += 1
            return None
        f = line[1:].split("*")[0].split(",")
        if len(f[0]) < 5:
            self.stats['ignored'] += 1
            return None
        talker, kind = f[0][:2], f[0][2:]
        st = self.state

        if kind == "RMC" and len(f) >= 10:
            st['utc'] = self._time(f[1])
            st['valid'] = f[2] == "A"
            if st['valid']:
                st['lat'] = self._coord(f[3], f[4])
                st['lon'] = self._coord(f[5], f[6])
            if len(f[9]) == 6:
                st['date'] = "20%s-%s-%s" % ( f[9][4:6], f[9][2:4], f[9][0:2] )
        elif kind == "GGA" and len(f) >= 10:
            st['utc'] = self._time(f[1])
            st['fix_quality'] = self._num(f[6], int) or 0
            st['sats_used'] = self._num(f[7], int) or 0
            st['hdop'] = self._num(f[8])
            st['alt_msl_m'] = self._num(f[9])
            if st['fix_quality']:
                st['lat'] = self._coord(f[2], f[3])
                st['lon'] = self._coord(f[4], f[5])
        elif kind == "GSA" and len(f) >= 15:
            st['fix_type'] = { 1: "no fix", 2: "2D", 3: "3D" }.get(self._num(f[2], int))
            st['used_prns'] = sorted(int(x) for x in f[3:15] if x.isdigit())
            if len(f) > 15:
                st['pdop'] = self._num(f[15])
        elif kind == "GSV" and len(f) >= 4:
            system = self.SYSTEMS.get(talker, talker)
            total, num = self._num(f[1], int), self._num(f[2], int)
            if num == 1:
                self._gsv[system] = []
            if system not in self._gsv:
                return None
            for i in range(4, len(f) - 3, 4):
                if f[i]:
                    self._gsv[system].append({ 'svid': self._num(f[i], int), 'elev': self._num(f[i + 1], int),
                                               'azim': self._num(f[i + 2], int), 'cno': self._num(f[i + 3], int) })
            if num == total:
                st['satellites'][system] = self._gsv.pop(system)
        else:
            self.stats['ignored'] += 1
            return None

        return st

    @staticmethod
    def _time(value):
        if len(value) < 6:
            return None
        return "%s:%s:%s" % ( value[0:2], value[2:4], value[4:] )


class PPSTracker(object):
    """
    Interval statistics of 1PPS edges (timestamps in seconds).
    """

    def __init__(self, history = 30):
        self.history = history
        self.edges = 0
        self.last = None
        self.intervals = []

    def edge(self, t):
        if self.last is not None:
            self.intervals.append(t - self.last)
            del self.intervals[:-self.history]
        self.last = t
        self.edges += 1

    def stats(self):
        iv = self.intervals
        if not iv:
            return { 'edges': self.edges, 'samples': 0 }
        mean = sum(iv) / len(iv)
        return { 'edges': self.edges, 'samples': len(iv),
                 'mean_ms': round(mean * 1000, 3),
                 'min_ms': round(min(iv) * 1000, 3), 'max_ms': round(max(iv) * 1000, 3),
                 'jitter_ms': round((max(iv) - min(iv)) * 1000, 3) }


def find_nmea_port(serial = None):
    """
    Find the CDC serial port of an LBE-142x through sysfs (Linux).
    Returns the device path or `None`.
    """

    base = "/sys/class/tty"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for name in names:
        if not name.startswith("ttyACM"):
            continue
        d = os.path.realpath(os.path.join(base, name, "device"))
        # Walk up to the USB device directory holding idVendor.
        for _ in range(4):
            vid = os.path.join(d, "idVendor")
            if os.path.exists(vid):
                try:
                    with open(vid) as f:
                        if f.read().strip() != "%04x" % USB_VENDOR_ID:
                            break
                    if serial is not None:
                        with open(os.path.join(d, "serial")) as f:
                            if f.read().strip() != serial:
                                break
                except OSError:
                    break
                return "/dev/" + name
            d = os.path.dirname(d)
    return None


class SerialPort(object):
    """
    Minimal raw serial reader with DCD access (Linux, no extra packages).
    """

    def __init__(self, path):
        import termios
        self.path = path
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            hint = " Join the 'dialout' group (or the group owning the port) and log in again." if e.errno == 13 else ""
            raise GPSDODeviceError("Cannot open %s: %s.%s" % ( path, e.strerror, hint ))
        attrs = termios.tcgetattr(self.fd)
        attrs[0] = 0                                    # iflag
        attrs[1] = 0                                    # oflag
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0                                    # lflag: raw
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        self.buffer = b""

    def dcd(self):
        import fcntl
        import termios
        try:
            v = fcntl.ioctl(self.fd, termios.TIOCMGET, struct.pack("I", 0))
            return bool(struct.unpack("I", v)[0] & termios.TIOCM_CAR)
        except OSError:
            return None

    def readlines(self, timeout):
        import select
        r, _, _ = select.select([ self.fd ], [], [], timeout)
        if r:
            try:
                data = os.read(self.fd, 4096)
            except BlockingIOError:
                data = b""
            if not data and r:
                raise GPSDODeviceError("%s closed (device unplugged?)" % self.path)
            self.buffer += data
        lines = []
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            lines.append(line.decode("ascii", "replace").strip())
        return lines

    def close(self):
        os.close(self.fd)



#
# Command Callbacks
#

def _emit_json(data):
    json.dump(data, sys.stdout, indent = 2)
    sys.stdout.write("\n")


def command_list(args):
    devices = [ { 'usb_id': "%04x:%04x" % ( d['vendor_id'], d['product_id'] ),
                  'path': d['path'].decode(), 'serial': d.get('serial_number'),
                  'product': d['product_string'], 'model': MODELS[d['product_id']]['name'] }
                for d in GPSDODevice.enumerate() ]
    if args.json:
        _emit_json(devices)
    else:
        for d in devices:
            sys.stdout.write("%s %-16s  %s  %s\n" % ( d['usb_id'], d['path'], d['serial'], d['product'] ))
    return 0


def command_detail(args):
    infos = []
    first = True
    for d in GPSDODevice.openall(serial = args.serial, device = args.device):
        with d:
            infos.append(d.asdict())
            if not args.json:
                if not first:
                    sys.stdout.write("\n\n")
                first = False
                sys.stdout.write(d.infotext())
    if args.json:
        _emit_json(infos)
    return 0


def command_status(args):
    infos = []
    for d in GPSDODevice.openall(serial = args.serial, device = args.device):
        with d:
            infos.append(d.asdict())
    if args.json:
        _emit_json(infos)
    else:
        for i in infos:
            st = i['status']
            sys.stdout.write("%-14s %s: SAT %-8s  PLL %-8s  Antenna %s  %s\n" % \
                ( i['serial'], i['path'],
                  "locked" if st['sat_lock'] else "unlocked",
                  "locked" if st['pll_lock'] else "unlocked",
                  "OK" if st['antenna_ok'] else "FAULT", st['mode'] ))
    if args.check:
        if not infos:
            return 1
        return 0 if all(i['status']['locked'] for i in infos) else 3
    return 0


def command_modify(args):
    f1 = parse_frequency(args.f1, 'f1') if args.f1 is not None else None
    f2 = parse_frequency(args.f2, 'f2') if args.f2 is not None else None
    changes = {
        'out1': args.out1, 'out2': args.out2, 'f1': f1, 'f2': f2,
        'pll': args.pll, 'pps': args.pps, 'out1low': args.out1low, 'out2low': args.out2low,
    }
    requested = { k for k, v in changes.items() if v is not None }
    with GPSDODevice.open(serial = args.serial, device = args.device) as d:
        diff = d.modify(**changes, save = args.save, verify = args.verify)
        unverifiable = ['out1'] if d.spec['outputs'] == 1 and 'out1' in requested else []
        if args.json:
            result = d.asdict()

    # Report a mismatch once, preserving both the device status and the error.
    if diff:
        error = "Read back differs: " + ", ".join(
            f"{k} expected {a}, device has {b}" for k, ( a, b ) in diff.items())
    if args.json:
        if diff:
            verification = "mismatch"
            result['error'] = error
        elif not args.verify or not requested:
            verification = "skipped"
        elif unverifiable:
            verification = "partial" if requested.difference(unverifiable) else "unavailable"
        else:
            verification = "verified"
        result.update(ok = not diff, verified = verification == "verified",
                      verification = verification, unverifiable = unverifiable,
                      mismatch = { k: { 'expected': a, 'device': b } for k, ( a, b ) in diff.items() })
        _emit_json(result)
    else:
        if unverifiable:
            sys.stderr.write("Warning: the LBE-1420 cannot report whether output 1 is enabled. "
                             "Check the output independently.\n")
        if diff:
            raise GPSDODeviceError(error)
    return 1 if diff else 0


def command_identify(args):
    with GPSDODevice.open(serial = args.serial, device = args.device) as d:
        d.identify()
    return 0


def command_monitor(args):
    port = args.port or find_nmea_port(args.serial)
    if not port:
        raise GPSDODeviceError("No LBE-142x serial port found. Give it with --port /dev/ttyACM0.")
    sp = SerialPort(port)
    parser = NMEAParser()
    pps = PPSTracker()
    dcd = sp.dcd()
    last_print = 0
    deadline = None if args.duration is None else time.monotonic() + args.duration
    try:
        while deadline is None or time.monotonic() < deadline:
            for line in sp.readlines(0.02):
                parser.feed(line)
            now = time.monotonic()
            d = sp.dcd()
            if d and dcd is False:
                pps.edge(now)
            if d is not None:
                dcd = d
            if now - last_print >= args.interval:
                last_print = now
                st = dict(parser.state, pps = pps.stats(), port = port, stream = parser.stats)
                if args.json:
                    sys.stdout.write(json.dumps(st) + "\n")
                else:
                    sats = sum(len(v) for v in st['satellites'].values())
                    p = st['pps']
                    sys.stdout.write("%s %s  %-6s used %2d/%2d  lat %s lon %s alt %s m  PPS %s\n" % \
                        ( st['date'] or "----------", st['utc'] or "--:--:--",
                          st['fix_type'] or "-", st['sats_used'], sats,
                          "%+.6f" % st['lat'] if st['lat'] is not None else "-",
                          "%+.6f" % st['lon'] if st['lon'] is not None else "-",
                          "%.1f" % st['alt_msl_m'] if st['alt_msl_m'] is not None else "-",
                          "%d edges, interval %.1f ms (min %.1f, max %.1f)" % ( p['edges'], p['mean_ms'], p['min_ms'], p['max_ms'] )
                          if p.get('samples') else "%d edges" % p['edges'] ))
                sys.stdout.flush()
    finally:
        sp.close()
    return 0



#
# Command Line Parser
#

def parser_add_device(p):
    p.add_argument(
        '-s', '--serial',
        dest = 'serial',
        metavar = 'S/N',
        help = "Serial number of GPS device")

    p.add_argument(
        '-d', '--device',
        dest = 'device',
        metavar = 'PATH',
        help = "Path specification of the USB HID device")


def parser_add_json(p):
    p.add_argument(
        '-j', '--json',
        action = 'store_true',
        help = "Write machine readable JSON to stdout")


def parser_add_config(p):
    c = p.add_argument_group(title = "Configuration")

    c.add_argument('--f1', metavar = 'HZ', help = "Output 1 frequency in Hz (e.g. 10000000 or 10e6)")
    c.add_argument('--f2', metavar = 'HZ', help = "Output 2 frequency in Hz (LBE-1421/1423)")
    c.add_argument('--save', action = 'store_true',
                   help = "Save the frequencies to flash memory (default: temporary until power off)")
    mode = c.add_mutually_exclusive_group()
    mode.add_argument('--pll', dest = 'pll', action = 'store_const', const = True, help = "Set PLL mode")
    mode.add_argument('--fll', dest = 'pll', action = 'store_const', const = False, help = "Set FLL mode")
    output1 = c.add_mutually_exclusive_group()
    output1.add_argument('--enable1', '--out1-enable', dest = 'out1', action = 'store_const', const = True, help = "Enable output 1")
    output1.add_argument('--disable1', '--out1-disable', dest = 'out1', action = 'store_const', const = False, help = "Disable output 1")
    pps = c.add_mutually_exclusive_group()
    pps.add_argument('--pps-enable', dest = 'pps', action = 'store_const', const = True, help = "Enable PPS signal on output 1 (LBE-1421/1423)")
    pps.add_argument('--pps-disable', dest = 'pps', action = 'store_const', const = False, help = "Disable PPS signal on output 1 (LBE-1421/1423)")
    level1 = c.add_mutually_exclusive_group()
    level1.add_argument('--level1-low', dest = 'out1low', action = 'store_const', const = True, help = "Output 1 drive low level")
    level1.add_argument('--level1-normal', dest = 'out1low', action = 'store_const', const = False, help = "Output 1 drive normal level")
    output2 = c.add_mutually_exclusive_group()
    output2.add_argument('--enable2', '--out2-enable', dest = 'out2', action = 'store_const', const = True, help = "Enable output 2")
    output2.add_argument('--disable2', '--out2-disable', dest = 'out2', action = 'store_const', const = False, help = "Disable output 2")
    level2 = c.add_mutually_exclusive_group()
    level2.add_argument('--level2-low', dest = 'out2low', action = 'store_const', const = True, help = "Output 2 drive low level")
    level2.add_argument('--level2-normal', dest = 'out2low', action = 'store_const', const = False, help = "Output 2 drive normal level")
    c.add_argument('--no-verify', dest = 'verify', action = 'store_false', default = True,
                   help = "Don't read the status back after the change")


def build_parser():
    parser = argparse.ArgumentParser(
        exit_on_error = False,
        description = "Configuration utility for Leo Bodnar LBE-1420, LBE-1421 and LBE-1423 GPS clocks.")
    parser.add_argument('--version', action = 'version', version = "%(prog)s " + __version__)
    sub = parser.add_subparsers()

    p = sub.add_parser('list', aliases = [ 'l' ], help = "List devices")
    parser_add_json(p)
    p.set_defaults(func = command_list)

    p = sub.add_parser('status', aliases = [ 's' ], help = "Show lock status")
    parser_add_device(p)
    parser_add_json(p)
    p.add_argument('--check', action = 'store_true',
                   help = "Exit with code 3 unless every device has SAT and PLL lock (1 if no device)")
    p.set_defaults(func = command_status)

    p = sub.add_parser('detail', aliases = [ 'd' ], help = "Show details of a device")
    parser_add_device(p)
    parser_add_json(p)
    p.set_defaults(func = command_detail)

    p = sub.add_parser('modify', aliases = [ 'm' ], exit_on_error = False, help = "Change configuration of a single device")
    parser_add_device(p)
    parser_add_config(p)
    parser_add_json(p)
    p.set_defaults(func = command_modify)

    p = sub.add_parser('identify', aliases = [ 'i' ], help = "Blink the LEDs of a device")
    parser_add_device(p)
    p.set_defaults(func = command_identify, json = False)

    p = sub.add_parser('monitor', help = "Show NMEA position, satellites and 1PPS timing (LBE-1421/1423, Linux)")
    p.add_argument('-s', '--serial', metavar = 'S/N', help = "Serial number, to pick the right serial port")
    p.add_argument('-p', '--port', metavar = 'PATH', help = "Serial port, e.g. /dev/ttyACM0 (default: found through sysfs)")
    p.add_argument('-i', '--interval', type = float, default = 1.0, metavar = 'S', help = "Seconds between output lines (default 1)")
    p.add_argument('-t', '--duration', type = float, metavar = 'S', help = "Stop after S seconds (default: run until interrupted)")
    parser_add_json(p)
    p.set_defaults(func = command_monitor)

    return parser


parser = build_parser()


def main(argv = None):
    if argv is None:
        argv = sys.argv[1:]
    try:
        args = parser.parse_args(argv)
    except argparse.ArgumentError as e:
        # Parsing can fail before argparse reaches a trailing --json.
        if '--json' in argv or '-j' in argv:
            _emit_json({ 'ok': False, 'error': str(e) })
        else:
            sys.stderr.write(f"Parameter error: {e}\n")
        return 2
    if 'func' not in args:
        parser.print_help()
        return 0
    json_mode = getattr(args, 'json', False)
    try:
        if os.environ.get("LBGPSDO_SIMULATE"):
            raise GPSDODeviceError("LBGPSDO_SIMULATE supports classic clocks only. No LBE-142x device was opened.")
        return args.func(args)
    except GPSDOParameterError as e:
        if json_mode:
            _emit_json({ 'ok': False, 'error': "Parameter error", 'errors': e.args[0] })
        else:
            sys.stdout.write("Parameter error:\n" + e.errortext())
        return 2
    except GPSDODeviceError as e:
        if json_mode:
            _emit_json({ 'ok': False, 'error': str(e) })
        else:
            sys.stderr.write("Error: %s\n" % e)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
