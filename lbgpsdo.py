#!/usr/bin/env python3

#
# Configuration Utility für Leo Bodnar GPSDO
#
# Copyright (C) 2020  Mario Haustein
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

import argparse
from fractions import Fraction
import json
import math
import struct
import sys
import time

from lbgpsdo_hid import _CythonHidapi, load_backend


__version__ = "0.4.10"


# The HID library is only needed to talk to a real device. Importing it lazily
# keeps the offline features (analyze, compute, pll) and the Python API usable
# on machines without hidapi.
hid = None

def _hid():
    global hid
    if hid is None:
        import os
        if "LBGPSDO_SIMULATE" in os.environ:
            # Simulated clocks for trying and testing without hardware,
            # see lbgpsdo_sim.py.
            import lbgpsdo_sim
            try:
                hid = lbgpsdo_sim.SimulatedHid.from_spec(os.environ["LBGPSDO_SIMULATE"])
            except ValueError as exc:
                raise GPSDODeviceError("Invalid LBGPSDO_SIMULATE. Choose a supported scenario.") from exc
            return hid
        try:
            hid = load_backend()
        except ImportError as exc:
            raise GPSDODeviceError(str(exc)) from exc
    return hid


USB_VENDOR_ID = 0x1dd2

# USB product IDs handled by this tool and the device they belong to.
MODELS = \
{
    0x2210: "GPS Reference Clock (dual output, LBE-1418 family)",
    0x2211: "Mini GPS Reference Clock (single output)",
}

USBIDS = [ ( USB_VENDOR_ID, pid ) for pid in MODELS ]



class GPSDODeviceError(RuntimeError):
    """
    Exception raised when a device cannot be found, opened or accessed.
    """



class GPSDOIdentityError(GPSDODeviceError):
    """The open handle cannot be matched to one clock."""


class GPSDOSettingsChanged(GPSDODeviceError):
    """The device configuration differs from the reviewed baseline."""


def _usable_serial(serial):
    return (isinstance(serial, str) and bool(serial.strip("0")) and len(serial) <= 40 and
            serial.isascii() and serial.isprintable() and not any(c in serial for c in " /\\"))


def _verify_only_clock(clock, backend):
    """Check a clock that no serial identifies before a command.

    The open HID handle ends when its clock is unplugged, so it cannot lead
    to another one. The device list must show nothing the user could have
    meant instead: exactly one clock of this model, at the same path and
    still without a usable serial.
    """
    try:
        clocks = [ d for d in backend.enumerate()
                   if d.get('vendor_id') == USB_VENDOR_ID and d.get('product_id') == clock.pid ]
        opened = clock.device.serial
    except Exception as e:
        raise GPSDOIdentityError("Cannot verify the open clock: %s. Check the clock before retrying." % e) from e
    if (len(clocks) != 1 or clocks[0].get('path') != clock.path.encode() or
            _usable_serial(clocks[0].get('serial_number')) or _usable_serial(opened)):
        raise GPSDOIdentityError("This is not or no longer the only clock of its model without a usable serial. "
                                 "Unplug other clocks of this model and select the clock again.")


def _verify_identity(clock, backend, only_clock = None):
    """Check the selection and the open HID handle before each mutating command.

    A path can be reused. The enumeration can also change between the first
    and last commands in a batch. Never reopen a path to retry a write.

    `only_clock` (default: the attribute of the clock) accepts a clock
    without a usable serial if it is the only one of its model.
    """
    serial = clock.serial
    if not _usable_serial(serial):
        # lbe142x clocks have no such attribute: they always need a serial.
        if not (getattr(clock, 'only_clock', False) if only_clock is None else only_clock):
            hint = ("If it is the only connected clock of its model, --only-clock allows changes."
                    if hasattr(clock, 'only_clock') else "Keep it read-only and check its identity.")
            raise GPSDOIdentityError("Clock has no usable USB serial. " + hint)
        _verify_only_clock(clock, backend)
        return
    try:
        matches = []
        for d in backend.enumerate():
            other = d.get('serial_number')
            if d.get('vendor_id') == USB_VENDOR_ID and isinstance(other, str) and other.casefold() == serial.casefold():
                matches.append(d)
                if len(matches) == 2:
                    break
        opened = clock.device.serial
    except Exception as e:
        raise GPSDOIdentityError("Cannot verify the open clock's USB serial: %s. "
                                 "Check the clock before retrying." % e) from e
    if len(matches) > 1:
        raise GPSDOIdentityError("Duplicate USB serial. A device path cannot disambiguate the clocks for changes.")
    if (not matches or matches[0].get('serial_number') != serial or
            matches[0].get('path') != clock.path.encode() or
            matches[0].get('product_id') != clock.pid or opened != serial):
        raise GPSDOIdentityError("USB clock identity changed. Stop and check the selected clock and its settings.")


def _send_change(clock, backend, data):
    _verify_identity(clock, backend)
    # A failed transfer may already have reached the device. Never replay it.
    try:
        count = clock.device.send_feature_report(bytes(data))
        if not isinstance(count, int) or count < len(data):
            raise OSError("incomplete transfer (%r of %d bytes)" % ( count, len(data) ))
    except Exception as e:
        raise GPSDODeviceError("Sending a command failed: %s. The clock may have changed. "
                               "Read back its settings before retrying." % e) from e


class GPSDONotFound(GPSDODeviceError, ValueError):
    """
    Exception raised when no device or more than one device matches a filter.

    It is also a `ValueError`, which is what earlier versions raised.
    """


class GPSDOAmbiguous(GPSDONotFound):
    """More than one device matches a filter."""



class GPSDOTimeout(GPSDODeviceError):
    """
    Exception raised when the device didn't send a report in time.
    """



class GPSDONoReceiverData(GPSDODeviceError):
    """
    Exception raised when the GPS receiver is to be asked on a clock that
    cannot pass receiver data on (see `GPSDODevice.receiver_data()`).
    """



class GPSDOConfigurationException(Exception):
    """
    Exception raised for invalid GPSDO configurations.

    The exception contains a dictionary of invalid settings. The keyword
    specifiyes the parameter and it's value is a verbose error message.
    """

    def errortext(self):
        result = ""
        for attr, msg in self.args[0].items():
            result += "%-7s %s\n" % ( attr + ":", msg )
        return result



def firmware_version(release):
    """
    Firmware version from the USB release number (bcdDevice).

    The field is binary coded decimal, as the USB specification defines it
    and `lsusb` shows it: 0x0117 is version 1.17, the number the vendor
    uses. Values that are not valid BCD are shown as two decimal numbers.
    """

    if all(c in "0123456789" for c in "%04x" % release):
        return "%x.%02x" % ( release >> 8, release & 0xff )
    return "%d.%d" % ( release >> 8, release & 0xff )


def _to_fraction(value, name = 'value'):
    """
    Convert a frequency given as int, float, Fraction or string to a Fraction.

    Strings may be integers, decimals, exponents ("10e6") or fractions
    ("1000000/3"). Floats are converted through their shortest decimal
    representation, so 10.7e6 becomes exactly 10700000.
    """

    try:
        if isinstance(value, Fraction):
            return value
        if isinstance(value, float):
            return Fraction(repr(value))
        if isinstance(value, str):
            return Fraction(value.strip())
        return Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError):
        raise GPSDOConfigurationException({ name: "Invalid frequency %r." % ( value, ) })


def _access_denied(path):
    """
    Whether the permissions of a device node forbid opening it.

    Only for systems with device nodes: os.access() says no for every HID
    path of Windows, also for a clock that can be opened.
    """

    import os
    return sys.platform != "win32" and os.path.exists(path) and not os.access(path, os.R_OK | os.W_OK)


def _open_error_text(path, error):
    """
    Explain why a device node could not be opened.
    """

    text = "Cannot open %s: %s." % ( path, error )
    if _access_denied(path):
        text += (" You have no read/write permission on it. Check the node's "
                 "group and udev policy. SDR box uses plugdev. On a standalone "
                 "host see 99-lbgpsdo.rules. Run 'lbgpsdo doctor' for a full check.")
    else:
        text += " Run 'lbgpsdo doctor' for a full check."
    return text


def _fraction_json(value):
    """
    JSON representation of an exact value: { 'value': float, 'exact': "n/d" }.
    """

    if value is None:
        return None
    return { 'value': float(value), 'exact': "%d/%d" % ( value.numerator, value.denominator ) }



class GPSDO(object):
    """
    Virtual GPSDO device independent from a real device.

    Used for clock calculations.
    """

    OUTPUT1 = 0x01
    OUTPUT2 = 0x02

    LEVEL_VALUE_8MA  = 0
    LEVEL_VALUE_16MA = 1
    LEVEL_VALUE_24MA = 2
    LEVEL_VALUE_32MA = 3

    LEVEL_DISPLAY = \
    {
        0:  "8 mA",
        1: "16 mA",
        2: "24 mA",
        3: "32 mA",
    }

    LEVEL_VALUE = \
    {
         8: LEVEL_VALUE_8MA,
        16: LEVEL_VALUE_16MA,
        24: LEVEL_VALUE_24MA,
        32: LEVEL_VALUE_32MA,
    }


    #    8 kHz .. 710 MHz according to table 26 in Si53xx family reference manual
    #    2 kHz .. 710 MHz according to table 3 in Si5328 datasheet
    # 0.25 Hz  ..  10 MHz according to u-blox MAX-M8Q datasheet
    #   10 kHz ..  16 MHz by trial (lower limit set by f3)
    LIMIT_FIN_MIN =    10000
    LIMIT_FIN_MAX = 16000000

    #  2 kHz .. 2 MHz according to table 26 in Si53xx family reference manual
    # 10 kHz .. 2 MHz by trial
    LIMIT_F3_MIN =   10000
    LIMIT_F3_MAX = 2000000

    # according to table 26 in Si53xx family reference manual
    LIMIT_FOSC_MIN = 4850000000
    LIMIT_FOSC_MAX = 5670000000

    # Leo Bodnar's own setting for 10 MHz (fin 97600 Hz, N2 = 10 * 6250,
    # N1_HS 5, NC1_LS 122) runs the oscillator above that range. Clocks can have
    # it after a firmware flash and lock with it, so this one frequency is
    # no fault. `solve()` never picks it.
    FACTORY_FOSC = 6100000000


    @classmethod
    def oscillator_ok(cls, fosc):
        """Whether a clock may run its oscillator at `fosc` Hz."""

        return cls.LIMIT_FOSC_MIN <= fosc <= cls.LIMIT_FOSC_MAX or fosc == cls.FACTORY_FOSC


    #
    # Output frequency range is not defined consistently.
    #
    #   8 kHz .. 808.0 MHz according to table 3 in Si5328 datasheet (model C, non CMOS output)
    #   8 kHz .. 212.5 MHz according to table 3 in Si5328 datasheet (CMOS output)
    #   2 kHz .. 808.0 MHz according to table 26 in Si53xx family reference manual
    # 450 Hz  .. 800.0 MHz according to Leo Bodnar datasheet
    #
    # We choose 450 Hz .. 808 MHz.
    #
    LIMIT_FOUT_MIN =       450
    LIMIT_FOUT_MAX = 808000000


    _CONFIG_CHECKS = \
    [
        ( 'fin',    "GPS reference frequency",     LIMIT_FIN_MIN, LIMIT_FIN_MAX, 0, "in the range of 10 kHz to 16 MHz" ),
        ( 'n3',     "Input divider N3",                        1,         2**19, 0, "in the range of 1 to 524288"      ),
        ( 'n2_hs',  "Feedback divider N2_HS",                  4,            11, 0, "in the range of 4 to 11"          ),
        ( 'n2_ls',  "Feedback divider N2_LS",                  2,         2**20, 2, "in the range of 2 to 1048576"     ),
        ( 'n1_hs',  "Output common divider N1_HS",             4,            11, 0, "in the range of 4 to 11"          ),
        ( 'nc1_ls', "Output 1 divider NC1_LS",                 1,         2**20, 1, "in the range of 1 to 1048576"     ),
        ( 'nc2_ls', "Output 2 divider NC2_LS",                 1,         2**20, 1, "in the range of 1 to 1048576"     ),
        ( 'skew',   "SKEW",                                    0,           255, 0, "in the range of 0 to 255"         ),
        ( 'bw',     "BWSEL",                                   0,            15, 0, "in the range of 0 to 15"          ),
    ]

    _FREQ_CHECKS = \
    [
        ( 'f3',    "Phase detector frequency", LIMIT_F3_MIN,   LIMIT_F3_MAX,   "must be in the range of 10 kHz to 2 MHz"      ),
        ( 'fosc',  "Oscillator frequency",     LIMIT_FOSC_MIN, LIMIT_FOSC_MAX, "must be in the range of 4.85 GHz to 5.67 GHz" ),
        ( 'fout1', "Output 1 frequency",       LIMIT_FOUT_MIN, LIMIT_FOUT_MAX, "must be in the range of 450 Hz to 808 MHz"    ),
        ( 'fout2', "Output 2 frequency",       LIMIT_FOUT_MIN, LIMIT_FOUT_MAX, "must be in the range of 450 Hz to 808 MHz"    ),
    ]


    def __init__(self, *args, **kwargs):
        self.out1   = False
        self.out2   = False
        self.level  = 0
        self.fin    = None
        self.n3     = None
        self.n2_hs  = None
        self.n2_ls  = None
        self.n1_hs  = None
        self.nc1_ls = None
        self.nc2_ls = None
        self.skew   = 0
        self.bw     = 15


    def update(self, *args, **kwargs):
        """
        Update the configuration.

        Specifiy the parameter by keyword argument. The following arguments are
        defined.

        :param out1: Enable output 1.
        :type out1: bool
        :param out2: Enable output 2.
        :type out2: bool
        :param level: Drive level for both outputs.
        :param fin: GPS reference frequency.
        :type fin: int
        :param n3: Input divider factor N3.
        :type n3: int
        :param n2_hs: Feedback high speed divider factor N2_HS.
        :type n2_hs: int
        :param n2_ls: Feedback low speed divider factor N2_LS.
        :type n2_ls: int
        :param n1_hs: Output common divider factor N1_HS.
        :type n1_hs: int
        :param nc1_ls: Output 1 divider factor NC1_LS.
        :type nc1_ls: int
        :param nc2_ls: Output 2 divider factor NC2_LS.
        :type nc2_ls: int
        :param skew: Output 2 divider clock skew.
        :type skew: int
        :param bw: Loop bandwith mode.
        :type bw: int

        :raises: :class:`GPSDOConfigurationException`: Invalid configuration
        """

        out1  = kwargs.pop('out1',  None)
        out2  = kwargs.pop('out2',  None)
        level = kwargs.pop('level', None)

        errdict = {}

        # Check the arguments first.
        for attr, name, vmin, vmax, even, msg in self._CONFIG_CHECKS:
            if attr not in kwargs:
                continue

            value = kwargs[attr]
            if value is None:
                continue

            if not isinstance(value, int):
                errdict[attr] = "%s must be an integer." % name
                continue

            if (vmin is not None and value < vmin) or \
               (vmax is not None and value > vmax):
                errdict[attr] = "%s must be %s." % ( name, msg )
                continue

            # even == 1: value must be 1 or even, even == 2: value must be even
            if even and (value % 2):
                if even == 1:
                    if value != 1:
                        errdict[attr] = "%s must be 1 or even." % name
                else:
                    errdict[attr] = "%s must be even." % name
                continue

        if level is not None and (level < 0 or level > 3):
            errdict['level'] = "Invalid drive level."

        if errdict:
            raise GPSDOConfigurationException(errdict)

        # Update the PLL settings.
        for attr, name, vmin, vmax, even, msg in self._CONFIG_CHECKS:
            value = kwargs.pop(attr, None)
            if value is None:
                continue
            setattr(self, attr, value)

        if out1 is not None:
            self.out1 = bool(out1)
        if out2 is not None:
            self.out2 = bool(out2)
        if level is not None:
            self.level = level


    def asdict(self, ignore_freq_limits = False):
        """
        Returns the configuration as a dictionary.

        The returned dict can by use a argument for `update()` method to
        restore the settings.

        The method raises an exception if the configuration is invalid. If
        `ignore_freq_limits` is `True`, no error is raised if an intermediate
        frequency exceeds the limits specified in the datasheet.

        :param ignore_freq_limits: Ignore frequency limits defined in the datasheet.
        :type ignore_freq_limits: bool

        :raises: :class:`GPSDOConfigurationException`: Invalid configuration

        :returns: Configuration
        :rtype: dict
        """

        freq, errdict, errflag = self.freqplan(ignore_freq_limits = ignore_freq_limits)
        if errflag:
            raise GPSDOConfigurationException({ a: v for a, v in errdict.items() if v is not None })

        configdict = \
            {
                'out1':   self.out1,
                'out2':   self.out2,
                'level':  self.level,
                'fin':    self.fin,
                'n3':     self.n3,
                'n2_hs':  self.n2_hs,
                'n2_ls':  self.n2_ls,
                'n1_hs':  self.n1_hs,
                'nc1_ls': self.nc1_ls,
                'nc2_ls': self.nc2_ls,
                'skew':   self.skew,
                'bw':     self.bw,
            }

        return configdict


    def freqplan(self, modify = False, ignore_freq_limits = False):
        """
        Returns the frequency plan.

        Returns a dictionary containing the output and intermediate frequencies
        for the current settings as well as phase relation between output 1 and
        output 2. If a value cannot be computed its entry is `None`.

        Furthermore informations about configuration errors are returned
        through a dict. The keyword of the dict specifies the parameter wheres
        the value is an verbose error message. The dict contains an entry for
        every element of the frequency plan. If there is no error, its value
        is `None`. The method doesn't raise an exception for invalid
        configurations.

        The last element of the returned tuple is an error flag. It is true if
        the frequency plan is invalid.

        If `modify` is `True`, the method will set unused output dividers
        to reasonable default values if they are undefined.

        :param modify: Enable output 1.
        :type modify: bool

        If `ignore_freq_limits` is `True`, no error is raised if an
        intermediate frequency exceeds the limits specified in the datasheet.

        :param ignore_freq_limits: Ignore frequency limits defined in the datasheet.
        :type ignore_freq_limits: bool

        :raises: :class:`GPSDOConfigurationException`: Invalid configuration

        :returns: Frequency plan and error information
        :rtype: ( dict, dict, bool )
        """

        if modify:
            # Use other channels divider if the channel is disabled, to prevent
            # bogus errors
            if not self.out1 and self.nc1_ls is None and self.out2:
                self.nc1_ls = self.nc2_ls
            if not self.out2 and self.nc2_ls is None and self.out1:
                self.nc2_ls = self.nc1_ls

            # Use a divider value which is safe under any circumstances if no
            # value is specified and both channels are disabled.
            if not self.out1 and not self.out2:
                if self.nc1_ls is None:
                    self.nc1_ls = 5670
                if self.nc2_ls is None:
                    self.nc2_ls = 5670

        errdict = {}

        # Check for undefined settings.
        for attr, name, lmin, lmax, even, msg in self._CONFIG_CHECKS:
            errdict[attr] = ("%s undefined." % name) if getattr(self, attr, None) is None else None

        # Compute frequency plan.
        f3            = None if self.fin    is None or self.n3    is None                        else Fraction(self.fin, self.n3)
        fosc          = None if f3          is None or self.n2_hs is None or self.n2_ls  is None else f3 * self.n2_hs * self.n2_ls
        fout1         = None if fosc        is None or self.n1_hs is None or self.nc1_ls is None else fosc / (self.n1_hs * self.nc1_ls)
        fout2         = None if fosc        is None or self.n1_hs is None or self.nc2_ls is None else fosc / (self.n1_hs * self.nc2_ls)
        phase         = None if fosc        is None or self.n1_hs is None or self.skew   is None else self.skew * self.n1_hs / fosc
        phaseres      = None if fosc        is None or self.n1_hs is None                        else self.n1_hs / fosc
        phaseangle    = None if self.nc2_ls is None or self.skew  is None                        else Fraction(self.skew % self.nc2_ls, self.nc2_ls)
        phaseangleres = None if self.nc2_ls is None                                              else Fraction(1, self.nc2_ls) 

        freq = \
        {
            'f3':            f3,
            'fosc':          fosc,
            'fout1':         fout1,
            'fout2':         fout2,
            'phaseres':      phaseres,
            'phase':         phase,
            'phaseangle':    phaseangle,
            'phaseangleres': phaseangleres,
        }

        # Check allowed frequency ranges.
        for attr, name, lmin, lmax, msg in self._FREQ_CHECKS:
            value = freq[attr]
            if value is None:
                errdict[attr] = "%s undefined." % name
            elif ignore_freq_limits or ( attr == 'fosc' and self.oscillator_ok(value) ):
                errdict[attr] = None
            elif value < lmin or value > lmax:
                errdict[attr] = "%s is %s, but %s." % ( name, " ".join(self._format_freq(value).split()), msg )
            else:
                errdict[attr] = None

        # Check skew.
        if self.skew is not None and self.nc2_ls is not None:
            # GPSDO produces wrong signals for SKEW = NC2_LS - 1, so we limit to NC2_LS - 2.
            skewmax = max(self.nc2_ls - 2, 0)
            if self.skew > skewmax:
                errdict['skew'] = "SKEW must be in the range of 0 to %d (= NC2_LS - 2)" % skewmax
        if 'skew' not in errdict:
            errdict['skew'] = None

        return freq, errdict, any([ v is not None for v in errdict.values() ])


    def plan_notes(self, freq):
        """
        Explain unusual values of a frequency plan that are no errors.

        :param freq: Frequency plan from `freqplan()`
        :returns: Dictionary of messages, with the keys of the error dictionary
        """

        if freq['fosc'] != self.FACTORY_FOSC:
            return {}
        return { 'fosc': "6.1 GHz is Leo Bodnar's factory setting for 10 MHz. The manual of the PLL chip "
                         "specifies 4.85 to 5.67 GHz, so rely on the PLL lock indicator." }


    def _scale_freq(self, value):
        if value is None:
            return None, None

        for u in [ "Hz", "kHz", "MHz", "GHz" ]:
            if value < 1000:
                return value, u
            value /= 1000

        return value, "GHz"


    def _scale_duration(self, value):
        if value is None:
            return None, None

        v = value
        for u in [ "s", "ms", "µs", "ns", "ps" ]:
            if math.fabs(v) >= 1:
                return v, u
            v *= 1000

        return value, "s"


    def _format_freq(self, value):
        valuenum, valueunit = self._scale_freq(value)

        if valuenum is None:
            return None
        else:
            return "%7.3f %-3s" % ( valuenum, valueunit )


    def _format_duration(self, value):
        valuenum, valueunit = self._scale_duration(value)

        if valuenum is None:
            return None
        else:
            return "%7.3f %-2s" % ( valuenum, valueunit )


    def _format_phaseangle(self, value):
        if value is None:
            return None
        else:
            return "%7.3f °" % (value * 360)


    def _format_scaler_line(self, value, name, text):
        return "%-6s = %7s  %s\n" % \
            (
                name,
                ("%d" % value) if value is not None else "---",
                text,
            )


    def _format_freq_line(self, value, err, name, text, fraction):
        if value is not None:
            valuefloat = "%10.0f Hz" % value
            valuefrac  = ("%10d/%4d Hz" % ( value.numerator, value.denominator )) if fraction else ""
            valueexact = value.denominator == 1
        else:
            valuefloat = "---"
            valuefrac  = "---" if fraction else ""
            valueexact = True

        return "%-6s = %18s %s %13s  %2s %s\n" % \
            (
                name,
                valuefrac,
                ("=" if valueexact else "≈") if fraction else " ",
                valuefloat,
                "!!" if err is not None else "",
                text,
            )


    def _format_phase_line(self, phase, phaseangle, phaseres, phaseangleres):
        phase, phaseunit = self._scale_duration(phase)
        if phase is not None:
            phasefloat = "%10.3f %-2s" % ( phase, phaseunit )
            phasefrac  = "%10d/%4d %-2s" % ( phase.numerator, phase.denominator, phaseunit )
        else:
            phasefloat = "---"
            phasefrac  = "---"

        if phaseangle is not None:
            value = phaseangle * 360
            phaseanglefloat = "%7.3f ° " % ( value )
            phaseanglefrac  = "%10d/%4d ° " % ( value.numerator, value.denominator )
        else:
            phaseanglefloat = "---"
            phaseanglefrac  = "---"

        phaseres, phaseresunit = self._scale_duration(phaseres)
        if phaseres is not None:
            phaseresfloat = "%10.3f %-2s" % ( phaseres, phaseresunit )
            phaseresfrac  = "%10d/%4d %-2s" % ( phaseres.numerator, phaseres.denominator, phaseresunit )
        else:
            phaseresfloat = "---"
            phaseresfrac  = "---"

        if phaseangleres is not None:
            value = phaseangleres * 360
            phaseangleresfloat = "%7.3f ° " % ( value )
            phaseangleresfrac  = "%10d/%4d ° " % ( value.numerator, value.denominator )
        else:
            phaseangleresfloat = "---"
            phaseangleresfrac  = "---"

        result = ""
        result += "phase  = %18s = %13s     Phase offset output 1 --> 2\n" % \
            (
                phasefrac,
                phasefloat,
            )
        result += "       = %18s = %13s     Phase angle w.r.t output 2\n" % \
            (
                phaseanglefrac,
                phaseanglefloat,
            )
        result += "pres   = %18s = %13s     Phase offset resolution\n" % \
            (
                phaseresfrac,
                phaseresfloat,
            )
        result += "       = %18s = %13s\n" % \
            (
                phaseangleresfrac,
                phaseangleresfloat,
            )

        return result


    def infotext(self, show_freq = True, *args, **kwargs):
        """
        Returns current configuration as formatted text.

        The method returns a summary of the current configuration, frequency
        plan and configuration errors as a formatted text block.

        :param show_freq: If `False`, an empty string will be returned
        :type show_freq: bool

        :returns: Configuration
        :rtype: str
        """

        if not show_freq:
            return ""

        freq, errdict, errflag = self.freqplan()

        result = ""

        result += "Output settings\n"
        result += "---------------\n"
        result += "Output 1:    %11s\n" % ((self._format_freq(freq['fout1']) or "---    ") if self.out1 else "")
        result += "Output 2:    %11s\n" % ((self._format_freq(freq['fout2']) or "---    ") if self.out2 else "")
        result += "Phase:       %9s  \n" % ((self._format_phaseangle(freq['phaseangle']) or "---   ") if self.out1 and self.out2 else "")
        result += "Drive level: %10s \n" % self.LEVEL_DISPLAY[self.level]
        result += "\n"

        result += "PLL settings\n"
        result += "------------\n"
        result += self._format_scaler_line(self.n3,     "N3",     "Input divider factor")
        result += self._format_scaler_line(self.n2_hs,  "N2_HS",  "Feedback divider factor")
        result += self._format_scaler_line(self.n2_ls,  "N2_LS",  "")
        result += self._format_scaler_line(self.n1_hs,  "N1_HS",  "Output common divider factor")
        result += self._format_scaler_line(self.nc1_ls, "NC1_LS", "Output 1 divider factor")
        result += self._format_scaler_line(self.nc2_ls, "NC2_LS", "Output 2 divider factor")
        result += "SKEW   =    %+4d  Clock skew\n"         % self.skew
        result += "BWSEL  =     %3d  Loop bandwith code\n" % self.bw
        result += "\n"

        result += "Frequency plan\n"
        result += "--------------\n"
        result += self._format_freq_line(self.fin,      errdict['fin'],   "fin",   "GPS reference frequency",  fraction = False)
        result += self._format_freq_line(freq['f3'],    errdict['f3'],    "f3",    "Phase detector frequency", fraction = True)
        result += self._format_freq_line(freq['fosc'],  errdict['fosc'],  "fosc",  "Oscillator frequency",     fraction = True)
        result += self._format_freq_line(freq['fout1'], errdict['fout1'], "fout1", "Output 1 frequency",       fraction = True)
        result += self._format_freq_line(freq['fout2'], errdict['fout2'], "fout2", "Output 2 frequency",       fraction = True)
        result += self._format_phase_line(freq['phase'], freq['phaseangle'], freq['phaseres'], freq['phaseangleres'])

        if errflag:
            result += "\n"
            result += "Errors\n"
            result += "------\n"
            for attr, msg in errdict.items():
                if msg is not None:
                    result += "%-7s %s\n" % ( attr + ":", msg )

        notes = self.plan_notes(freq)
        if notes:
            result += "\n"
            result += "Notes\n"
            result += "-----\n"
            for attr, msg in notes.items():
                result += "%-7s %s\n" % ( attr + ":", msg )

        return result


    # Reference frequencies tried by `compute()` when none is given. The
    # u-blox timepulse is derived from a 48 MHz clock, so integer fractions of
    # 48 MHz come out without timepulse jitter. The list stays at or below the
    # 10 MHz the MAX-M8Q datasheet specifies.
    COMPUTE_FIN_CANDIDATES = [ 9600000, 8000000, 6000000, 4800000, 4000000, 3000000, 2400000, 2000000, 1600000, 1200000, 1000000 ]

    # Upper bound of divider candidates examined by `compute()` per reference
    # frequency. Keeps odd target frequencies from searching for minutes.
    COMPUTE_MAX_CANDIDATES = 200000


    @classmethod
    def solve(cls, fout1, fout2 = None, fin = None, max_candidates = None):
        """
        Compute PLL divider settings for the requested output frequencies.

        The search enumerates the output dividers N1_HS and NC1_LS which put
        the oscillator frequency fosc into its allowed range, derives NC2_LS
        for the second output and then picks N3, N2_HS and N2_LS so that
        fosc = fin * N2_HS * N2_LS / N3 holds exactly. Among all exact
        solutions the one with the highest phase detector frequency f3 is
        chosen, as a higher f3 gives a lower PLL phase noise.

        :param fout1: Output 1 frequency in Hz (int, Fraction or str like "1e7" or "1000000/3").
        :param fout2: Output 2 frequency in Hz. If `None`, output 2 gets the
                      same divider as output 1.
        :param fin: GPS reference frequency in Hz, or a list of candidates.
                    If `None`, `COMPUTE_FIN_CANDIDATES` are tried.
        :param max_candidates: Search budget per reference frequency.

        :raises: :class:`GPSDOConfigurationException`: No exact solution found.

        :returns: Settings suitable for `update()` (keys fin, n3, n2_hs,
                  n2_ls, n1_hs, nc1_ls, nc2_ls).
        :rtype: dict
        """

        fout1 = _to_fraction(fout1, 'fout1')
        fout2 = None if fout2 is None else _to_fraction(fout2, 'fout2')
        if max_candidates is None:
            max_candidates = cls.COMPUTE_MAX_CANDIDATES

        errdict = {}
        for attr, value in ( ( 'fout1', fout1 ), ( 'fout2', fout2 ) ):
            if value is not None and not (cls.LIMIT_FOUT_MIN <= value <= cls.LIMIT_FOUT_MAX):
                errdict[attr] = "%s must be in the range of 450 Hz to 808 MHz." % attr
        if errdict:
            raise GPSDOConfigurationException(errdict)

        if fin is None:
            fins = list(cls.COMPUTE_FIN_CANDIDATES)
        elif isinstance(fin, (list, tuple)):
            fins = list(fin)
        else:
            fins = [ fin ]

        best = None
        for f in fins:
            if not isinstance(f, int) or not (cls.LIMIT_FIN_MIN <= f <= cls.LIMIT_FIN_MAX):
                raise GPSDOConfigurationException({ 'fin': "GPS reference frequency must be an integer in the range of 10 kHz to 16 MHz." })
            candidate = cls._solve_fin(fout1, fout2, f, max_candidates)
            if candidate is None:
                continue
            # Prefer the highest f3. On a tie keep the earlier reference
            # frequency, so the caller's order expresses a preference.
            if best is None or candidate[0] > best[0]:
                best = candidate

        # Fallback when no jitter-free reference works: use a reference
        # frequency which divides the requested output frequencies. The PLL
        # still locks exactly, but the GPS timepulse may carry some jitter
        # which the PLL loop filter has to clean up.
        if best is None and fin is None:
            for f in cls._divisor_fins(fout1, fout2):
                candidate = cls._solve_fin(fout1, fout2, f, max_candidates)
                if candidate is not None and (best is None or candidate[0] > best[0]):
                    best = candidate

        if best is None:
            raise GPSDOConfigurationException({ 'fout1': "No exact divider settings found for the requested frequencies." })

        # Independent check of the result with the normal validation code,
        # so a solver bug can never hand out an inexact or invalid plan.
        check = GPSDO()
        check.update(out1 = True, out2 = True, **best[1])
        freq, errdict, errflag = check.freqplan()
        if errflag or freq['fout1'] != fout1 or freq['fout2'] != (fout2 if fout2 is not None else fout1):
            raise AssertionError("compute produced an invalid plan %r: %r" % ( best[1], errdict ))

        return best[1]


    @classmethod
    def _divisor_fins(cls, fout1, fout2, limit = 12):
        # Integer divisors of gcd(fout1, fout2) usable as reference frequency,
        # largest first, at most `limit` of them.
        values = [ v for v in ( fout1, fout2 ) if v is not None ]
        if any(v.denominator != 1 for v in values):
            return []
        g = 0
        for v in values:
            g = math.gcd(g, v.numerator)

        divisors = set()
        i = 1
        while i * i <= g:
            if g % i == 0:
                divisors.add(i)
                divisors.add(g // i)
            i += 1

        fmax = min(cls.LIMIT_FIN_MAX, 10000000)
        fins = sorted(( d for d in divisors if cls.LIMIT_FIN_MIN <= d <= fmax ), reverse = True)
        return fins[:limit]


    @classmethod
    def _solve_fin(cls, fout1, fout2, fin, max_candidates):
        f3_cap = min(Fraction(cls.LIMIT_F3_MAX), Fraction(fin))
        best = None
        examined = 0

        # Output 2 divider must be an integer: NC2_LS = NC1_LS * fout1 / fout2.
        ratio = Fraction(1) if fout2 is None else fout1 / fout2

        for n1_hs in range(11, 3, -1):
            lo = math.ceil(cls.LIMIT_FOSC_MIN / (fout1 * n1_hs))
            hi = math.floor(cls.LIMIT_FOSC_MAX / (fout1 * n1_hs))
            lo = max(lo, 1)
            hi = min(hi, 2**20)

            for nc1_ls in range(lo, hi + 1):
                if nc1_ls != 1 and nc1_ls % 2:
                    continue
                nc2 = nc1_ls * ratio
                if nc2.denominator != 1:
                    continue
                nc2_ls = nc2.numerator
                if not (nc2_ls == 1 or (nc2_ls % 2 == 0 and 2 <= nc2_ls <= 2**20)):
                    continue

                examined += 1
                if examined > max_candidates:
                    return best

                fosc = fout1 * n1_hs * nc1_ls
                found = cls._solve_feedback(fosc, fin)
                if found is None:
                    continue

                f3, n3, n2_hs, n2_ls = found
                if best is None or f3 > best[0]:
                    best = ( f3,
                        {
                            'fin':    fin,
                            'n3':     n3,
                            'n2_hs':  n2_hs,
                            'n2_ls':  n2_ls,
                            'n1_hs':  n1_hs,
                            'nc1_ls': nc1_ls,
                            'nc2_ls': nc2_ls,
                        })
                    if f3 >= f3_cap:
                        return best

        return best


    @classmethod
    def _solve_feedback(cls, fosc, fin):
        # fosc / fin = N2_HS * N2_LS / N3 = p / q in lowest terms, so
        # N3 = k * q and N2_HS * N2_LS = k * p for some integer k >= 1.
        r = fosc / fin
        if r.numerator <= 0:
            return None
        p, q = r.numerator, r.denominator

        # f3 = fin / N3 must be at most LIMIT_F3_MAX: N3 >= fin / LIMIT_F3_MAX.
        kmin = max(1, math.ceil(Fraction(fin, cls.LIMIT_F3_MAX) / q))
        kmax = math.floor(Fraction(fin, cls.LIMIT_F3_MIN) / q)
        kmax = min(kmax, (2**19) // q, (11 * 2**20) // p)

        for k in range(kmin, kmax + 1):
            n2 = k * p
            for n2_hs in range(11, 3, -1):
                if n2 % n2_hs:
                    continue
                n2_ls = n2 // n2_hs
                if n2_ls % 2 == 0 and 2 <= n2_ls <= 2**20:
                    return ( Fraction(fin, k * q), k * q, n2_hs, n2_ls )

        return None


    def compute(self, fout1, fout2 = None, fin = None, **kwargs):
        """
        Compute and apply divider settings for the requested frequencies.

        See `solve()` for the parameters. The output enable flags, drive
        level, skew and loop bandwidth are left unchanged.

        :returns: The applied settings.
        :rtype: dict
        """

        result = self.solve(fout1, fout2, fin, **kwargs)
        self.update(**result)
        return result


    def plan(self):
        """
        Returns configuration, frequency plan and errors as plain data.

        Frequencies are given in Hz as float, exact values as a "num/den"
        string. The result can be serialised with `json.dumps()`.

        :returns: Configuration and frequency plan
        :rtype: dict
        """

        freq, errdict, errflag = self.freqplan()

        return \
        {
            'config':
            {
                'out1':     self.out1,
                'out2':     self.out2,
                'level':    self.level,
                'level_ma': ( self.level + 1 ) * 8 if self.level is not None else None,
                'fin':      self.fin,
                'n3':       self.n3,
                'n2_hs':    self.n2_hs,
                'n2_ls':    self.n2_ls,
                'n1_hs':    self.n1_hs,
                'nc1_ls':   self.nc1_ls,
                'nc2_ls':   self.nc2_ls,
                'skew':     self.skew,
                'bw':       self.bw,
            },
            'freq':   { k: _fraction_json(v) for k, v in freq.items() },
            'errors': { k: v for k, v in errdict.items() if v is not None },
            'notes':  self.plan_notes(freq),
            'valid':  not errflag,
        }


    def plltext(self):
        """
        Returns a PLL diagram.

        The method returns a formatted text block of the PLL diagram together
        with the frequency constraints. The return value is independent of the
        current configuration.

        :returns: PLL diagram
        :rtype: str
        """

        formula = \
        {
            'f3':    "fin / N3",
            'fosc':  "fin * (N2_LS * N2_HS) / N3",
            'fout1': "fosc / (N1_HS * NC1_LS)",
            'fout2': "fosc / (N1_HS * NC2_LS)",
        }

        result  = ""
        result += "  fin          f3   +-------+                                       fout1  \n"
        result += "------> ÷ N3 -----> |       |   fosc                 +-> ÷ NC1_LS -------->\n"
        result += "                    |  PLL  | --------+--> ÷ N1_HS --|                     \n"
        result += "          +-------> |       |         |              +-> ÷ NC2_LS -------->\n"
        result += "          |         +-------+         |                             fout2  \n"
        result += "          |                           |                                    \n"
        result += "          +-- ÷ N2_LS <--- ÷ N2_HS <--+                                    \n"
        result += "\n"

        flist = []
        flist.extend([ ( f[0], f[2], f[3] ) for f in self._CONFIG_CHECKS if f[0] == 'fin' ])
        flist.extend([ ( f[0], f[2], f[3] ) for f in self._FREQ_CHECKS                    ])
        for name, fmin, fmax in flist:
            result += "%-5s = %-30s %s %s ... %s\n" % \
                (
                    name,
                    formula[name] if name in formula else "",
                    "=" if name in formula else " ",
                    self._format_freq(fmin),
                    self._format_freq(fmax),
                )

        return result



class UBXParser(object):
    """
    Incremental parser for the u-blox UBX byte stream.

    Feed raw bytes with `feed()`. Complete messages with a valid checksum
    are decoded and returned. NAV-PVT, NAV-SAT, NAV-CLOCK and MON-VER are
    decoded into dictionaries, all other messages are returned with their
    raw payload. Garbage and padding bytes between messages are skipped.
    """

    SYNC = b"\xb5\x62"
    MAX_PAYLOAD = 1024

    GNSS_NAMES = { 0: "GPS", 1: "SBAS", 2: "Galileo", 3: "BeiDou", 4: "IMES", 5: "QZSS", 6: "GLONASS", 7: "NavIC" }
    FIX_NAMES  = { 0: "no fix", 1: "dead reckoning", 2: "2D", 3: "3D", 4: "GNSS + dead reckoning", 5: "time only" }

    def __init__(self):
        self.buffer = bytearray()
        self.stats = { 'messages': 0, 'checksum_errors': 0, 'skipped_bytes': 0 }


    @staticmethod
    def checksum(data):
        """
        Fletcher-8 checksum over class, id, length and payload.
        """

        a = b = 0
        for c in data:
            a = (a + c) & 0xff
            b = (b + a) & 0xff
        return bytes([ a, b ])


    @classmethod
    def frame(cls, msg_class, msg_id, payload = b""):
        """
        Build a complete UBX message including sync bytes and checksum.
        """

        body = struct.pack("<BBH", msg_class, msg_id, len(payload)) + bytes(payload)
        return cls.SYNC + body + cls.checksum(body)


    def feed(self, data):
        """
        Append bytes and return the list of decoded messages.
        """

        self.buffer.extend(data)
        messages = []
        buf = self.buffer

        while True:
            start = buf.find(self.SYNC)
            if start < 0:
                # Keep a trailing 0xb5, it might be the start of a sync.
                keep = 1 if buf[-1:] == b"\xb5" else 0
                self.stats['skipped_bytes'] += len(buf) - keep
                del buf[:len(buf) - keep]
                break
            if start:
                self.stats['skipped_bytes'] += start
                del buf[:start]
            if len(buf) < 6:
                break
            length = struct.unpack("<H", buf[4:6])[0]
            if length > self.MAX_PAYLOAD:
                self.stats['skipped_bytes'] += 1
                del buf[:1]
                continue
            total = 8 + length
            if len(buf) < total:
                break
            if self.checksum(buf[2:6 + length]) != bytes(buf[6 + length:total]):
                self.stats['checksum_errors'] += 1
                del buf[:1]
                continue
            messages.append(self.decode(buf[2], buf[3], bytes(buf[6:6 + length])))
            self.stats['messages'] += 1
            del buf[:total]

        return messages


    @staticmethod
    def _svinfo_gnss(svid):
        for first, last, name in (( 1, 32, "GPS" ), ( 65, 96, "GLONASS" ), ( 120, 158, "SBAS" ), ( 193, 197, "QZSS" )):
            if first <= svid <= last:
                return name
        return "GLONASS" if svid == 255 else str(svid)


    @classmethod
    def decode(cls, msg_class, msg_id, payload):
        """
        Decode a single UBX message payload into a dictionary.
        """

        # 84 bytes on a u-blox 7, 92 since the M8. The fields used are the same.
        if msg_class == 0x01 and msg_id == 0x07 and len(payload) >= 84:
            ( itow, year, month, day, hour, minute, second, valid, tacc, nano,
              fixtype, flags, flags2, numsv, lon, lat, height, hmsl, hacc, vacc ) = \
                struct.unpack("<IHBBBBBBIiBBBBiiiiII", payload[0:48])
            pdop = struct.unpack("<H", payload[76:78])[0] * 0.01
            return \
            {
                'type':       "NAV-PVT",
                'itow_ms':    itow,
                'utc':        "%04d-%02d-%02dT%02d:%02d:%02dZ" % ( year, month, day, hour, minute, second ),
                'utc_valid':  bool(valid & 0x03 == 0x03),
                'time_acc_ns': tacc,
                'fix_type':   fixtype,
                'fix':        cls.FIX_NAMES.get(fixtype, "unknown"),
                'fix_ok':     bool(flags & 0x01),
                'num_sv':     numsv,
                'lat':        lat * 1e-7,
                'lon':        lon * 1e-7,
                'height_m':   height / 1000,
                'alt_msl_m':  hmsl / 1000,
                'h_acc_m':    hacc / 1000,
                'v_acc_m':    vacc / 1000,
                'pdop':       round(pdop, 2),
            }

        if msg_class == 0x01 and msg_id == 0x35 and len(payload) >= 8:
            num = payload[5]
            sats = []
            for i in range(num):
                o = 8 + 12 * i
                if o + 12 > len(payload):
                    break
                gnss, svid, cno, elev, azim, prres, flags = struct.unpack("<BBBbhhI", payload[o:o + 12])
                sats.append(
                {
                    'gnss':    cls.GNSS_NAMES.get(gnss, str(gnss)),
                    'svid':    svid,
                    'cno':     cno,
                    'elev':    elev,
                    'azim':    azim,
                    'used':    bool(flags & 0x08),
                    'quality': flags & 0x07,
                    'healthy': ( flags >> 4 ) & 0x03 == 1,
                })
            return { 'type': "NAV-SAT", 'itow_ms': struct.unpack("<I", payload[0:4])[0], 'satellites': sats }

        # Satellite list of receivers before the M8, which do not know NAV-SAT.
        if msg_class == 0x01 and msg_id == 0x30 and len(payload) >= 8:
            sats = []
            for o in range(8, min(8 + 12 * payload[4], len(payload) - 11), 12):
                _, svid, flags, quality, cno, elev, azim, prres = struct.unpack("<BBBBBbhi", payload[o:o + 12])
                sats.append(
                {
                    'gnss':    cls._svinfo_gnss(svid),
                    'svid':    svid,
                    'cno':     cno,
                    'elev':    elev,
                    'azim':    azim,
                    'used':    bool(flags & 0x01),
                    'quality': quality & 0x0f,
                    'healthy': not flags & 0x10,
                })
            return { 'type': "NAV-SVINFO", 'itow_ms': struct.unpack("<I", payload[0:4])[0], 'satellites': sats }

        if msg_class == 0x01 and msg_id == 0x22 and len(payload) >= 20:
            itow, bias, drift, tacc, facc = struct.unpack("<IiiII", payload[0:20])
            return \
            {
                'type':            "NAV-CLOCK",
                'itow_ms':         itow,
                'clock_bias_ns':   bias,
                'clock_drift_nsps': drift,
                'time_acc_ns':     tacc,
                'freq_acc_psps':   facc,
            }

        if msg_class == 0x01 and msg_id == 0x03 and len(payload) >= 16:
            itow, gpsfix, flags, fixstat, flags2, ttff, msss = struct.unpack("<IBBBBII", payload[0:16])
            return \
            {
                'type':     "NAV-STATUS",
                'itow_ms':  itow,
                'fix_type': gpsfix,
                'fix':      cls.FIX_NAMES.get(gpsfix, "unknown"),
                'fix_ok':   bool(flags & 0x01),
                'ttff_ms':  ttff,
                'uptime_ms': msss,
            }

        if msg_class == 0x01 and msg_id == 0x04 and len(payload) >= 18:
            v = struct.unpack("<IHHHHHHH", payload[0:18])
            return dict(zip(( 'itow_ms', 'gdop', 'pdop', 'tdop', 'vdop', 'hdop', 'ndop', 'edop' ),
                            ( v[0], ) + tuple(round(x * 0.01, 2) for x in v[1:])), type = "NAV-DOP")

        if msg_class == 0x01 and msg_id == 0x21 and len(payload) >= 20:
            itow, tacc, nano, year, month, day, hour, minute, second, valid = struct.unpack("<IIiHBBBBBB", payload[0:20])
            return \
            {
                'type':        "NAV-TIMEUTC",
                'itow_ms':     itow,
                'utc':         "%04d-%02d-%02dT%02d:%02d:%02d.%09dZ" % ( year, month, day, hour, minute, second, max(nano, 0) ),
                'time_acc_ns': tacc,
                'utc_valid':   bool(valid & 0x04),
            }

        if msg_class == 0x0a and msg_id == 0x04 and len(payload) >= 40:
            text = lambda b: b.split(b"\0", 1)[0].decode('ascii', 'replace').strip()
            ext = [ text(payload[o:o + 30]) for o in range(40, len(payload) - 29, 30) ]
            return { 'type': "MON-VER", 'sw_version': text(payload[0:30]), 'hw_version': text(payload[30:40]), 'extensions': ext }

        if msg_class == 0x0a and msg_id == 0x09 and len(payload) == 60:
            noise, agc, antenna, power, flags = struct.unpack("<HHBBB", payload[16:23])
            name = lambda names, v: names[v] if v < len(names) else str(v)
            return \
            {
                'type':           "MON-HW",
                'noise':          noise,
                'agc':            agc,
                'agc_percent':    round(100 * agc / 8191, 1),
                'antenna':        name(( "init", "unknown", "OK", "short", "open" ), antenna),
                'antenna_power':  name(( "off", "on", "unknown" ), power),
                'rtc_calibrated': bool(flags & 0x01),
                'safe_boot':      bool(flags & 0x02),
                'jamming':        ( "unknown", "ok", "warning", "critical" )[(flags >> 2) & 0x03],
                'crystal_absent': bool(flags & 0x10),
                'cw_jamming':     payload[45],
            }

        return { 'type': "UBX-%02X-%02X" % ( msg_class, msg_id ), 'payload': payload.hex() }


    @staticmethod
    def summary(messages):
        """
        Condense the latest decoded messages into a short receiver summary:
        fix, satellites tracked and used per constellation, signal levels
        and time accuracy. `messages` maps message type to message.
        """

        result = {}
        pvt = messages.get("NAV-PVT")
        if pvt:
            for k in ( 'utc', 'fix', 'fix_ok', 'num_sv', 'lat', 'lon', 'alt_msl_m', 'h_acc_m', 'time_acc_ns', 'pdop' ):
                result[k] = pvt[k]
        sat = messages.get("NAV-SAT") or messages.get("NAV-SVINFO")
        if sat:
            # The list also holds satellites the receiver only searches for.
            # They have no signal yet and may not even be in view.
            sats = [ x for x in sat['satellites'] if x['cno'] > 0 ]
            used = [ x for x in sats if x['used'] ]
            per = {}
            for x in sats:
                e = per.setdefault(x['gnss'], { 'tracked': 0, 'used': 0 })
                e['tracked'] += 1
                e['used'] += 1 if x['used'] else 0
            result['satellites'] = \
            {
                'tracked':        len(sats),
                'used':           len(used),
                'per_system':     per,
                'cno_used_mean':  round(sum(x['cno'] for x in used) / len(used), 1) if used else None,
                'cno_max':        max(( x['cno'] for x in sats ), default = None),
            }
        clock = messages.get("NAV-CLOCK")
        if clock:
            result['receiver_clock'] = { k: clock[k] for k in ( 'clock_bias_ns', 'clock_drift_nsps', 'time_acc_ns', 'freq_acc_psps' ) }
        ver = messages.get("MON-VER")
        if ver:
            result['receiver'] = { 'sw_version': ver['sw_version'], 'hw_version': ver['hw_version'] }
        return result



#
# Receiver state without the position
#

# NAV-PVT and NAV-CLOCK report accuracies of 2^32 - 1 while there is no fix.
_UNKNOWN_ACC = 0xffffffff


def receiver_report(result):
    """
    Condense the answer of `GPSDODevice.poll_gps_state()` into the
    receiver's fix, satellites, signal, antenna and clock accuracy.

    The position (latitude, longitude, height) and its accuracy are left
    out on purpose, so the report can be logged, monitored and shared.

    `fix_ok` is None if the receiver gave no fix information at all, so a
    caller can tell "no fix" from "no answer". `receiver_data` is False,
    and the receiver was not asked, if the clock cannot pass receiver data
    on (`GPSDODevice.receiver_data()`).

    Clock accuracy: `time_acc_ns` is the receiver's estimate of its time
    error, `freq_acc_ppb` that of its frequency error in parts per billion
    (NAV-CLOCK fAcc, ps/s). Both describe the receiver's own clock, the
    reference the clock's PLL is steered from; they are given only while
    the receiver has a fix.

    :returns: Receiver report
    :rtype: dict
    """

    stats = result.get('stats') or {}
    summary = result.get('summary') or {}
    messages = result.get('messages') or {}
    report = { 'answered': bool(stats.get('ubx_reports')), 'fix': None, 'fix_ok': None }
    if result.get('receiver_data') is False:
        report['receiver_data'] = False

    pvt = messages.get("NAV-PVT")
    if pvt:
        report['fix'] = pvt['fix']
        report['fix_ok'] = bool(pvt['fix_ok'])
        report['num_sv'] = pvt['num_sv']
        report['pdop'] = pvt['pdop']
        if pvt.get('utc_valid'):
            report['utc'] = pvt['utc']
    sats = summary.get('satellites')
    if sats:
        report['satellites'] = sats
    hw = messages.get("MON-HW")
    if hw:
        report['antenna'] = { k: hw[k] for k in ( 'antenna', 'antenna_power', 'jamming', 'noise', 'agc_percent' ) }
    clock = messages.get("NAV-CLOCK")
    fixed = report['fix_ok']
    if fixed and pvt and pvt['time_acc_ns'] != _UNKNOWN_ACC:
        report['time_acc_ns'] = pvt['time_acc_ns']
    if fixed and clock:
        if clock['time_acc_ns'] != _UNKNOWN_ACC:
            report['time_acc_ns'] = clock['time_acc_ns']
        if clock['freq_acc_psps'] != _UNKNOWN_ACC:
            report['freq_acc_ppb'] = round(clock['freq_acc_psps'] / 1000, 4)
    ver = summary.get('receiver')
    if ver:
        report['receiver'] = ver
    return report


def receiver_text(report):
    """
    One line describing a receiver report, e.g. "3D fix (valid), 9 of 12
    satellites used, best 41 dB-Hz, antenna OK, time +-25 ns, frequency
    +-0.31 ppb".
    """

    if report and report.get('receiver_data') is False:
        return "not asked: " + NO_RECEIVER_DATA_TEXT
    if not report or not report.get('answered'):
        return "no answer (this clock may not pass receiver queries through)"
    parts = []
    if report.get('fix') is not None:
        parts.append("no fix" if report['fix'] == "no fix" else
                     "%s fix%s" % ( report['fix'], " (valid)" if report.get('fix_ok') else " (not valid)" ))
    sats = report.get('satellites')
    if sats:
        text = "%d of %d satellites used" % ( sats['used'], sats['tracked'] )
        if sats.get('cno_max') is not None:
            text += ", best %d dB-Hz" % sats['cno_max']
        parts.append(text)
    ant = report.get('antenna')
    if ant:
        text = "antenna %s" % ant['antenna']
        if ant['jamming'] not in ( "ok", "unknown" ):
            text += ", jamming %s" % ant['jamming']
        parts.append(text)
    if report.get('time_acc_ns') is not None:
        parts.append("time +-%d ns" % report['time_acc_ns'])
    if report.get('freq_acc_ppb') is not None:
        parts.append("frequency +-%s ppb" % _short_number(report['freq_acc_ppb']))
    return ", ".join(parts) or "answered, without fix or satellite data"


def _short_number(value):
    return ( "%.3g" % value ) if value < 100 else ( "%.0f" % value )


def lock_state(status, receiver = None):
    """
    Decide whether a clock is locked from its status report and, if given,
    a receiver report (`receiver_report()`).

    The PLL lock always comes from the clock. The GPS side comes from the
    receiver's own fix when the receiver answered with one, else from the
    clock's GPS flag. The flag is wrong on some clocks (an LBE-1418 with a
    u-blox 7 and firmware 0x0117 reports "unlocked" while its receiver has
    a fix and the outputs are steered).

    :returns: { 'locked': bool, 'gps_from': "receiver" | "clock flag",
                'flag_disagrees': bool }
    :rtype: dict
    """

    fix = receiver.get('fix_ok') if receiver else None
    gps = status['sat_lock'] if fix is None else fix
    return \
    {
        'locked':         bool(status['pll_lock'] and gps),
        'gps_from':       "clock flag" if fix is None else "receiver",
        'flag_disagrees': fix is not None and bool(fix) != bool(status['sat_lock']),
    }


NO_RECEIVER_DATA_TEXT = ("this clock cannot pass receiver data on, its status reports have no room for it "
                         "(firmware 1.05 of the LBE-1418); lock is judged by the PLL and the clock's own GPS flag")

FLAG_DISAGREES_TEXT = ("the clock's GPS flag disagrees with its receiver; going by the receiver "
                       "(the flag is wrong on some clocks, see README)")



class GPSDODevice(GPSDO):
    """
    GPSDO device bound to an USB device.
    """

    _COMMAND_OUTPUT   = 1
    _COMMAND_IDENTIFY = 2
    _COMMAND_LEVEL    = 3
    _COMMAND_PLL      = 4


    @classmethod
    def enumerate(cls):
        """
        Returns USB device information descriptors.

        The method returns the USB device information descriptors of all
        detected GPSDO devices as they are returned by the HID library.

        :returns: USB device information descriptors
        :rtype: list of dict
        """

        for d in _hid().enumerate():
            if ( d['vendor_id'], d['product_id'] ) in USBIDS:
                yield d


    @classmethod
    def filter(cls, serial = None, device = None):
        """
        Filters the result of the `enumerate()`.

        The method filters the detected devices by serial number or device
        path. Only devices which math all parameters are returned. If a
        parameter is `None` it will not be treated as filter criteria.

        :param serial: Serial Number of the device
        :type serial: str | None
        :param device: Device path
        :type device: str | bytes | None

        :returns: USB device information descriptors
        :rtype: list of dict
        """

        if isinstance(device, str):
            device = device.encode()

        for d in cls.enumerate():
            if serial is not None and serial != d.get('serial_number'):
                continue
            if device is not None and device != d['path']:
                continue
            yield d


    # Accept commands for a clock without a usable serial while it is the
    # only connected clock of its model. Set it after the user chose this
    # clock. It never relaxes the checks of a clock that has a serial.
    only_clock = False


    @classmethod
    def open(cls, serial = None, device = None, only_clock = False):
        """
        Opens a device and returns an instance.

        This method opens an USB device. The parameters are the same like for
        the `filter()` method. If, after applying the filter, no or more than
        one device was found, an exception is raised.

        :param serial: Serial Number of the device
        :type serial: str | None
        :param device: Device path
        :type device: bytes | None
        :param only_clock: Allow changes without a usable serial number while
                           this is the only connected clock of its model
        :type only_clock: bool

        :raises: :class:`ValueError`: Filter criterias are not unique.

        :returns: Device instance
        :rtype: GPSDODevice
        """

        ds = list(cls.filter(serial = serial, device = device))
        if len(ds) == 0:
            raise GPSDONotFound("No GPSDO device found")
        elif len(ds) > 1:
            raise GPSDOAmbiguous("More than one GPSDO device found. Please specify device path or serial number.")

        d = cls(ds[0])
        d.only_clock = only_clock
        return d


    @classmethod
    def openall(cls, serial = None, device = None):
        """
        Opens all devices mathing the filter and return a list of instances.

        This method opens all devices matching the specified filter. The
        parameters are the same like for the `filter()` method.

        :param serial: Serial Number of the device
        :type serial: str | None
        :param device: Device path
        :type device: bytes | None

        :returns: List of device instance
        :rtype: list of GPSDODevice
        """

        ds = list(cls.filter(serial = serial, device = device))
        for dinfo in ds:
            yield cls(dinfo)


    def __init__(self, dinfo):
        """
        Opens a device.

        DO NOT USE THIS METHOD DIRECTLY! Use the methods `open()` or
        `openall()` instead.

        :param dinfo: USB device information descriptor
        :type dinfo: dict

        :returns: Device instance
        :rtype: GPSDODevice
        """

        self.device = None
        super().__init__()

        # Open device.
        self.path          =  dinfo['path'].decode()
        self.vid           =  dinfo['vendor_id']
        self.pid           =  dinfo['product_id']
        self.manufacturer  =  dinfo['manufacturer_string']
        self.product       =  dinfo['product_string']
        self.serial        =  dinfo.get('serial_number')
        self.version_major = (dinfo['release_number'] & 0xff00) >> 8
        self.version_minor =  dinfo['release_number'] & 0x00ff
        self.firmware      =  firmware_version(dinfo['release_number'])

        self.model         =  MODELS.get(self.pid, "unknown")
        self.loss_count    =  None
        self.sat_lock      =  None
        self.pll_lock      =  None
        # Length of the last status report, see `receiver_data()`.
        self.report_length =  None

        try:
            self.device = _hid().Device(path = dinfo['path'])
        except Exception as e:
            raise GPSDODeviceError(_open_error_text(self.path, e))


    # Reads are retried this many times before an error is raised. The
    # firmware occasionally answers a request with a protocol error when it
    # is busy, e.g. right after a configuration change.
    RETRIES = 3
    RETRY_DELAY = 0.05

    # Pause between consecutive configuration commands.
    COMMAND_DELAY = 0.01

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


    def _send(self, buf):
        _send_change(self, _hid(), buf)


    def _get(self, report_id, size):
        what = "Reading the configuration"
        if sys.platform == "win32":
            # Windows refuses a buffer without room for the report ID byte,
            # and the answer starts with that byte. The clock's reports are
            # not numbered, so the ID is 0. (With another ID hidapi leaves
            # out the last byte of the answer.)
            buf = self._transfer(what, "get_feature_report", 0, size + 1)
            if not buf or buf[0] != 0:
                raise GPSDODeviceError("Missing or unexpected Windows settings report ID on %s" % self.path)
            return buf[1:]
        return self._transfer(what, "get_feature_report", report_id, size)


    def _read(self, size, timeout_ms):
        return self._transfer("Reading a report", "read", size, timeout_ms)


    def close(self):
        """
        Close the device. The instance cannot be used afterwards.
        """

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


    # Default time to wait for a status report from the interrupt endpoint.
    STATUS_TIMEOUT_MS = 2000

    def read_status(self, timeout_ms = None):
        """
        Read status information from the device.

        Read signal loss count and lock status from the device. The
        corresponding status attributes of the instance are updated.
        Furthermore the current status is returned as a dictionary.

        The device sends its status on the interrupt endpoint. If no report
        arrives within `timeout_ms` milliseconds (default
        `STATUS_TIMEOUT_MS`), :class:`GPSDOTimeout` is raised instead of
        blocking forever.

        :param timeout_ms: Time to wait for a report in milliseconds.
        :type timeout_ms: int | None

        :raises: :class:`GPSDOTimeout`: No report received in time.

        :returns: Status
        :rtype: dict
        """

        if timeout_ms is None:
            timeout_ms = self.STATUS_TIMEOUT_MS

        buf = self._read(64, timeout_ms)
        if not buf or len(buf) < 2:
            raise GPSDOTimeout("No status report from %s within %d ms" % ( self.path, timeout_ms ))
        self.report_length = len(buf)

        result = {}
        result['loss_count'] = self.loss_count = buf[0]
        result['sat_lock']   = self.sat_lock   = not bool(buf[1] & 0x01)
        result['pll_lock']   = self.pll_lock   = not bool(buf[1] & 0x02)

        return result


    # A status report starts with the loss count and the status bits; data
    # from the GPS receiver (flag 0x80) follows them. Firmware 1.17 of the
    # LBE-1418 sends reports of 64 bytes, firmware 1.05 reports of 2 bytes,
    # which leave no room for it.
    RECEIVER_DATA_MIN_REPORT = 3

    def receiver_data(self):
        """
        Whether the clock can pass data from its GPS receiver on, judged by
        the length of its status reports. Reads one status report if none
        has been read yet.

        Receiver answers travel in the status reports, after the loss count
        and the status bits. A clock whose reports have no room for them is
        never sent a receiver query (UBX passthrough, command 0x08): seen
        with firmware 1.05 of the LBE-1418, which sends reports of 2 bytes
        and was never tried with that command.

        :raises: :class:`GPSDOTimeout`: No status report received in time.
        :rtype: bool
        """

        if self.report_length is None:
            self.read_status()
        return self.report_length >= self.RECEIVER_DATA_MIN_REPORT


    def require_receiver_data(self):
        """
        Raise :class:`GPSDONoReceiverData` if `receiver_data()` is False.
        """

        if not self.receiver_data():
            raise GPSDONoReceiverData(
                "The GPS receiver of %s (firmware %s) cannot be asked: its status reports have %d bytes, "
                "without room for receiver data. Lock is judged by the PLL and the clock's own GPS flag." % \
                ( self.serial or self.path, self.firmware, self.report_length ))


    def read_config(self, update = True):
        """
        Read configuration from the device.

        Read configuration from the device. If `update` is `True` the
        corresponding configuration attributes of the instance are updated.
        Furthermore the device configuration is returned as a dictionary
        independently of the value of `update` in the same way as by the
        `asdict()` method. Thus it is possible to compare the current
        configuration with the device configuration by setting `update` to
        `False`.

        :param update: Update configuration attributes according to current
                       device configuration.
        :type update: bool

        :returns: Configuration
        :rtype: dict
        """

        buf = self._get(9, 60)
        if len(buf) < 21:
            raise GPSDODeviceError("Short settings report from %s (%d bytes)" % ( self.path, len(buf) ))

        result = {}
        result['out1']   = bool(buf[0] & self.OUTPUT1)
        result['out2']   = bool(buf[0] & self.OUTPUT2)
        result['level']  = struct.unpack("<B", buf[ 1: 2]               )[0]
        result['fin']    = struct.unpack("<I", buf[ 2: 5] + bytes([ 0 ]))[0]
        result['n3']     = struct.unpack("<I", buf[ 5: 8] + bytes([ 0 ]))[0] + 1
        result['n2_hs']  = struct.unpack("<B", buf[ 8: 9]               )[0] + 4
        result['n2_ls']  = struct.unpack("<I", buf[ 9:12] + bytes([ 0 ]))[0] + 1
        result['n1_hs']  = struct.unpack("<B", buf[12:13]               )[0] + 4
        result['nc1_ls'] = struct.unpack("<I", buf[13:16] + bytes([ 0 ]))[0] + 1
        result['nc2_ls'] = struct.unpack("<I", buf[16:19] + bytes([ 0 ]))[0] + 1
        result['skew']   = struct.unpack("<B", buf[19:20]               )[0]
        result['bw']     = struct.unpack("<B", buf[20:21]               )[0]

        if update:
            self.update(**result)

        return result


    def read(self, update = True):
        """
        Read configuration and status from the device.

        This method is an abbreviation for calling `read_status()` and
        `read_config()`. The result of both methods is merged to a single
        dictionary.

        :param update: Update configuration attributes according to current
                       device configuration.
        :type update: bool

        :returns: Configuration
        :rtype: dict
        """

        result = {}
        result.update(self.read_status())
        result.update(self.read_config(update = update))

        return result


    def write(self, overwrite = False, ignore_freq_limits = False, *, expected = None):
        """
        Write configuration to the device.

        Write the configuration to the device. If the configuration is invalid
        an exception is raised.

        The configuration will only be updated if it differs from the current
        device configuration. For this check `read_config()` is called
        internally to compare the current configuration with the device. By
        setting `overwrite` to `True` this check will be omitted and the
        configuration will be updated in any case.

        :param overwrite: Force updating the configuration.
        :type overwrite: bool

        If `ignore_freq_limits` is `True`, no error is raised if an
        intermediate frequency exceeds the limits specified in the datasheet.

        :param ignore_freq_limits: Ignore frequency limits defined in the datasheet.
        :type ignore_freq_limits: bool

        :param expected: Optional complete configuration from `read_config()`
                         to check before sending any commands, even with `overwrite`.
        :raises: :class:`GPSDOSettingsChanged`: Settings changed since review
        :raises: :class:`GPSDOConfigurationException`: Invalid configuration
        """

        # Check settings.
        freq, errdict, errflag = self.freqplan(ignore_freq_limits = ignore_freq_limits)

        # Dont't upload invalid settings.
        if errflag:
            raise GPSDOConfigurationException({ a: v for a, v in errdict.items() if v is not None })

        # Compare the reviewed baseline against the same read used to choose
        # commands. A concurrent edit must not become an unrequested change.
        if not overwrite or expected is not None:
            configdict = self.read(update = False)
            if expected is not None and expected != { k: configdict[k] for k in CONFIG_KEYS }:
                raise GPSDOSettingsChanged("The clock's settings changed since review. "
                                           "Nothing was written. Review the change again.")

        if not overwrite:
            update_config = \
                self.fin    != configdict['fin']    or \
                self.n3     != configdict['n3']     or \
                self.n2_hs  != configdict['n2_hs']  or \
                self.n2_ls  != configdict['n2_ls']  or \
                self.n1_hs  != configdict['n1_hs']  or \
                self.nc1_ls != configdict['nc1_ls'] or \
                self.nc2_ls != configdict['nc2_ls'] or \
                self.skew   != configdict['skew']   or \
                self.bw     != configdict['bw']
            update_level = self.level != configdict['level']
            update_output = \
                self.out1 != configdict['out1'] or \
                self.out2 != configdict['out2']
        else:
            update_config = True
            update_level = True
            update_output = True

        # Debugging revealed, the device needs some delay after querying the
        # configuration. Otherwise it's not ready to accept the new
        # configuration and responds with a protocol error. We need to wait
        # in any case, as the caller might recently queried the configuration.
        time.sleep(0.01)

        # Upload PLL settings.
        if update_config:
            buf = 60 * [ 0 ]
            buf[0]     = 0 # Report ID must be zero
            buf[1]     = self._COMMAND_PLL
            buf[ 2: 5] = struct.pack("<I", self.fin       )[0:3]
            buf[ 5: 8] = struct.pack("<I", self.n3     - 1)[0:3]
            buf[ 8: 9] = struct.pack("<B", self.n2_hs  - 4)[0:1]
            buf[ 9:12] = struct.pack("<I", self.n2_ls  - 1)[0:3]
            buf[12:13] = struct.pack("<B", self.n1_hs  - 4)[0:1]
            buf[13:16] = struct.pack("<I", self.nc1_ls - 1)[0:3]
            buf[16:19] = struct.pack("<I", self.nc2_ls - 1)[0:3]
            buf[19:20] = struct.pack("<B", self.skew      )[0:1]
            buf[20:21] = struct.pack("<B", self.bw        )[0:1]
            self._send(buf)

        self._write_controls(update_level, update_output)


    def _write_controls(self, update_level, update_output):
        """Send only the selected drive and enable reports, never PLL data."""

        # Upload drive level.
        if update_level:
            time.sleep(self.COMMAND_DELAY)
            buf = 60 * [ 0 ]
            buf[0] = 0 # Report ID must be zero
            buf[1] = self._COMMAND_LEVEL
            buf[2] = self.level
            self._send(buf)

        # Upload output settings.
        if update_output:
            time.sleep(self.COMMAND_DELAY)
            buf = 60 * [ 0 ]
            buf[0]  = 0 # Report ID must be zero
            buf[1]  = self._COMMAND_OUTPUT
            buf[2] |= self.OUTPUT1 if self.out1 else 0
            buf[2] |= self.OUTPUT2 if self.out2 else 0
            self._send(buf)


    def identify(self, output):
        """
        Identify output channels.

        Identify output channels by blinking the LEDs. `output` must be one of
        the class attributes `OUTPUT1` or `OUTPUT2`. To stop blinking set
        `output` to 0.

        :param output: Channel to identify
        :type output: int
        """

        buf = 60 * [ 0 ]
        buf[0] = 0 # Report ID must be zero
        buf[1] = self._COMMAND_IDENTIFY
        buf[2] = output
        self._send(buf)


    def backup_meta(self, config = None):
        """
        Bind a backup to this clock and check the settings actually saved.

        The backup of a clock without a usable serial is bound to its model
        only, so it still fits when the clock reports its serial again.
        """

        _verify_identity(self, _hid(), only_clock = True)
        if config is None:
            config = { k: getattr(self, k) for k in CONFIG_KEYS }
        return {
            **({ 'serial': self.serial } if _usable_serial(self.serial) else {}),
            'usb_id':   "%04x:%04x" % ( self.vid, self.pid ),
            'model':    self.model,
            'firmware': self.firmware,
            'saved':    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            'tool':     "lbgpsdo " + __version__,
            **backup_plan(config),
        }


    def info(self, status = True, config = True):
        """
        Returns device identity, status and configuration as plain data.

        Reads status and configuration from the device first. The result can
        be serialised with `json.dumps()` and is meant for monitoring tools.

        :param status: Read and include the lock status.
        :type status: bool
        :param config: Read and include configuration and frequency plan.
        :type config: bool

        :returns: Device information
        :rtype: dict
        """

        result = \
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
        }

        if status:
            st = self.read_status()
            result['status'] = dict(st, locked = bool(st['sat_lock'] and st['pll_lock']))

        if config:
            self.read_config()
            result.update(self.plan())

        return result


    # Opcodes the LBE-Mini firmware uses to stream GPS data on the interrupt
    # endpoint. Documented by the lbe-142x project from USB captures of the
    # vendor tool (https://github.com/bvernoux/lbe-142x, MIT licence). Not
    # verified on the dual output GPS Reference Clock.
    _COMMAND_UBX_WRAP   = 0x08
    _COMMAND_NAV_STREAM = 0x0a

    # Interrupt report flag: bytes 2.. of this report carry UBX stream data.
    _STATUS_UBX_DATA = 0x80


    def enable_gps_stream(self):
        """
        Ask the device to stream UBX NAV-PVT, NAV-SAT and NAV-CLOCK messages.

        EXPERIMENTAL: the command sequence was observed on the LBE-Mini
        (USB id 1dd2:2211). Whether the dual output GPS Reference Clock
        (1dd2:2210) understands it is unknown.

        :raises: :class:`GPSDONoReceiverData`: The clock cannot pass
                 receiver data on.
        """

        self.require_receiver_data()

        def command(op, payload):
            buf = 60 * [ 0 ]
            buf[0] = 0 # Report ID must be zero
            buf[1] = op
            buf[2:2 + len(payload)] = payload
            self._send(buf)
            time.sleep(0.01)

        command(self._COMMAND_NAV_STREAM, [ 0x04 ])
        for _ in range(2):
            try:
                self._get(9, 60)
            except GPSDODeviceError:
                pass

        # UBX CFG-MSG (class 0x06, id 0x01, 8 byte payload) for NAV-SAT,
        # NAV-CLOCK and NAV-PVT. The firmware adds sync bytes and checksum.
        for msg_id, rate in ( ( 0x35, 0x14 ), ( 0x22, 0x14 ), ( 0x07, 0x0a ) ):
            command(self._COMMAND_UBX_WRAP, [ 0x06, 0x01, 0x08, 0x00, 0x01, msg_id, rate ])


    def poll_gps_version(self):
        """
        Request UBX MON-VER (receiver software and hardware version).

        EXPERIMENTAL, see `enable_gps_stream()`. The answer arrives through
        `read_gps()`.
        """

        self._poll_ubx(0x0a, 0x04)


    # Receiver version, antenna, fix, satellites and clock accuracy.
    # NAV-SVINFO is also known to the u-blox 7 of older clocks, NAV-SAT is
    # not; NAV-SAT is asked for only if NAV-SVINFO gets no answer (receivers
    # from the M9 on dropped NAV-SVINFO).
    GPS_STATE_MESSAGES = [ ( 0x0a, 0x04 ), ( 0x0a, 0x09 ), ( 0x01, 0x07 ), ( 0x01, 0x30 ), ( 0x01, 0x22 ) ]

    # The same without the receiver version, which does not change: what
    # `read_receiver()` asks for.
    RECEIVER_MESSAGES = [ ( 0x0a, 0x09 ), ( 0x01, 0x07 ), ( 0x01, 0x30 ), ( 0x01, 0x22 ) ]

    _UBX_NAMES = { ( 0x0a, 0x04 ): "MON-VER", ( 0x0a, 0x09 ): "MON-HW", ( 0x01, 0x07 ): "NAV-PVT",
                   ( 0x01, 0x30 ): "NAV-SVINFO", ( 0x01, 0x35 ): "NAV-SAT", ( 0x01, 0x22 ): "NAV-CLOCK",
                   ( 0x01, 0x03 ): "NAV-STATUS", ( 0x01, 0x04 ): "NAV-DOP", ( 0x01, 0x21 ): "NAV-TIMEUTC" }
    _UBX_FALLBACK = { ( 0x01, 0x30 ): ( 0x01, 0x35 ) }

    # Shortest time to wait for each answer. Answers usually arrive within a
    # few hundred milliseconds, and waiting stops as soon as one is complete.
    POLL_MIN_WAIT_S = 0.75

    def poll_gps_state(self, duration = 3.0, callback = None, messages = None):
        """
        Ask the receiver once for its version, antenna status, fix,
        satellites and clock accuracy. This changes no receiver setting:
        every request is a UBX message without payload, which the receiver
        answers with its current data.

        Each message gets `duration` divided by the number of messages (at
        least `POLL_MIN_WAIT_S`) to arrive; waiting for one stops as soon as
        its answer is complete.

        The receiver can have a fix while the status report of the clock says
        "unlocked": seen on an LBE-1418 with a u-blox 7 and firmware 0x0117.

        Nothing is sent to a clock that cannot pass receiver data on
        (`receiver_data()`): the result then has `receiver_data` False and
        no messages.

        :param messages: (class, id) pairs to ask for, default
                         `GPS_STATE_MESSAGES`.
        :returns: Same as `read_gps()`.
        :rtype: dict
        """

        if not self.receiver_data():
            return dict(self.read_gps(duration = 0), receiver_data = False)

        messages = list(self.GPS_STATE_MESSAGES if messages is None else messages)
        wait = max(duration / max(len(messages), 1), self.POLL_MIN_WAIT_S)
        latest = {}
        stats = {}
        result = None

        def ask(message):
            nonlocal result, stats
            self._poll_ubx(*message)
            name = self._UBX_NAMES.get(message, "UBX-%02X-%02X" % message)
            result = self.read_gps(duration = wait, callback = callback, until = name)
            latest.update(result['messages'])
            stats = { k: v + stats.get(k, 0) for k, v in result['stats'].items() }
            return name in latest

        for message in messages:
            if not ask(message) and message in self._UBX_FALLBACK:
                ask(self._UBX_FALLBACK[message])
        if result is None:
            result = self.read_gps(duration = 0)
        return dict(result, messages = latest, summary = UBXParser.summary(latest), stats = stats,
                    receiver_data = True)


    def read_receiver(self, duration = 3.0, version = False):
        """
        Ask the receiver for its fix, satellites, antenna status and clock
        accuracy, without the position. See `receiver_report()`.

        :param version: Also ask for the receiver version (MON-VER).
        :returns: Receiver report
        :rtype: dict
        """

        messages = self.GPS_STATE_MESSAGES if version else self.RECEIVER_MESSAGES
        return receiver_report(self.poll_gps_state(duration = duration, messages = messages))


    def _poll_ubx(self, msg_class, msg_id):
        # A UBX message without payload asks the receiver for that message.
        self.require_receiver_data()
        buf = 60 * [ 0 ]
        buf[0] = 0 # Report ID must be zero
        buf[1] = self._COMMAND_UBX_WRAP
        buf[2:6] = [ msg_class, msg_id, 0x00, 0x00 ]
        # Only zero-payload polls are diagnostic. Enabling a stream or
        # sending a non-empty UBX configuration goes through _send().
        self._transfer("Polling the receiver", "send_feature_report", bytes(buf))


    def read_gps(self, duration = 3.0, callback = None, until = None):
        """
        Collect UBX messages from the interrupt endpoint.

        Listens for `duration` seconds (forever if `None`) and decodes UBX
        messages the device sends. Nothing is sent to the device. Each
        interrupt report also updates the lock status attributes.

        If `callback` is given, it is called with every decoded message.
        If `until` names a message type (e.g. "NAV-PVT"), listening stops
        as soon as such a message has arrived.

        :returns: Latest message of each type plus parser statistics.
        :rtype: dict
        """

        parser = UBXParser()
        latest = {}
        reports = 0
        ubx_reports = 0
        deadline = None if duration is None else time.monotonic() + duration

        while deadline is None or time.monotonic() < deadline:
            buf = self._read(64, 200)
            if not buf or len(buf) < 2:
                continue
            self.report_length = len(buf)
            reports += 1
            self.loss_count = buf[0]
            self.sat_lock = not bool(buf[1] & 0x01)
            self.pll_lock = not bool(buf[1] & 0x02)
            if not (buf[1] & self._STATUS_UBX_DATA):
                continue
            ubx_reports += 1
            for msg in parser.feed(bytes(buf[2:])):
                latest[msg['type']] = msg
                if callback is not None:
                    callback(msg)
            if until is not None and until in latest:
                break

        return \
        {
            'status':
            {
                'loss_count': self.loss_count,
                'sat_lock':   self.sat_lock,
                'pll_lock':   self.pll_lock,
            },
            'messages': latest,
            'summary':  UBXParser.summary(latest),
            'stats':    dict(parser.stats, reports = reports, ubx_reports = ubx_reports),
        }


    def verify(self):
        """
        Compare the device configuration with the instance configuration.

        :returns: Settings which differ, mapped to (instance, device) values.
        :rtype: dict
        """

        device = self.read_config(update = False)
        return { k: ( getattr(self, k), v ) for k, v in device.items() if getattr(self, k) != v }


    def infotext(self, show_status = True, *args, **kwargs):
        """
        Returns current device status and configuration as formatted text.

        :param show_status: If `True`, the output will contain device status
                            information.
        :type show_status: bool
        :param show_freq: If `True`, the output will contain the frequency
                          plan and error information.
        :type show_freq: bool

        :returns: Status
        :rtype: str
        """

        result = ""

        if show_status:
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
            result += "Loss count:   %d\n" % self.loss_count
            result += "SAT lock:     %s\n" % ( "LOCKED" if self.sat_lock else "unlocked" )
            result += "PLL lock:     %s\n" % ( "LOCKED" if self.pll_lock else "unlocked" )
            result += "\n"

        result += super().infotext(*args, **kwargs)

        result = result.strip("\n")
        if result:
            result += "\n"

        return result


#
# Presets
#
# A preset either names target frequencies, which are turned into divider
# settings by `GPSDO.solve()` when it is applied, or holds a complete
# configuration as written by the `backup` command.
#
# Both outputs share the oscillator and N1_HS, so not every pair works:
# 10 MHz together with 28.8 MHz, for example, has no exact solution.
#

PRESETS = \
{
    '10m':      { 'f1': 10000000,                  'description': "10 MHz on output 1 and 2 (common lab and SDR reference)" },
    '10m-25m':  { 'f1': 10000000, 'f2': 25000000,  'description': "10 MHz on output 1, 25 MHz on output 2" },
    '10m-27m':  { 'f1': 10000000, 'f2': 27000000,  'description': "10 MHz on output 1, 27 MHz on output 2" },
    '25m':      { 'f1': 25000000,                  'description': "25 MHz on output 1 and 2" },
    '27m':      { 'f1': 27000000,                  'description': "27 MHz on output 1 and 2" },
    '28m8':     { 'f1': 28800000,                  'description': "28.8 MHz on output 1 and 2 (RTL-SDR clock)" },
    '1m':       { 'f1': 1000000,                   'description': "1 MHz on output 1 and 2" },
}


def preset_dir():
    """
    Directory for user presets: $LBGPSDO_PRESETS, else
    $XDG_CONFIG_HOME/lbgpsdo/presets, else ~/.config/lbgpsdo/presets.
    """

    import os
    if os.environ.get('LBGPSDO_PRESETS'):
        return os.environ['LBGPSDO_PRESETS']
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "lbgpsdo", "presets")


def _valid_preset_name(name):
    import re
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", name or ""):
        raise GPSDOConfigurationException({ 'preset': "Preset names may only contain letters, digits, '.', '_' and '-'." })
    return name


def list_presets():
    """
    Returns all presets as { name: { 'source': 'builtin'|path, ... } }.
    User presets override built-in presets of the same name.
    """

    import os
    result = { name: dict(p, source = "builtin") for name, p in PRESETS.items() }
    directory = preset_dir()
    if os.path.isdir(directory):
        for fn in sorted(os.listdir(directory)):
            if not fn.endswith(".json"):
                continue
            path = os.path.join(directory, fn)
            try:
                with open(path) as f:
                    data = json.load(f)
            except (OSError, ValueError) as e:
                result[fn[:-5]] = { 'source': path, 'error': str(e) }
                continue
            if isinstance(data, dict):
                result[fn[:-5]] = dict(data, source = path)
    return result


def load_preset(name):
    """
    Returns the preset `name` (user preset first, then built-in).

    :raises: :class:`GPSDOConfigurationException`: unknown or broken preset.
    """

    presets = list_presets()
    if name not in presets:
        raise GPSDOConfigurationException({ 'preset': "Unknown preset %r. Known presets: %s." % ( name, ", ".join(sorted(presets)) ) })
    p = presets[name]
    if 'error' in p:
        raise GPSDOConfigurationException({ 'preset': "Preset %r cannot be read: %s" % ( name, p['error'] ) })
    return p


def save_preset(name, data):
    """
    Store `data` as user preset `name` and return the file path.
    """

    import os
    _valid_preset_name(name)
    directory = preset_dir()
    os.makedirs(directory, exist_ok = True)
    path = os.path.join(directory, name + ".json")
    _write_json_atomic(path, data)
    return path


def apply_preset(gpsdo, preset):
    """
    Apply a preset to a `GPSDO` instance.

    A frequency preset ('f1', optional 'f2' and 'fin') is solved; output 1
    is enabled, output 2 is enabled when 'f2' is given. A configuration
    preset (dividers as written by `backup`) is loaded as it is.
    """

    if isinstance(gpsdo, GPSDODevice):
        check_backup_target(preset.get('meta', {}), gpsdo.serial, "%04x:%04x" % ( gpsdo.vid, gpsdo.pid ))
    if 'f1' in preset:
        fin = preset.get('fin', None)
        gpsdo.compute(preset['f1'], preset.get('f2'), fin = fin)
        gpsdo.update(out1 = True)
        if preset.get('f2') is not None:
            gpsdo.update(out2 = True)
        if 'level' in preset:
            gpsdo.update(level = preset['level'])
    else:
        gpsdo.update(**config_from_json(preset))


CONFIG_KEYS = ( 'out1', 'out2', 'level', 'fin', 'n3', 'n2_hs', 'n2_ls', 'n1_hs', 'nc1_ls', 'nc2_ls', 'skew', 'bw' )


def backup_plan(config):
    """Assess normal restore limits on a copy, independent of the proposed edit."""

    plan = GPSDO()
    fields = {}
    try:
        plan.update(**config)
        freq, errors, _ = plan.freqplan()
        for key in ('fout1', 'fout2'):
            fields[key] = _fraction_json(freq[key])
    except GPSDOConfigurationException as e:
        errors = e.args[0]
    reasons = [ message for message in errors.values() if message ]
    if reasons:
        fields['restore_warning'] = "Standard restore will reject these settings. " + " ".join(reasons)
    return fields


def config_from_json(data):
    """
    Extract and type-check the configuration keys of a backup file.

    Unknown keys (like 'meta') are ignored. Booleans are rejected where an
    integer is expected, so a hand edited file can't sneak `true` in as 1.
    """

    if not isinstance(data, dict):
        raise GPSDOConfigurationException({ 'file': "A configuration file must contain a JSON object." })

    result = {}
    errdict = {}
    for key in CONFIG_KEYS:
        if key not in data:
            continue
        value = data[key]
        if key in ( 'out1', 'out2' ):
            if not isinstance(value, bool):
                errdict[key] = "%s must be true or false." % key
                continue
        elif isinstance(value, bool) or not isinstance(value, int):
            errdict[key] = "%s must be an integer." % key
            continue
        result[key] = value
    if errdict:
        raise GPSDOConfigurationException(errdict)
    return result


def _backup_binding(meta):
    """Describe identity constraints without disclosing the identifiers."""

    if not isinstance(meta, dict):
        return "invalid"
    if 'serial' in meta and not _usable_serial(meta['serial']):
        return "invalid"
    if 'usb_id' in meta:
        if meta['usb_id'] not in [ "%04x:%04x" % ids for ids in USBIDS ]:
            return "invalid"
        return "model+serial" if 'serial' in meta else "model"
    return "serial" if 'serial' in meta else "unbound"


def _inspection_result(status="invalid", **errors):
    return dict(ok=False, status=status, target_checked=False, binding="unknown",
                legacy=False, missing=[], errors=errors)


def inspect_backup(data):
    """Check saved fields in isolation, never filling gaps from a clock."""

    if isinstance(data, dict) and 'f1' in data:
        return _inspection_result(file="Frequency presets cannot be inspected as settings backups.")
    if not isinstance(data, dict) or not any(k in data for k in CONFIG_KEYS):
        return _inspection_result(file="Expected a JSON object containing clock settings.")

    result = _inspection_result()
    result['legacy'] = 'meta' not in data
    result['binding'] = _backup_binding(data.get('meta', {}))
    if result['binding'] == "invalid":
        result['errors']['binding'] = "Invalid identity fields or unsupported USB model."
    result['missing'] = [ k for k in CONFIG_KEYS if k not in data ]
    try:
        plan = GPSDO()
        config = config_from_json(data)
        plan.update(**config)
        # Remove constructor defaults. freqplan can still check a subset,
        # such as the oscillator when only output settings are missing.
        for key in result['missing']:
            setattr(plan, key, None)
        freq, errors, _ = plan.freqplan()
        for key, error in errors.items():
            if error and (key in config or freq.get(key) is not None):
                result['errors'][key] = error
        if not result['missing']:
            result['frequencies_hz'] = { k: _fraction_json(freq[k]) for k in ('fosc', 'fout1', 'fout2') }
    except GPSDOConfigurationException as e:
        result['errors'].update(e.args[0])
    if not result['errors']:
        result['status'] = "partial" if result['missing'] else "complete"
        result['ok'] = not result['missing']
    return result


def _unique_backup_fields(pairs):
    # Avoid accepting an ambiguous file by silently keeping the last value.
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Duplicate JSON field")
        data[key] = value
    return data


def command_inspect_backup(args):
    def reject_constant(value):
        raise ValueError("Invalid JSON number")

    options = dict(object_pairs_hook=_unique_backup_fields, parse_constant=reject_constant)
    try:
        if args.file == "-":
            data = json.load(sys.stdin, **options)
        else:
            with open(args.file, encoding="utf-8") as f:
                data = json.load(f, **options)
    except OSError:
        # Decoder and operating system errors may include file names or input.
        result = _inspection_result("unreadable", file="Cannot read the backup.")
    except (ValueError, RecursionError):
        result = _inspection_result(file="Invalid or ambiguous JSON.")
    else:
        result = inspect_backup(data)

    if args.json:
        _emit_json(result)
    else:
        print("Settings %s | Binding %s%s" % (result['status'], result['binding'],
                                              " (legacy file)" if result['legacy'] else ""))
        if result['missing']:
            print("Missing fields", ", ".join(result['missing']))
        for name, message in result['errors'].items():
            print(name, message)
        for name, value in result.get('frequencies_hz', {}).items():
            print(name, value['exact'].removesuffix("/1"), "Hz")
        print("Offline check only. Target clock compatibility has not been checked.")
    if result['status'] == "unreadable":
        return 1
    return 0 if result['ok'] else 2


def _write_json_atomic(path, data):
    """
    Write JSON to `path` through a temporary file and rename, so a crash or
    full disk never leaves a half written file behind.
    """

    import os
    import tempfile
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix = ".lbgpsdo-", dir = directory)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent = 2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


#
# Monitor
#

class Monitor(object):
    """
    Periodically samples all matching devices and reports lock changes.

    Devices are opened once and kept open. A device that disappears is
    reported as down and reopened when it comes back, so the monitor keeps
    running across unplugging and USB resets.
    """

    def __init__(self, serial = None, device = None, receiver = False):
        self.serial = serial
        self.device = device
        # Also ask the GPS receiver for its fix (see `lock_state()`).
        self.receiver = receiver
        self.open = {}          # path -> GPSDODevice
        self.state = {}         # serial -> last sample
        self.counters = {}      # serial -> { 'lock_lost': n, 'samples': n }

    def close(self):
        for d in self.open.values():
            d.close()
        self.open = {}

    def _devices(self):
        try:
            present = { d['path'].decode(): d for d in GPSDODevice.filter(serial = self.serial, device = self.device) }
        except GPSDODeviceError:
            present = {}
        for path in list(self.open):
            if path not in present:
                self.open.pop(path).close()
        for path, dinfo in present.items():
            if path not in self.open:
                try:
                    self.open[path] = GPSDODevice(dinfo)
                except GPSDODeviceError:
                    continue
        return list(self.open.items())

    def sample(self):
        """
        Take one sample of every device.

        :returns: (samples, events) - a list of per-device samples and a list
                  of events (lock lost or regained, loss count increased,
                  device found or lost).
        :rtype: (list of dict, list of dict)
        """

        now = time.time()
        samples = []
        events = []
        seen = set()

        for path, d in self._devices():
            s = { 'time': now, 'serial': d.serial, 'path': path, 'model': d.model,
                  'usb_id': "%04x:%04x" % ( d.vid, d.pid ),
                  'firmware': d.firmware }
            try:
                st = d.read_status()
                d.read_config()
                freq = d.freqplan()[0]
                rec = d.read_receiver() if self.receiver else None
                s.update(up = True, sat_lock = st['sat_lock'], pll_lock = st['pll_lock'],
                         locked = lock_state(st, rec)['locked'], loss_count = st['loss_count'],
                         out1 = d.out1, out2 = d.out2,
                         fout1 = float(freq['fout1']) if freq['fout1'] is not None else None,
                         fout2 = float(freq['fout2']) if freq['fout2'] is not None else None)
                if rec is not None:
                    sats = rec.get('satellites') or {}
                    s.update(receiver_answered = rec['answered'], receiver_fix = rec['fix_ok'],
                             fix = rec['fix'], sats_used = sats.get('used'), sats_tracked = sats.get('tracked'),
                             cno_used_mean = sats.get('cno_used_mean'),
                             antenna = ( rec.get('antenna') or {} ).get('antenna'),
                             time_acc_ns = rec.get('time_acc_ns'), freq_acc_ppb = rec.get('freq_acc_ppb'))
                    if rec.get('receiver_data') is False:
                        s['receiver_data'] = False
            except GPSDODeviceError as e:
                s.update(up = False, error = str(e))
                self.open.pop(path, None)
                d.close()
            samples.append(s)
            seen.add(d.serial)
            events.extend(self._events(s))

        for serial, last in list(self.state.items()):
            if serial not in seen and last.get('up'):
                gone = dict(last, up = False, time = now, error = "device not found")
                events.extend(self._events(gone))
                samples.append(gone)

        return samples, events

    def _events(self, s):
        serial = s['serial']
        last = self.state.get(serial)
        c = self.counters.setdefault(serial, { 'lock_lost': 0, 'samples': 0 })
        c['samples'] += 1
        out = []

        def ev(kind, text):
            out.append({ 'time': s['time'], 'serial': serial, 'event': kind, 'message': text })

        if last is None or last.get('up') != s['up']:
            if s['up']:
                ev("device_up", "device available")
            elif last is not None:
                ev("device_down", s.get('error', "device lost"))
        if s['up'] and last is not None and last.get('up'):
            for key, name in ( ( 'sat_lock', "GPS lock (clock flag)" ), ( 'pll_lock', "PLL lock" ),
                               ( 'receiver_fix', "receiver fix" ) ):
                if last.get(key) is None or s.get(key) is None:
                    continue
                if last[key] and not s[key]:
                    ev(key + "_lost", name + " lost")
                elif not last[key] and s[key]:
                    ev(key + "_regained", name + " regained")
            if s.get('antenna') and last.get('antenna') and s['antenna'] != last['antenna']:
                ev("antenna_changed", "antenna %s -> %s" % ( last['antenna'], s['antenna'] ))
            if last['locked'] and not s['locked']:
                c['lock_lost'] += 1
            if s['loss_count'] != last['loss_count']:
                ev("loss_count_changed", "GPS loss count %d -> %d" % ( last['loss_count'], s['loss_count'] ))
            for key in ( 'fout1', 'fout2', 'out1', 'out2' ):
                if s[key] != last[key]:
                    ev("config_changed", "%s changed from %s to %s" % ( key, last[key], s[key] ))
        if s['up'] or last is None:
            self.state[serial] = s
        else:
            self.state[serial] = dict(last, up = False, error = s.get('error'))
        return out

    def prometheus(self):
        """
        Current state in the Prometheus text exposition format.
        """

        def esc(v):
            return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

        lines = []
        def metric(name, help_text, kind, rows):
            lines.append("# HELP %s %s" % ( name, help_text ))
            lines.append("# TYPE %s %s" % ( name, kind ))
            for labels, value in rows:
                lab = ",".join('%s="%s"' % ( k, esc(v) ) for k, v in labels.items())
                lines.append("%s{%s} %s" % ( name, lab, repr(float(value)) if isinstance(value, float) else int(value) ))

        st = sorted(self.state.items(), key = lambda item: item[0] or "")
        up = [ ( s, x ) for s, x in st if x.get('up') ]
        metric("lbgpsdo_up", "Device reachable (1) or not (0)", "gauge",
               [ ( { 'serial': s }, 1 if x.get('up') else 0 ) for s, x in st ])
        metric("lbgpsdo_info", "Device identity", "gauge",
               [ ( { 'serial': s, 'model': x['model'], 'usb_id': x['usb_id'], 'firmware': x['firmware'] }, 1 ) for s, x in st ])
        metric("lbgpsdo_sat_locked", "GPS lock flag reported by the clock (1) or not (0); wrong on some clocks", "gauge",
               [ ( { 'serial': s }, x['sat_lock'] ) for s, x in up ])
        metric("lbgpsdo_pll_locked", "PLL locked (1) or not (0)", "gauge",
               [ ( { 'serial': s }, x['pll_lock'] ) for s, x in up ])
        metric("lbgpsdo_locked", "PLL locked and GPS locked (by the receiver's fix with --receiver, else the clock's flag)", "gauge",
               [ ( { 'serial': s }, x['locked'] ) for s, x in up ])
        rx = [ ( s, x ) for s, x in up if x.get('receiver_answered') ]
        if self.receiver:
            metric("lbgpsdo_receiver_answered", "GPS receiver answered the last poll (1) or not (0)", "gauge",
                   [ ( { 'serial': s }, bool(x.get('receiver_answered')) ) for s, x in up ])
            metric("lbgpsdo_receiver_fix", "GPS receiver has a valid fix (1) or not (0)", "gauge",
                   [ ( { 'serial': s }, x['receiver_fix'] ) for s, x in rx if x.get('receiver_fix') is not None ])
            metric("lbgpsdo_receiver_satellites_used", "Satellites used in the receiver's fix", "gauge",
                   [ ( { 'serial': s }, x['sats_used'] ) for s, x in rx if x.get('sats_used') is not None ])
            metric("lbgpsdo_receiver_satellites_tracked", "Satellites the receiver tracks", "gauge",
                   [ ( { 'serial': s }, x['sats_tracked'] ) for s, x in rx if x.get('sats_tracked') is not None ])
            metric("lbgpsdo_receiver_cno_mean_dbhz", "Mean signal level of the satellites used", "gauge",
                   [ ( { 'serial': s }, float(x['cno_used_mean']) ) for s, x in rx if x.get('cno_used_mean') is not None ])
            metric("lbgpsdo_receiver_antenna_ok", "Receiver reports the antenna as OK (1) or not (0)", "gauge",
                   [ ( { 'serial': s }, x['antenna'] == "OK" ) for s, x in rx if x.get('antenna') ])
            metric("lbgpsdo_receiver_time_accuracy_seconds", "Receiver's estimate of its time error", "gauge",
                   [ ( { 'serial': s }, x['time_acc_ns'] / 1e9 ) for s, x in rx if x.get('time_acc_ns') is not None ])
            metric("lbgpsdo_receiver_frequency_accuracy_ppb", "Receiver's estimate of its frequency error", "gauge",
                   [ ( { 'serial': s }, float(x['freq_acc_ppb']) ) for s, x in rx if x.get('freq_acc_ppb') is not None ])
        metric("lbgpsdo_loss_count", "GPS signal loss count reported by the device", "gauge",
               [ ( { 'serial': s }, x['loss_count'] ) for s, x in up ])
        metric("lbgpsdo_output_enabled", "Output driver enabled", "gauge",
               [ ( { 'serial': s, 'output': o }, x['out' + o] ) for s, x in up for o in ( "1", "2" ) ])
        metric("lbgpsdo_output_frequency_hz", "Configured output frequency", "gauge",
               [ ( { 'serial': s, 'output': o }, x['fout' + o] ) for s, x in up for o in ( "1", "2" ) if x['fout' + o] is not None ])
        metric("lbgpsdo_lock_lost_total", "Times the lock was lost since the monitor started", "counter",
               [ ( { 'serial': s }, self.counters.get(s, {}).get('lock_lost', 0) ) for s, x in st ])
        metric("lbgpsdo_last_sample_timestamp_seconds", "Time of the last sample", "gauge",
               [ ( { 'serial': s }, float(x['time']) ) for s, x in st ])
        return "\n".join(lines) + "\n"


def _start_metrics_server(listen, monitor):
    import http.server
    import threading

    host, _, port = listen.rpartition(":")
    host = host.strip("[]") or "127.0.0.1"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] not in ( "/metrics", "/" ):
                self.send_error(404)
                return
            body = monitor.prometheus().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(( host, int(port) ), Handler)
    thread = threading.Thread(target = server.serve_forever, daemon = True)
    thread.start()
    return server


def command_monitor(args):
    monitor = Monitor(serial = args.serial, device = args.device, receiver = args.receiver)
    server = _start_metrics_server(args.listen, monitor) if args.listen else None
    n = 0
    try:
        while True:
            samples, events = monitor.sample()
            n += 1

            if args.prometheus_file:
                _write_text_atomic(args.prometheus_file, monitor.prometheus())

            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            if args.json:
                for e in events:
                    sys.stdout.write(json.dumps(e) + "\n")
                if not args.changes_only:
                    for s in samples:
                        sys.stdout.write(json.dumps(s) + "\n")
            else:
                for e in events:
                    sys.stdout.write("%s %-10s %s\n" % ( stamp, e['serial'], e['message'] ))
                if not args.changes_only:
                    for s in samples:
                        if s.get('up'):
                            rx = ""
                            if 'receiver_answered' in s:
                                if s.get('receiver_data') is False:
                                    # Lock by the PLL and the clock's own flag.
                                    rx = "  RX cannot be asked  %s" % ( "LOCKED" if s['locked'] else "NOT LOCKED" )
                                elif not s['receiver_answered']:
                                    rx = "  RX no answer"
                                else:
                                    rx = "  RX %s" % ( "no fix" if s['fix'] in ( None, "no fix" ) else s['fix'] )
                                    if s['sats_used'] is not None:
                                        rx += " %d sats" % s['sats_used']
                                    if s['time_acc_ns'] is not None:
                                        rx += " tAcc %d ns" % s['time_acc_ns']
                                    rx += "  %s" % ( "LOCKED" if s['locked'] else "NOT LOCKED" )
                            sys.stdout.write("%s %-10s SAT %-8s PLL %-8s loss %d  out1 %s  out2 %s%s\n" % \
                                ( stamp, s['serial'],
                                  "locked" if s['sat_lock'] else "UNLOCKED",
                                  "locked" if s['pll_lock'] else "UNLOCKED",
                                  s['loss_count'],
                                  "%.0f Hz" % s['fout1'] if s['out1'] and s['fout1'] else "off",
                                  "%.0f Hz" % s['fout2'] if s['out2'] and s['fout2'] else "off",
                                  rx ))
                        else:
                            sys.stdout.write("%s %-10s DOWN: %s\n" % ( stamp, s['serial'], s.get('error', "") ))
                if not samples and n == 1:
                    sys.stdout.write("%s no device found, waiting\n" % stamp)
            sys.stdout.flush()

            if args.count and n >= args.count:
                break
            time.sleep(args.interval)
    finally:
        monitor.close()
        if server is not None:
            server.shutdown()

    if args.count:
        states = list(monitor.state.values())
        return 0 if states and all(s.get('locked') for s in states) else 3
    return 0


def _write_text_atomic(path, text):
    import os
    import tempfile
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix = ".lbgpsdo-", dir = directory)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


#
# Doctor
#

UDEV_RULE_DIRS = [ "/etc/udev/rules.d", "/run/udev/rules.d", "/usr/lib/udev/rules.d", "/lib/udev/rules.d" ]


def doctor(receiver = False):
    """
    Check everything needed to use a device and explain what is missing.

    With `receiver`, every device's GPS receiver is also asked for its own
    fix, and GPS lock is judged by that (see `lock_state()`).

    :returns: List of checks, each { 'check', 'status' ('ok'|'warn'|'fail'), 'detail' }.
    :rtype: list of dict
    """

    import os
    import platform
    import re
    checks = []

    def add(check, status, detail):
        checks.append({ 'check': check, 'status': status, 'detail': detail })

    add("python", "ok" if sys.version_info >= ( 3, 9 ) else "warn", "Python %s" % platform.python_version())

    try:
        h = _hid()
        if type(h).__name__ == "SimulatedHid":
            add("hidapi", "ok", "simulated clocks (LBGPSDO_SIMULATE is set), no hardware is used")
        elif isinstance(h, _CythonHidapi):
            add("hidapi", "ok", "python 'hidapi' package (python3-hid) loaded, using its %s module" % h.module.__name__)
        else:
            add("hidapi", "ok", "python 'hid' package and hidapi library loaded")
    except GPSDODeviceError as e:
        add("hidapi", "fail", str(e))
        return checks

    # /lib is a link to /usr/lib on merged-usr systems, look there only once.
    # Match the vendor ID attribute, as "1dd2" also occurs in the partition
    # type GUIDs of other rule files.
    rules = []
    for directory in dict.fromkeys(os.path.realpath(d) for d in UDEV_RULE_DIRS):
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for fn in names:
            path = os.path.join(directory, fn)
            try:
                with open(path) as f:
                    if re.search(r'idVendors?\}\s*==\s*"[^"]*1dd2', f.read(), re.IGNORECASE):
                        rules.append(path)
            except OSError:
                pass
    if rules:
        detail = "found " + ", ".join(rules)
        if "60-sdr-box.rules" in {os.path.basename(path) for path in rules}:
            detail += ". SDR box uses plugdev. Check the effective HID group and mode before adding other rules."
        add("udev rule", "ok", detail)
    elif sys.platform.startswith("linux"):
        add("udev rule", "warn", "no udev rule for vendor 1dd2 found; without it only root can open the device. "
                                 "On a standalone host install 99-lbgpsdo.rules in /etc/udev/rules.d during maintenance.")

    try:
        devices = list(GPSDODevice.enumerate())
    except Exception as e:
        add("devices", "fail", "enumerating HID devices failed: %s" % e)
        return checks

    if not devices:
        add("devices", "warn", "no Leo Bodnar GPS Reference Clock found (USB IDs %s). Check the cable; 'lsusb | grep 1dd2' lists it if the USB side works." %
            ", ".join("%04x:%04x" % u for u in USBIDS))
        return checks

    for dinfo in devices:
        path = dinfo['path'].decode()
        name = "device %s (%s)" % ( dinfo.get('serial_number'), path )
        if _access_denied(path):
            try:
                import grp
                st = os.stat(path)
                group = grp.getgrgid(st.st_gid).gr_name
                mode = oct(st.st_mode & 0o777)
            except (ImportError, KeyError, OSError):
                group, mode = "?", "?"
            add(name, "fail", "no read/write permission (owner group %s, mode %s). Check group membership and local HID policy." % ( group, mode ))
            continue
        try:
            with GPSDODevice(dinfo) as d:
                st = d.read_status()
                d.read_config()
                freq = d.freqplan()[0]
                rec = d.read_receiver() if receiver else None
            ls = lock_state(st, rec)
            add(name, "ok" if ls['locked'] else "warn",
                "%s, firmware %s, GPS flag %s, PLL %s, loss count %d, output 1 %s, output 2 %s" % \
                ( MODELS.get(dinfo['product_id'], "unknown model"),
                  firmware_version(dinfo['release_number']),
                  "locked" if st['sat_lock'] else "NOT locked",
                  "locked" if st['pll_lock'] else "NOT locked",
                  st['loss_count'],
                  ( "%.0f Hz" % freq['fout1'] if freq['fout1'] is not None else "?" ) + ( "" if d.out1 else " (off)" ),
                  ( "%.0f Hz" % freq['fout2'] if freq['fout2'] is not None else "?" ) + ( "" if d.out2 else " (off)" ) ))
            if rec is not None:
                detail = receiver_text(rec)
                if ls['flag_disagrees']:
                    detail += "; " + FLAG_DISAGREES_TEXT
                add("receiver %s" % dinfo.get('serial_number'), "ok" if rec.get('fix_ok') else "warn", detail)
        except GPSDODeviceError as e:
            add(name, "fail", str(e))

    return checks


#
# Receiver survey
#

SKY_SECTORS = ( "N", "NE", "E", "SE", "S", "SW", "W", "NW" )
SKY_ELEVATIONS = ( ( "low (below 20 deg)", 0, 20 ), ( "middle (20 to 50 deg)", 20, 50 ), ( "high (50 deg and up)", 50, 91 ) )
# A sky sector this much weaker than the average is pointed out.
SKY_WEAK_DB = 6


class _Sky(object):
    """
    Signal levels per direction, summed over a survey. Only sectors of the
    sky are kept, never which satellite was where at what time.
    """

    def __init__(self):
        self.az = { name: [ 0, 0, 0 ] for name in SKY_SECTORS }     # readings, C/N0 sum, used
        self.el = { name: [ 0, 0, 0 ] for name, _, _ in SKY_ELEVATIONS }

    def add(self, satellites):
        for x in satellites:
            if not x['cno'] or not 0 <= x['elev'] <= 90:
                continue
            for bucket in ( self.az[SKY_SECTORS[int(( x['azim'] % 360 + 22.5 ) // 45) % 8]],
                            self.el[next(n for n, lo, hi in SKY_ELEVATIONS if lo <= x['elev'] < hi)] ):
                bucket[0] += 1
                bucket[1] += x['cno']
                bucket[2] += 1 if x['used'] else 0

    @staticmethod
    def _rows(table, key):
        return [ { key: name, 'readings': n, 'cno_mean': round(total / n, 1) if n else None,
                   'used_percent': round(100 * used / n) if n else None }
                 for name, ( n, total, used ) in table.items() ]

    def result(self):
        return { 'azimuth': self._rows(self.az, 'sector'), 'elevation': self._rows(self.el, 'band') }


def _stats(values, median = False):
    values = [ v for v in values if v is not None ]
    if not values:
        return None
    result = { 'min': min(values), 'mean': round(sum(values) / len(values), 2), 'max': max(values) }
    if median:
        v = sorted(values)
        result['median'] = v[len(v) // 2] if len(v) % 2 else ( v[len(v) // 2 - 1] + v[len(v) // 2] ) / 2
    return result


def survey_summary(samples, sky = None):
    """
    Summary of survey samples: how often the receiver had a fix, satellites
    and signal levels, clock accuracy, antenna, and notes on what stands out.
    """

    n = len(samples)
    answered = [ x for x in samples if x['answered'] ]
    # Samples where one of the answers is missing: no fix data or no satellite list.
    partial = [ x for x in answered if x['fix_ok'] is None or x['sats_tracked'] is None ]
    def pct(number):
        return round(100 * number / n, 1) if n else None

    def count(xs, key):
        return { v: sum(1 for x in xs if x.get(key) == v) for v in sorted({ x[key] for x in xs if x.get(key) }) }

    fixed = [ x for x in samples if x['fix_ok'] ]
    summary = \
    {
        'samples':            n,
        'duration_s':         round(samples[-1]['elapsed_s'], 1) if samples else 0,
        'receiver_answered':  len(answered),
        'incomplete_answers': len(partial),
        'fix_percent':        pct(len(fixed)),
        'fix_3d_percent':     pct(sum(1 for x in fixed if x['fix'] == "3D")),
        'fix_lost':           sum(1 for a, b in zip(samples, samples[1:]) if a['fix_ok'] and b['fix_ok'] is False),
        'pll_locked_percent': pct(sum(1 for x in samples if x['pll_lock'])),
        'flag_locked_percent': pct(sum(1 for x in samples if x['sat_lock'])),
        'locked_percent':     pct(sum(1 for x in samples if x['locked'])),
        'sats_used':          _stats([ x['sats_used'] for x in answered ]),
        'sats_tracked':       _stats([ x['sats_tracked'] for x in answered ]),
        'cno_used_mean':      _stats([ x['cno_used_mean'] for x in answered ]),
        'cno_best':           max(( x['cno_max'] for x in answered if x['cno_max'] is not None ), default = None),
        'pdop':               _stats([ x['pdop'] for x in fixed ], median = True),
        'time_acc_ns':        _stats([ x['time_acc_ns'] for x in fixed ], median = True),
        'freq_acc_ppb':       _stats([ x['freq_acc_ppb'] for x in fixed ], median = True),
        'antenna':            count(answered, 'antenna'),
        'jamming':            count(answered, 'jamming'),
        'loss_count':         { 'first': samples[0]['loss_count'], 'last': samples[-1]['loss_count'] } if samples else None,
    }
    if sky is not None:
        summary['sky'] = sky

    notes = []
    if n and not answered:
        notes.append("The receiver never answered; this clock may not pass receiver queries through.")
    elif n:
        if partial:
            notes.append("%d of %d samples miss part of the receiver's answer (fix or satellites); another program "
                         "using the clock at the same time can take answers away." % ( len(partial), n ))
        nofix = sum(1 for x in samples if x['fix_ok'] is False)
        if nofix:
            notes.append("The receiver had no valid fix in %d of %d samples." % ( nofix, n ))
        if summary['fix_lost']:
            notes.append("The fix was lost %d times." % summary['fix_lost'])
        if summary['cno_best'] is not None and summary['cno_best'] < SELFTEST_MIN_CNO:
            notes.append("Weak signals (best %d dB-Hz): check the antenna's view of the sky and its cable." % summary['cno_best'])
        bad = { k: v for k, v in summary['antenna'].items() if k != "OK" }
        if bad:
            notes.append("Antenna reported as %s in some samples." % ", ".join("%s (%d)" % kv for kv in bad.items()))
        jam = { k: v for k, v in summary['jamming'].items() if k in ( "warning", "critical" ) }
        if jam:
            notes.append("Jamming indicator %s: a strong signal near 1575 MHz disturbs the receiver." % ", ".join(jam))
    if summary['pll_locked_percent'] is not None and summary['pll_locked_percent'] < 100:
        notes.append("The PLL was unlocked in %d of %d samples." % ( sum(1 for x in samples if not x['pll_lock']), n ))
    if fixed and summary['flag_locked_percent'] == 0:
        notes.append("The clock's own GPS flag said unlocked all the time while the receiver had a fix "
                     "(known fault of some clocks, see README).")
    if sky:
        rows = [ r for r in sky['azimuth'] if r['readings'] >= 3 ]
        total = sum(r['readings'] for r in rows)
        if total:
            mean = sum(r['cno_mean'] * r['readings'] for r in rows) / total
            weak = [ r['sector'] for r in rows if r['cno_mean'] <= mean - SKY_WEAK_DB ]
            if weak:
                notes.append("Signals from %s are %d dB or more below the average: something may block the view there." %
                             ( ", ".join(weak), SKY_WEAK_DB ))
    summary['notes'] = notes
    return summary


def survey(d, duration, interval = 10.0, callback = None, poll_duration = 3.0):
    """
    Ask the receiver for its state every `interval` seconds for `duration`
    seconds and summarise: fix availability, satellites, signal levels per
    sky sector, antenna, and the receiver's time and frequency accuracy.
    Read-only, like `read_receiver()`, and without the position.

    Ctrl-C ends the survey early; the samples so far are summarised.

    :param d: An open :class:`GPSDODevice`.
    :param callback: Called with each sample as it is taken.
    :raises: :class:`GPSDONoReceiverData`: The clock cannot pass receiver
             data on.
    :returns: { 'samples': [...], 'summary': {...} }
    :rtype: dict
    """

    d.require_receiver_data()
    samples = []
    sky = _Sky()
    start = time.monotonic()
    k = 0
    try:
        while True:
            result = d.poll_gps_state(duration = poll_duration, messages = GPSDODevice.RECEIVER_MESSAGES)
            rec = receiver_report(result)
            status = result['status']
            sats = rec.get('satellites') or {}
            ant = rec.get('antenna') or {}
            sat_msg = result['messages'].get("NAV-SVINFO") or result['messages'].get("NAV-SAT")
            if sat_msg:
                sky.add(sat_msg['satellites'])
            sample = \
            {
                'time':          time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                'elapsed_s':     round(time.monotonic() - start, 2),
                'pll_lock':      status['pll_lock'],
                'sat_lock':      status['sat_lock'],
                'loss_count':    status['loss_count'],
                'locked':        lock_state(status, rec)['locked'],
                'answered':      rec['answered'],
                'fix':           rec['fix'],
                'fix_ok':        rec['fix_ok'],
                'sats_used':     sats.get('used'),
                'sats_tracked':  sats.get('tracked'),
                'cno_used_mean': sats.get('cno_used_mean'),
                'cno_max':       sats.get('cno_max'),
                'pdop':          rec.get('pdop') if rec['fix_ok'] else None,
                'antenna':       ant.get('antenna'),
                'jamming':       ant.get('jamming'),
                'time_acc_ns':   rec.get('time_acc_ns'),
                'freq_acc_ppb':  rec.get('freq_acc_ppb'),
            }
            samples.append(sample)
            if callback is not None:
                callback(sample)
            k += 1
            due = start + k * interval
            if due > start + duration:
                break
            time.sleep(max(0.0, due - time.monotonic()))
    except KeyboardInterrupt:
        pass
    return { 'samples': samples, 'summary': survey_summary(samples, sky.result()) }


SURVEY_CSV_FIELDS = ( 'time', 'elapsed_s', 'pll_lock', 'sat_lock', 'locked', 'loss_count', 'answered', 'fix', 'fix_ok',
                      'sats_used', 'sats_tracked', 'cno_used_mean', 'cno_max', 'pdop', 'antenna', 'jamming',
                      'time_acc_ns', 'freq_acc_ppb' )


def _survey_line(x):
    if not x['answered']:
        rx = "receiver did not answer"
    else:
        if x['fix'] is None:
            rx = "no fix answer"
        else:
            rx = "%-7s" % ( "no fix" if x['fix'] == "no fix" else x['fix'] + ( "" if x['fix_ok'] else "?" ) )
        if x['sats_used'] is not None:
            rx += " %2d/%-2d sats" % ( x['sats_used'], x['sats_tracked'] )
        else:
            rx += "  no satellite answer"
        if x['cno_used_mean'] is not None:
            rx += "  %4.1f dB-Hz" % x['cno_used_mean']
        if x['time_acc_ns'] is not None:
            rx += "  tAcc %d ns" % x['time_acc_ns']
        if x['freq_acc_ppb'] is not None:
            rx += "  fAcc %s ppb" % _short_number(x['freq_acc_ppb'])
        if x['antenna'] and x['antenna'] != "OK":
            rx += "  antenna %s" % x['antenna']
    return "%7.1f s  %s  PLL %s  %s\n" % ( x['elapsed_s'], rx, "locked" if x['pll_lock'] else "UNLOCKED",
                                          "LOCKED" if x['locked'] else "NOT LOCKED" )


def _survey_text(summary):
    s = summary
    out = [ "Survey: %d samples over %s s, receiver answered %d%s" % \
            ( s['samples'], s['duration_s'], s['receiver_answered'],
              " (%d incompletely)" % s['incomplete_answers'] if s['incomplete_answers'] else "" ) ]
    if s['samples']:
        out.append("  fix %s %% of the time (3D %s %%), lost %d times; locked %s %%, PLL %s %%, clock's GPS flag %s %%" % \
                   ( s['fix_percent'], s['fix_3d_percent'], s['fix_lost'], s['locked_percent'],
                     s['pll_locked_percent'], s['flag_locked_percent'] ))
    def rng(st, fmt):
        return ( fmt % st['min'] + " / " + fmt % st['mean'] + " / " + fmt % st['max'] ) if st else "-"

    if s['sats_used']:
        out.append("  satellites used    min / mean / max  %s (tracked %s)" % ( rng(s['sats_used'], "%g"), rng(s['sats_tracked'], "%g") ))
    if s['cno_used_mean']:
        out.append("  signal, used ones  min / mean / max  %s dB-Hz, best %s dB-Hz" % ( rng(s['cno_used_mean'], "%.1f"), s['cno_best'] ))
    if s['time_acc_ns']:
        out.append("  time accuracy      min / median / max  %g / %g / %g ns" % \
                   ( s['time_acc_ns']['min'], s['time_acc_ns']['median'], s['time_acc_ns']['max'] ))
    if s['freq_acc_ppb']:
        out.append("  frequency accuracy min / median / max  %s / %s / %s ppb" % \
                   tuple(_short_number(s['freq_acc_ppb'][k]) for k in ( 'min', 'median', 'max' )))
    if s['antenna']:
        out.append("  antenna            %s" % ", ".join("%s %d" % kv for kv in s['antenna'].items()))
    sky = s.get('sky')
    if sky and any(r['readings'] for r in sky['azimuth']):
        out.append("  sky, mean C/N0     " + "  ".join("%s %s" % ( r['sector'], "%.0f" % r['cno_mean'] if r['readings'] else "-" )
                                                    for r in sky['azimuth']))
        out.append("  by elevation       " + "  ".join("%s %s" % ( r['band'].split()[0], "%.0f" % r['cno_mean'] if r['readings'] else "-" )
                                                    for r in sky['elevation']))
    for note in s['notes']:
        out.append("  note: " + note)
    return "\n".join(out) + "\n"


#
# Self-test
#

# Time and frequency accuracy of the receiver above which the self-test
# warns. A u-blox receiver with a good fix reports some 10 to 50 ns and well
# below 1 ppb.
SELFTEST_TIME_ACC_NS = 100
SELFTEST_FREQ_ACC_PPB = 1.0
# Weakest best satellite signal that still counts as a good antenna view.
SELFTEST_MIN_CNO = 30


def selftest(d, reports = 10):
    """
    Read-only check of a clock: USB transfers, status reports, settings,
    frequency plan, PLL lock, receiver, antenna, fix and the receiver's own
    time and frequency accuracy. Nothing is written to the clock or to the
    receiver: the test only reads reports and asks the receiver for its
    current data (UBX requests without payload).

    :param d: An open :class:`GPSDODevice`.
    :param reports: Number of status reports to read.
    :returns: List of checks, each { 'check', 'status' ('ok'|'warn'|'fail'),
              'detail' }, plus 'value' with the measured data where useful.
    :rtype: list of dict
    """

    import os
    import tempfile
    checks = []

    def add(check, status, detail, value = None):
        c = { 'check': check, 'status': status, 'detail': detail }
        if value is not None:
            c['value'] = value
        checks.append(c)

    problem = None
    if not _usable_serial(d.serial):
        problem = "The clock reports no serial number or an unusable one."
    else:
        try:
            _verify_identity(d, _hid())
        except GPSDOIdentityError as e:
            problem = str(e)
    add("device", "warn" if problem else "ok",
        "%s (%04x:%04x), serial %s, firmware %s%s" %
        ( d.model, d.vid, d.pid, d.serial or "(none)", d.firmware,
          ". " + problem if problem else "" ),
        { 'usb_id': "%04x:%04x" % ( d.vid, d.pid ), 'serial': d.serial, 'firmware': d.firmware })

    # Status reports: they must keep coming, and the loss count must not move.
    times = []
    status = []
    start = time.monotonic()
    try:
        for _ in range(reports):
            status.append(d.read_status())
            times.append(time.monotonic())
    except GPSDODeviceError as e:
        add("status reports", "fail", "%d of %d reports arrived: %s" % ( len(status), reports, e ))
        return checks
    span = times[-1] - start
    losses = sorted(set(st['loss_count'] for st in status))
    add("status reports", "ok" if len(losses) == 1 else "warn",
        "%d reports in %.2f s, loss count %s" % ( reports, span, " -> ".join(str(x) for x in losses) ),
        { 'reports': reports, 'seconds': round(span, 3), 'loss_count': losses[-1] })
    pll = [ st['pll_lock'] for st in status ]
    flag = [ st['sat_lock'] for st in status ]
    if all(pll):
        add("PLL lock", "ok", "locked in all %d reports" % reports)
    else:
        add("PLL lock", "fail", "unlocked in %d of %d reports: the outputs are not locked. If it stays unlocked "
                                "although the receiver has a fix, unplug and replug the clock" % ( pll.count(False), reports ))

    # Settings: read twice, both reads must agree, and the plan must be valid.
    try:
        first = d.read_config(update = False)
        second = d.read_config()
    except GPSDODeviceError as e:
        add("settings", "fail", "reading the settings failed: %s" % e)
        return checks
    if first != second:
        add("settings", "fail", "two reads of the settings differ: %s" %
            ", ".join(k for k in first if first[k] != second.get(k)))
    else:
        add("settings", "ok", "read twice, both reads agree")
    plan = d.plan()
    freq = plan['freq']
    outputs = []
    for n in ( "1", "2" ):
        f = freq.get('fout' + n)
        if f is None or ( n == "2" and d.pid == 0x2211 ):
            continue
        outputs.append("output %s %s Hz%s" % ( n, _short_hz(f['value']), "" if getattr(d, 'out' + n) else " (off)" ))
    if plan['valid']:
        add("frequency plan", "ok", "%s, drive %d mA" % ( ", ".join(outputs), plan['config']['level_ma'] ),
            { 'fout1': freq.get('fout1'), 'fout2': freq.get('fout2'), 'level_ma': plan['config']['level_ma'] })
    else:
        add("frequency plan", "fail", "the settings in the clock break PLL limits: %s" %
            "; ".join("%s: %s" % kv for kv in plan['errors'].items()))

    # Backup round trip through a temporary file, without writing the clock.
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix = "lbgpsdo-selftest-", suffix = ".json")
        os.close(fd)
        data = d.asdict()
        data['meta'] = d.backup_meta()
        _write_json_atomic(tmp, data)
        with open(tmp) as f:
            back = config_from_json(json.load(f))
        same = all(back.get(k) == getattr(d, k) for k in CONFIG_KEYS)
        add("backup", "ok" if same else "fail",
            "saved to a temporary file and read back unchanged" if same else "a saved backup reads back different settings")
    except GPSDOIdentityError as e:
        add("backup", "warn", "skipped because the identity could not be verified: %s" % e)
    except (OSError, ValueError, GPSDOConfigurationException) as e:
        add("backup", "fail", "saving or reading a backup failed: %s" % e)
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    # Receiver: version, antenna, fix, satellites, clock accuracy.
    rec = d.read_receiver(version = True)
    if rec.get('receiver_data') is False:
        add("receiver", "warn", "not asked: " + NO_RECEIVER_DATA_TEXT,
            { 'report_length': d.report_length })
    elif not rec['answered']:
        add("receiver", "warn", "no answer to receiver queries; this clock may not pass them through")
    else:
        ver = rec.get('receiver')
        add("receiver", "ok", "u-blox, software %s, hardware %s" % ( ver['sw_version'], ver['hw_version'] ) if ver
                              else "answered", ver)
        ant = rec.get('antenna')
        if ant:
            if ant['antenna'] in ( "short", "open" ):
                level = "fail"
            elif ant['antenna'] == "OK" and ant['jamming'] in ( "ok", "unknown" ):
                level = "ok"
            else:
                level = "warn"
            add("antenna", level, "%s, power %s, jamming indicator %s, noise %d, gain %.1f %%" % \
                ( ant['antenna'], ant['antenna_power'], ant['jamming'], ant['noise'], ant['agc_percent'] ), ant)
        if rec['fix_ok'] is not None:
            if rec['fix_ok']:
                text = "%s fix, valid" % rec['fix']
            else:
                text = ( "no fix" if rec['fix'] == "no fix" else "%s fix, not valid" % rec['fix'] ) + \
                       ": the outputs are not steered by GPS"
            add("fix", "ok" if rec['fix_ok'] and rec['fix'] == "3D" else "warn", text,
                { 'fix': rec['fix'], 'fix_ok': rec['fix_ok'], 'num_sv': rec.get('num_sv'), 'pdop': rec.get('pdop') })
        sats = rec.get('satellites')
        if sats:
            best = sats.get('cno_max') or 0
            add("satellites", "ok" if sats['used'] >= 4 and best >= SELFTEST_MIN_CNO else "warn",
                "%d of %d used, %sbest %d dB-Hz%s" % \
                ( sats['used'], sats['tracked'],
                  "%.1f dB-Hz on average for the used ones, " % sats['cno_used_mean']
                  if sats.get('cno_used_mean') is not None else "", best,
                  "" if best >= SELFTEST_MIN_CNO else "; weak signals: check the antenna's view of the sky and its cable" ),
                sats)
        tacc, facc = rec.get('time_acc_ns'), rec.get('freq_acc_ppb')
        if tacc is not None or facc is not None:
            good = ( tacc is None or tacc <= SELFTEST_TIME_ACC_NS ) and ( facc is None or facc <= SELFTEST_FREQ_ACC_PPB )
            parts = []
            if tacc is not None:
                parts.append("time +-%d ns" % tacc)
            if facc is not None:
                parts.append("frequency +-%s ppb" % _short_number(facc))
                f1 = freq.get('fout1')
                if f1:
                    parts.append("+-%s Hz at %s Hz" % ( "%.2g" % ( f1['value'] * facc * 1e-9 ), _short_hz(f1['value']) ))
            add("reference accuracy", "ok" if good else "warn",
                "receiver's own estimate: %s. The outputs follow the receiver through the PLL; their real error "
                "is best measured against another reference" % ", ".join(parts),
                { 'time_acc_ns': tacc, 'freq_acc_ppb': facc })

    ls = lock_state(status[-1], rec)
    if ls['flag_disagrees']:
        add("GPS flag", "warn", "the clock reports GPS %s, its receiver %s. %s" % \
            ( "locked" if status[-1]['sat_lock'] else "unlocked",
              "has a fix" if rec['fix_ok'] else "has no fix",
              "Known fault of some clocks (LBE-1418 with u-blox 7, firmware 1.17); judge lock by the receiver and the PLL"
              if rec['fix_ok'] else "The receiver has no fix; the clock may be in holdover" ))
    else:
        add("GPS flag", "ok" if all(flag) else "warn",
            "locked in all reports" if all(flag) else "unlocked in %d of %d reports" % ( flag.count(False), reports ))
    add("lock", "ok" if ls['locked'] else "warn",
        ( "locked: PLL locked and GPS by the %s" if ls['locked'] else "NOT locked (PLL %s, GPS by the %s)" ) %
        ( ( ls['gps_from'], ) if ls['locked'] else ( "locked" if status[-1]['pll_lock'] else "unlocked", ls['gps_from'] ) ),
        ls)
    return checks


def _short_hz(hz):
    return ( "%.6f" % hz ).rstrip("0").rstrip(".")


def command_selftest(args):
    results = []
    for d in GPSDODevice.openall(serial = args.serial, device = args.device):
        with d:
            results.append({ 'serial': d.serial, 'path': d.path, 'checks': selftest(d, reports = args.reports) })
    if args.json:
        _emit_json(results)
    else:
        for r in results:
            sys.stdout.write("Self-test of %s (%s), nothing is written to the clock\n" % ( r['serial'], r['path'] ))
            for c in r['checks']:
                sys.stdout.write("[%-4s] %-19s %s\n" % ( c['status'].upper(), c['check'], c['detail'] ))
            fails = sum(c['status'] == "fail" for c in r['checks'])
            warns = sum(c['status'] == "warn" for c in r['checks'])
            sys.stdout.write("%s: %d failed, %d warnings\n\n" % ( "FAILED" if fails else "PASSED", fails, warns ))
    worst = [ c['status'] for r in results for c in r['checks'] ]
    if "fail" in worst:
        return 1
    if args.strict and "warn" in worst:
        return 3
    return 0


def command_doctor(args):
    checks = doctor(receiver = args.receiver)
    if args.json:
        _emit_json(checks)
    else:
        for c in checks:
            sys.stdout.write("[%-4s] %-28s %s\n" % ( c['status'].upper(), c['check'], c['detail'] ))
    return 1 if any(c['status'] == "fail" for c in checks) else 0



#
# Command Callbacks
#
# Every command returns the process exit code. Errors are raised as
# exceptions and turned into messages (or JSON) by `main()`.
#

def _emit_json(data):
    json.dump(data, sys.stdout, indent = 2, sort_keys = False)
    sys.stdout.write("\n")


def _write_device(d, args):
    """
    Write configuration to the device unless --pretend is given.

    Returns a dict describing what happened, for JSON output.
    """

    result = { 'written': False }
    if getattr(args, 'pretend', False):
        return result

    d.write(ignore_freq_limits = args.ignore_freq_limits)
    result['written'] = True

    if getattr(args, 'verify', False):
        # Give the device time to apply the new settings before reading back.
        time.sleep(0.1)
        diff = d.verify()
        result['verified'] = not diff
        result['mismatch'] = { k: { 'expected': a, 'device': b } for k, ( a, b ) in diff.items() }
        if diff:
            raise GPSDODeviceError("Read back differs from written configuration: %s" %
                ", ".join("%s expected %s, device has %s" % ( k, a, b ) for k, ( a, b ) in diff.items()))

    return result


def _report_fields(device, backend):
    """Collect only allowlisted data. Never include backend messages or receiver payloads."""
    import platform

    simulated = type(backend).__name__ == "SimulatedHid"
    if simulated:
        driver = "simulator"
    elif isinstance(backend, _CythonHidapi):
        driver = "hidapi (hidraw)" if backend.module.__name__ == "hidraw" else "hidapi"
    else:
        driver = "hid"
    result = {
        'version': __version__,
        'utc': time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        'os': platform.system(),
        'architecture': platform.machine(),
        'backend': driver,
        'simulated': simulated,
        'model': MODELS[device.pid],
        'firmware': device.firmware,
        'status': None,
        'settings': None,
        'errors': [],
    }
    try:
        status = device.read_status()
        result['status'] = {
            'pll_lock': status['pll_lock'],
            'clock_gps_flag': status['sat_lock'],
            'loss_count': status['loss_count'],
            'report_bytes': device.report_length,
        }
    except GPSDODeviceError:
        result['errors'].append("Status read failed")
    try:
        config = device.read_config(update = False)
        g = GPSDO()
        g.update(**config)
        plan = g.plan()
        result['settings'] = {
            'oscillator_hz': plan['freq']['fosc']['value'],
            'restore_limit_errors': sorted(plan['errors']),
        }
    except GPSDOConfigurationException:
        result['errors'].append("Invalid clock settings")
    except GPSDODeviceError:
        result['errors'].append("Settings read failed")
    return result


def command_report(args):
    """Passive report for one classic or Mini clock. Do not poll the receiver."""
    try:
        with GPSDODevice.open(serial = args.serial, device = args.device) as device:
            report = _report_fields(device, _hid())
    except GPSDOAmbiguous:
        report = { 'errors': ["Select one clock using --serial or --device"] }
    except GPSDONotFound:
        report = { 'errors': ["No matching classic or Mini clock found."] }
    except Exception:
        # Enumeration, open and close errors can contain serials, USB paths
        # and local library paths. Keep them out of shareable reports.
        report = { 'errors': ["Cannot access clock. Check the connection and HID permissions locally."] }
    report['ok'] = not report['errors']
    if args.json:
        _emit_json(report)
    else:
        if 'model' in report:
            source = "SIMULATION" if report['simulated'] else "USB"
            print("[%(utc)s] lbgpsdo %(version)s | %(os)s %(architecture)s | %(backend)s" % report)
            print("%s | %s | firmware %s" % (source, report['model'], report['firmware']))
            if report['status']:
                st = report['status']
                print("PLL %s | clock GPS flag %s | losses %d | status report %d bytes" %
                      ("locked" if st['pll_lock'] else "unlocked",
                       "set" if st['clock_gps_flag'] else "clear", st['loss_count'], st['report_bytes']))
            if report['settings']:
                settings = report['settings']
                print("Calculated oscillator %.3f GHz | restore limit errors %s" %
                      (settings['oscillator_hz'] / 1e9, ", ".join(settings['restore_limit_errors']) or "none"))
        for error in report['errors']:
            print(error)
    return 0 if report['ok'] else 1


def command_list(args):
    devices = []
    for d in GPSDODevice.enumerate():
        devices.append(
        {
            'usb_id':  "%04x:%04x" % ( d['vendor_id'], d['product_id'] ),
            'path':    d['path'].decode(),
            'serial':  d.get('serial_number'),
            'product': d['product_string'],
            'model':   MODELS.get(d['product_id'], "unknown"),
        })

    if args.json:
        _emit_json(devices)
        return 0

    for d in devices:
        sys.stdout.write("%s %-16s  %s  %s\n" % ( d['usb_id'], d['path'], d['serial'], d['product'] ))
    return 0


def command_status(args):
    infos = []
    for d in GPSDODevice.openall(serial = args.serial, device = args.device):
        with d:
            info = d.info(config = False)
            if args.receiver:
                rec = d.read_receiver()
                ls = lock_state(info['status'], rec)
                info['receiver'] = rec
                info['status'].update(locked = ls['locked'], gps_from = ls['gps_from'],
                                      flag_disagrees = ls['flag_disagrees'])
            infos.append(info)

    if args.json:
        _emit_json(infos)
    else:
        for i in infos:
            st = i['status']
            sys.stdout.write("%-8s  %s: SAT %-8s  PLL %-8s  Loss: %d\n" % \
                (
                    i['serial'],
                    i['path'],
                    "locked" if st['sat_lock'] else "unlocked",
                    "locked" if st['pll_lock'] else "unlocked",
                    st['loss_count'],
                ))
            if 'receiver' in i:
                sys.stdout.write("%-8s  receiver: %s\n" % ( "", receiver_text(i['receiver']) ))
                if st['flag_disagrees']:
                    sys.stdout.write("%-8s  note: %s\n" % ( "", FLAG_DISAGREES_TEXT ))
                sys.stdout.write("%-8s  %s\n" % ( "", "LOCKED" if st['locked'] else "NOT LOCKED" ))

    if args.check:
        # Exit code for monitoring: 0 all locked, 3 a device is not locked,
        # 1 no device found.
        if not infos:
            return 1
        return 0 if all(i['status']['locked'] for i in infos) else 3
    return 0


def command_detail(args):
    first = True
    infos = []
    for d in GPSDODevice.openall(serial = args.serial, device = args.device):
        with d:
            if args.json:
                infos.append(d.info())
                continue
            d.read()
            if first:
                first = False
            else:
                sys.stdout.write("\n\n")
            sys.stdout.write(d.infotext())

    if args.json:
        _emit_json(infos)
    return 0


def command_modify(args):
    with GPSDODevice.open(serial = args.serial, device = args.device, only_clock = args.only_clock) as d:
        d.read()
        d.update(**parser_get_config(args))
        if not args.json:
            sys.stdout.write(d.infotext(show_status = args.show_status, show_freq = args.show_freq))
        result = _write_device(d, args)
        if args.json:
            _emit_json(dict(d.plan(), **result))
    return 0


def _store_config(d, path, ignore_freq_limits, binding = None):
    """
    Write the configuration of `d` (with device details if it is a device)
    to `path`, or to stdout if `path` is "-".
    """

    data = d.asdict(ignore_freq_limits = ignore_freq_limits)
    if isinstance(d, GPSDODevice):
        data['meta'] = d.backup_meta()
    elif binding:
        data['meta'] = binding
    if path == "-":
        _emit_json(data)
    else:
        _write_json_atomic(path, data)
    warning = data.get('meta', {}).get('restore_warning')
    if warning:
        sys.stderr.write("Backup warning: %s\n" % warning)


def check_backup_target(meta, serial, usb_id, migrate = False):
    """Guard device-bound files while retaining portable, older configurations."""
    if not isinstance(meta, dict):
        raise GPSDOConfigurationException({ 'file': "Invalid backup metadata." })
    if 'usb_id' in meta and meta['usb_id'] != usb_id:
        raise GPSDOConfigurationException({ 'file': "Backup is for a different USB model." })
    if 'serial' in meta and meta['serial'] != serial and not (migrate and meta.get('usb_id') == usb_id):
        raise GPSDOConfigurationException({
            'file': "Backup belongs to another clock. For an intentional same-model migration, "
                    "use restore --serial TARGET --allow-different-clock (or --only-clock instead "
                    "of --serial if the target reports no usable serial)."
        })


def _retain_binding(binding, meta):
    """Offline plan exports retain the source identity, without stale plan fields."""
    if not isinstance(meta, dict):
        raise GPSDOConfigurationException({ 'file': "Invalid backup metadata." })
    for key in ('serial', 'usb_id'):
        if key in meta:
            if key in binding and binding[key] != meta[key]:
                raise GPSDOConfigurationException({ 'file': "Conflicting backup identities." })
            binding[key] = meta[key]


def _load_config(fileobj, d = None, migrate = False, binding = None):
    """Read a configuration file and check its identity when writing to a clock."""

    try:
        data = json.load(fileobj)
    except ValueError as e:
        raise GPSDOConfigurationException({ 'file': "%s is not valid JSON: %s" % ( getattr(fileobj, 'name', "input"), e ) })
    config = config_from_json(data)
    if isinstance(d, GPSDODevice):
        check_backup_target(data.get('meta', {}), d.serial, "%04x:%04x" % ( d.vid, d.pid ), migrate)
    elif binding is not None:
        _retain_binding(binding, data.get('meta', {}))
    return config


def command_backup(args):
    with GPSDODevice.open(serial = args.serial, device = args.device) as d:
        d.read()
        if args.output_file != "-":
            sys.stdout.write(d.infotext(show_status = args.show_status, show_freq = args.show_freq))
        _store_config(d, args.output_file, args.ignore_freq_limits)
    return 0


def command_restore(args):
    if args.allow_different_clock and not (args.serial or args.only_clock):
        raise GPSDOConfigurationException({ 'serial': "--allow-different-clock requires the target --serial, or "
                                                      "--only-clock for a clock without a usable serial." })
    with GPSDODevice.open(serial = args.serial, device = args.device, only_clock = args.only_clock) as d:
        d.read()
        d.update(**_load_config(args.input_file, None if args.pretend else d, args.allow_different_clock))
        if not args.json:
            sys.stdout.write(d.infotext(show_status = False, show_freq = args.show_freq))
        result = _write_device(d, args)
        if args.json:
            _emit_json(dict(d.plan(), **result))
    return 0


def command_identify(args):
    with GPSDODevice.open(serial = args.serial, device = args.device, only_clock = args.only_clock) as d:
        d.identify(args.out)
        if args.seconds:
            time.sleep(args.seconds)
            d.identify(0)
    return 0


def _analyze_like(args, apply, preset_meta = None):
    """
    Shared flow of `analyze` and `compute`: load the configuration from a
    device or file, change it with `apply(d)`, show it and store it.
    """

    use_device = args.input_device or args.output_device
    d = GPSDODevice.open(serial = args.serial, device = args.device, only_clock = args.only_clock) if use_device else GPSDO()

    binding = {}
    try:
        if not use_device and preset_meta is not None:
            _retain_binding(binding, preset_meta)
        if args.input_device:
            d.read()
        elif args.input_file:
            target = None if getattr(args, "pretend", False) else d
            d.update(**_load_config(args.input_file, target, binding = binding))

        extra = apply(d) or {}

        if not args.json:
            sys.stdout.write(d.infotext(show_status = False))

        result = { 'written': False }
        if args.output_device:
            result = _write_device(d, args)
        elif args.output_file and not getattr(args, 'pretend', False):
            _store_config(d, args.output_file, args.ignore_freq_limits, binding)
            result['file'] = args.output_file

        if args.json:
            _emit_json(dict(d.plan(), **extra, **result))

        return 0 if d.freqplan(ignore_freq_limits = args.ignore_freq_limits)[2] is False else 2
    finally:
        if use_device:
            d.close()


def command_analyze(args):
    return _analyze_like(args, lambda d: d.update(**parser_get_config(args)))


def command_compute(args):
    def apply(d):
        fin = args.fin if args.fin is not None else (d.fin if args.keep_fin else None)
        if args.keep_fin and fin is None:
            raise GPSDOConfigurationException({ 'fin': "--keep-fin needs a configuration loaded with -I or -i." })
        d.compute(args.f1, args.f2, fin = fin)
        d.update(out1 = True)
        if args.f2 is not None:
            d.update(out2 = True)
        if args.level is not None:
            d.update(level = GPSDO.LEVEL_VALUE[args.level])
        return {}

    return _analyze_like(args, apply)


def command_preset(args):
    if args.action == 'list':
        presets = list_presets()
        if args.json:
            _emit_json(presets)
        else:
            for name, p in sorted(presets.items()):
                if 'error' in p:
                    text = "unreadable: %s" % p['error']
                elif 'f1' in p:
                    text = p.get('description') or "f1 %s Hz%s" % ( p['f1'], ", f2 %s Hz" % p['f2'] if p.get('f2') else "" )
                else:
                    text = p.get('description') or "saved configuration"
                sys.stdout.write("%-12s %-8s %s\n" % ( name, "builtin" if p['source'] == "builtin" else "user", text ))
            sys.stdout.write("\nUser presets are read from %s\n" % preset_dir())
        return 0

    if not args.name:
        raise GPSDOConfigurationException({ 'preset': "The %s action needs a preset name." % args.action })

    if args.action == 'save':
        _valid_preset_name(args.name)
        with GPSDODevice.open(serial = args.serial, device = args.device) as d:
            d.read()
            data = d.asdict(ignore_freq_limits = args.ignore_freq_limits)
            data['meta'] = d.backup_meta()
        if args.description:
            data['description'] = args.description
        path = save_preset(args.name, data)
        if args.json:
            _emit_json({ 'ok': True, 'preset': args.name, 'file': path })
        else:
            sys.stdout.write("Saved preset %s to %s\n" % ( args.name, path ))
        return 0

    preset = load_preset(args.name)

    if args.action == 'show':
        g = GPSDO()
        apply_preset(g, preset)
        if args.json:
            _emit_json(dict(g.plan(), preset = preset))
        else:
            sys.stdout.write("Preset %s: %s\n\n" % ( args.name, preset.get('description', "") ))
            sys.stdout.write(g.infotext())
        return 0

    # apply
    def apply(d):
        apply_preset(d, preset)
    return _analyze_like(args, apply, preset.get('meta', {}))


def command_gps(args):
    if args.survey is not None:
        return command_gps_survey(args)
    with GPSDODevice.open(serial = args.serial, device = args.device) as d:
        if args.enable_stream or args.version or args.poll:
            d.require_receiver_data()
        if args.enable_stream:
            if d.pid != 0x2211 and not args.force:
                raise GPSDODeviceError(
                    "--enable-stream is only known to work on the LBE-Mini "
                    "(1dd2:2211). Add --force to try it on this %s." % d.model)
            d.enable_gps_stream()
        if args.version:
            d.poll_gps_version()

        def show(msg):
            if args.json:
                sys.stdout.write(json.dumps(msg) + "\n")
            else:
                sys.stdout.write(_format_ubx(msg))
            sys.stdout.flush()

        duration = None if args.follow else args.duration
        callback = show if (args.follow or not args.json) else None
        if args.poll:
            result = d.poll_gps_state(duration = args.duration, callback = callback)
        else:
            result = d.read_gps(duration = duration, callback = callback)

        if args.json and not args.follow:
            _emit_json(result)
        elif not args.json:
            st = result['stats']
            sys.stdout.write("Reports: %d, with UBX data: %d, messages: %d, checksum errors: %d\n" % \
                ( st['reports'], st['ubx_reports'], st['messages'], st['checksum_errors'] ))
            if st['reports'] and not st['ubx_reports']:
                if d.report_length is not None and d.report_length < d.RECEIVER_DATA_MIN_REPORT:
                    sys.stdout.write("The device sent no GPS data: %s.\n" % NO_RECEIVER_DATA_TEXT)
                else:
                    sys.stdout.write("The device sent no GPS data. See README (gps command) about --enable-stream.\n")
    return 0


def command_gps_survey(args):
    if args.survey <= 0 or args.interval <= 0:
        raise GPSDOConfigurationException({ 'survey': "--survey and --interval need a positive number of seconds." })
    csv_file = writer = None
    if args.csv:
        import csv
        csv_file = open(args.csv, "w", newline = "")
        writer = csv.DictWriter(csv_file, fieldnames = SURVEY_CSV_FIELDS, extrasaction = "ignore")
        writer.writeheader()

    def show(sample):
        if writer is not None:
            writer.writerow(sample)
            csv_file.flush()
        if not args.json:
            sys.stdout.write(_survey_line(sample))
            sys.stdout.flush()

    try:
        with GPSDODevice.open(serial = args.serial, device = args.device) as d:
            d.require_receiver_data()
            if not args.json:
                sys.stdout.write("Surveying %s for %g s, a sample every %g s (Ctrl-C ends early). "
                                 "Read-only, the position is not recorded.\n" % ( d.serial, args.survey, args.interval ))
            result = survey(d, args.survey, interval = args.interval, callback = show, poll_duration = args.duration)
    finally:
        if csv_file is not None:
            csv_file.close()

    if args.json:
        _emit_json(result)
    else:
        sys.stdout.write("\n" + _survey_text(result['summary']))
    return 0


def _format_ubx(msg):
    t = msg['type']
    if t == "NAV-PVT":
        return "%s  %-8s sats %2d  lat %+.6f  lon %+.6f  alt %.1f m  tAcc %d ns\n" % \
            ( msg['utc'], msg['fix'], msg['num_sv'], msg['lat'], msg['lon'], msg['alt_msl_m'], msg['time_acc_ns'] )
    if t in ( "NAV-SAT", "NAV-SVINFO" ):
        used = sum(1 for s in msg['satellites'] if s['used'])
        best = sorted(( s['cno'] for s in msg['satellites'] ), reverse = True)[:4]
        tracked = sum(1 for s in msg['satellites'] if s['cno'] > 0)
        return "satellites: %d tracked, %d used, best C/N0 %s dBHz\n" % ( tracked, used, best )
    if t == "NAV-CLOCK":
        return "receiver clock: bias %d ns  drift %d ns/s  tAcc %d ns  fAcc %d ps/s\n" % \
            ( msg['clock_bias_ns'], msg['clock_drift_nsps'], msg['time_acc_ns'], msg['freq_acc_psps'] )
    if t == "NAV-STATUS":
        return "fix status: %s  ok %s  time to first fix %.1f s\n" % ( msg['fix'], msg['fix_ok'], msg['ttff_ms'] / 1000 )
    if t == "NAV-DOP":
        return "DOP: geometric %.2f  position %.2f  time %.2f\n" % ( msg['gdop'], msg['pdop'], msg['tdop'] )
    if t == "NAV-TIMEUTC":
        return "UTC %s  accuracy %d ns  valid %s\n" % ( msg['utc'], msg['time_acc_ns'], msg['utc_valid'] )
    if t == "MON-VER":
        return "u-blox receiver: SW %s  HW %s  %s\n" % ( msg['sw_version'], msg['hw_version'], " | ".join(msg['extensions']) )
    if t == "MON-HW":
        return "antenna: %s, power %s  noise %d  gain %.1f %%  jamming %s\n" % \
            ( msg['antenna'], msg['antenna_power'], msg['noise'], msg['agc_percent'], msg['jamming'] )
    return "%s (%d bytes)\n" % ( t, len(msg.get('payload', "")) // 2 )


def command_pll(args):
    sys.stdout.write(GPSDO().plltext())
    return 0



#
# Command Line Parser Helper Functions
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


def parser_add_only_clock(p):
    p.add_argument(
        '--only-clock',
        dest = 'only_clock',
        action = 'store_true',
        help = "Allow changes to a clock without a usable serial number (missing or all zeros) "
               "while it is the only connected clock of its model")


def parser_add_input(p, required = False):
    p.add_argument(
        '-i', '--input-file',
        required = required,
        dest = 'input_file',
        metavar = 'FILE',
        type = argparse.FileType('r'),
        help = "Input configuration file")


def parser_add_multiinput(p):
    parser_multiinput = p.add_argument_group(
        title = "Input options")

    parser_multiinput = parser_multiinput.add_mutually_exclusive_group()

    parser_add_input(parser_multiinput)
    
    parser_multiinput.add_argument(
        '-I', '--input-device',
        dest = 'input_device',
        action = 'store_true',
        help = "Read configuration from device")


def parser_add_output(p, required = False):
    # A path, not an open file: the file is only written (atomically) once
    # the configuration was read and checked, so a failure never truncates
    # an existing backup.
    p.add_argument(
        '-o', '--output-file',
        required = required,
        dest = 'output_file',
        metavar = 'FILE',
        help = "Output configuration file (- for stdout)")


def parser_add_multioutput(p):
    parser_multioutput = p.add_argument_group(
        title = "Output options")

    parser_add_output(parser_multioutput)
    
    parser_multioutput.add_argument(
        '-O', '--output-device',
        dest = 'output_device',
        action = 'store_true',
        help = "Write configuration to device")


def parser_add_config(p):
    parser_config = p.add_argument_group(
        title = "Configuration")

    parser_config.add_argument(
        '--fin',
        dest = 'fin',
        metavar = 'HZ',
        type = int,
        help = "GPS reference frequency")

    parser_config.add_argument(
        '--n3',
        dest = 'n3',
        metavar = 'N',
        type = int,
        help = "Input divider factor")

    parser_config.add_argument(
        '--n2-hs',
        dest = 'n2_hs',
        metavar = 'N',
        type = int,
        help = "Feedback divider factor (high speed)")

    parser_config.add_argument(
        '--n2-ls',
        dest = 'n2_ls',
        metavar = 'N',
        type = int,
        help = "Feedback divider factor (low speed)")

    parser_config.add_argument(
        '--n1-hs',
        dest = 'n1_hs',
        metavar = 'N',
        type = int,
        help = "Output divider factor (high speed)")

    parser_config.add_argument(
        '--nc1-ls',
        dest = 'nc1_ls',
        metavar = 'N',
        type = int,
        help = "Output 1 divider factor (low speed)")

    parser_config.add_argument(
        '--nc2-ls',
        dest = 'nc2_ls',
        metavar = 'N',
        type = int,
        help = "Output 2 divider factor (low speed)")

    parser_config.add_argument(
        '--skew',
        dest = 'skew',
        metavar = 'N',
        type = int,
        help = "Output 2 clock skew")

    parser_config.add_argument(
        '--bw',
        dest = 'bw',
        metavar = 'MODE',
        type = int,
        help = "Bandwidth mode")

    output1 = parser_config.add_mutually_exclusive_group()
    output1.add_argument(
        '--enable-out1',
        dest = 'out1',
        action = 'store_const',
        const = True,
        help = "Enable output 1")

    output1.add_argument(
        '--disable-out1',
        dest = 'out1',
        action = 'store_const',
        const = False,
        help = "Disable output 1")

    output2 = parser_config.add_mutually_exclusive_group()
    output2.add_argument(
        '--enable-out2',
        dest = 'out2',
        action = 'store_const',
        const = True,
        help = "Enable output 2")

    output2.add_argument(
        '--disable-out2',
        dest = 'out2',
        action = 'store_const',
        const = False,
        help = "Disable output 2")

    parser_config.add_argument(
        '--level',
        dest = 'level',
        metavar = 'CURRENT',
        type = int,
        choices = [ 8, 16, 24, 32 ],
        help = "Output drive level in mA")


def parser_add_pretend(p):
    p.add_argument(
        '-p', '--pretend',
        dest = 'pretend',
        action = 'store_true',
        help = "Don't modify device configuration")


def parser_add_show_status(p):
    p.add_argument(
        '-S', '--show-status',
        dest = 'show_status',
        action = 'store_true',
        help = "Show device status")


def parser_add_show_freq(p):
    p.add_argument(
        '-F', '--show-freq',
        dest = 'show_freq',
        action = 'store_true',
        help = "Show frequency plan")


def parser_add_ignore_freq_limits(p):
    p.add_argument(
        '--ignore-freq-limits',
        action = 'store_true',
        help = "Ignore frequency limits specified in the datasheet")


def parser_get_config(args):
    result = {}
    for attr in [ 'fin', 'n3', 'n2_hs', 'n2_ls', 'n1_hs', 'nc1_ls', 'nc2_ls', 'skew', 'bw', 'out1', 'out2' ]:
        result[attr] = getattr(args, attr, None)

    level = getattr(args, 'level', None)
    if level is not None:
        result['level'] = GPSDO.LEVEL_VALUE[level]

    return result


def parser_add_receiver(p):
    p.add_argument(
        '-r', '--receiver',
        action = 'store_true',
        help = "Also ask the GPS receiver for its own fix, satellites and clock accuracy "
               "(never the position) and judge GPS lock by that fix. Use it on clocks "
               "whose own GPS flag is wrong")


def parser_add_json(p):
    p.add_argument(
        '-j', '--json',
        dest = 'json',
        action = 'store_true',
        help = "Write machine readable JSON to stdout")


def parser_add_verify(p):
    # Allow main() to report opposing flags in the requested output format.
    p.exit_on_error = False
    p = p.add_mutually_exclusive_group()
    p.add_argument(
        '--verify',
        dest = 'verify',
        action = 'store_true',
        default = True,
        help = "Read the configuration back after writing and fail if it differs (default)")

    p.add_argument(
        '--no-verify',
        dest = 'verify',
        action = 'store_false',
        help = "Don't read the configuration back after writing")


#
# Command Line Parser Definition
#

def build_parser():
    parser = argparse.ArgumentParser(
        exit_on_error = False,
        description = "Configuration utility for Leo Bodnar GPS Reference Clocks "
                      "(dual output LBE-1418 family and Mini).")

    parser.add_argument(
        '--version',
        action = 'version',
        version = "%(prog)s " + __version__)

    subparsers = parser.add_subparsers()


    parser_list = subparsers.add_parser(
        'list',
        aliases = [ 'l' ],
        help = "List devices")

    parser_add_json(parser_list)
    parser_list.set_defaults(func = command_list)


    parser_status = subparsers.add_parser(
        'status',
        aliases = [ 's' ],
        help = "Show lock status of a device")

    parser_add_device(parser_status)
    parser_add_json(parser_status)
    parser_status.add_argument(
        '--check',
        action = 'store_true',
        help = "Exit with code 3 unless every device is locked (1 if no device): "
               "PLL lock plus the GPS flag, or with --receiver the receiver's fix")
    parser_add_receiver(parser_status)
    parser_status.set_defaults(func = command_status)


    parser_detail = subparsers.add_parser(
        'detail',
        aliases = [ 'd' ],
        help = "Show details of a device")

    parser_add_device(parser_detail)
    parser_add_json(parser_detail)
    parser_detail.set_defaults(func = command_detail)

    # Subparsers may call error() directly even with exit_on_error=False.
    # Route those failures through main without echoing the original tokens.
    def private_error(message):
        raise argparse.ArgumentError(None, "Invalid diagnostic arguments")

    parser_report = subparsers.add_parser(
        'report', help = "Read a diagnostic summary without identifiers or receiver queries")
    parser_report.error = private_error
    parser_add_device(parser_report)
    parser_add_json(parser_report)
    parser_report.set_defaults(func = command_report)


    parser_inspect = subparsers.add_parser(
        'inspect-backup',
        help = "Check a settings backup offline without accessing a clock")
    parser_inspect.error = private_error
    parser_inspect.add_argument('file', metavar='FILE', help="JSON backup file, or - for standard input")
    parser_add_json(parser_inspect)
    parser_inspect.set_defaults(func = command_inspect_backup)


    parser_modify = subparsers.add_parser(
        'modify',
        aliases = [ 'm' ],
        help = "Change configuration of a single device")

    parser_add_device(parser_modify)
    parser_add_only_clock(parser_modify)
    parser_add_pretend(parser_modify)
    parser_add_show_status(parser_modify)
    parser_add_show_freq(parser_modify)
    parser_add_config(parser_modify)
    parser_add_ignore_freq_limits(parser_modify)
    parser_add_verify(parser_modify)
    parser_add_json(parser_modify)
    parser_modify.set_defaults(func = command_modify)


    parser_backup = subparsers.add_parser(
        'backup',
        aliases = [ 'b' ],
        help = "Save configuration of a device")

    parser_add_device(parser_backup)
    parser_add_show_status(parser_backup)
    parser_add_show_freq(parser_backup)
    parser_add_ignore_freq_limits(parser_backup)
    parser_add_output(parser_backup, required = True)
    parser_backup.set_defaults(func = command_backup, json = False)


    parser_restore = subparsers.add_parser(
        'restore',
        aliases = [ 'r' ],
        help = "Restore configuration of a device")

    parser_add_device(parser_restore)
    parser_add_only_clock(parser_restore)
    parser_add_pretend(parser_restore)
    parser_add_show_freq(parser_restore)
    parser_add_ignore_freq_limits(parser_restore)
    parser_add_input(parser_restore, required = True)
    parser_add_verify(parser_restore)
    parser_add_json(parser_restore)
    parser_restore.add_argument(
        '--allow-different-clock', action = 'store_true',
        help = "Allow a different backup serial for a same-model migration. Requires the target --serial, "
               "or --only-clock if the target reports no usable serial.")
    parser_restore.set_defaults(func = command_restore)


    parser_identify = subparsers.add_parser(
        'identify',
        aliases = [ 'i' ],
        help = "Identify output channel of a device")

    parser_add_device(parser_identify)
    parser_add_only_clock(parser_identify)

    parser_identify_output = parser_identify.add_mutually_exclusive_group(required = True)

    parser_identify_output.add_argument(
        '--off',
        dest = 'out',
        action = 'store_const',
        const = 0,
        help = "Disable Identification")

    parser_identify_output.add_argument(
        '--out1',
        dest = 'out',
        action = 'store_const',
        const = GPSDODevice.OUTPUT1,
        help = "Channel 1")

    parser_identify_output.add_argument(
        '--out2',
        dest = 'out',
        action = 'store_const',
        const = GPSDODevice.OUTPUT2,
        help = "Channel 2")

    parser_identify.add_argument(
        '--seconds',
        type = float,
        metavar = 'S',
        help = "Blink for S seconds, then stop (default: keep blinking until --off)")

    parser_identify.set_defaults(func = command_identify, json = False)


    parser_analyze = subparsers.add_parser(
        'analyze',
        aliases = [ 'a' ],
        help = "Analyze a configuration")

    parser_add_device(parser_analyze)
    parser_add_only_clock(parser_analyze)
    parser_add_multiinput(parser_analyze)
    parser_add_multioutput(parser_analyze)
    parser_add_config(parser_analyze)
    parser_add_ignore_freq_limits(parser_analyze)
    parser_add_verify(parser_analyze)
    parser_add_json(parser_analyze)
    parser_analyze.set_defaults(func = command_analyze)


    parser_compute = subparsers.add_parser(
        'compute',
        aliases = [ 'c' ],
        help = "Compute PLL settings for output frequencies")

    parser_add_device(parser_compute)
    parser_add_only_clock(parser_compute)
    parser_add_multiinput(parser_compute)
    parser_add_multioutput(parser_compute)

    parser_compute_freq = parser_compute.add_argument_group(
        title = "Frequencies")

    parser_compute_freq.add_argument(
        '--f1',
        required = True,
        metavar = 'HZ',
        help = "Output 1 frequency in Hz (e.g. 10000000, 10e6 or 1000000/3)")

    parser_compute_freq.add_argument(
        '--f2',
        metavar = 'HZ',
        help = "Output 2 frequency in Hz (default: same divider as output 1)")

    parser_compute_freq.add_argument(
        '--fin',
        type = int,
        metavar = 'HZ',
        help = "Use this GPS reference frequency instead of searching one")

    parser_compute_freq.add_argument(
        '--keep-fin',
        action = 'store_true',
        help = "Keep the reference frequency of the loaded configuration")

    parser_compute_freq.add_argument(
        '--level',
        dest = 'level',
        metavar = 'CURRENT',
        type = int,
        choices = [ 8, 16, 24, 32 ],
        help = "Output drive level in mA")

    parser_add_pretend(parser_compute)
    parser_add_ignore_freq_limits(parser_compute)
    parser_add_verify(parser_compute)
    parser_add_json(parser_compute)
    parser_compute.set_defaults(func = command_compute)


    parser_preset = subparsers.add_parser(
        'preset',
        help = "List, show, apply or save named configurations")

    parser_preset.add_argument(
        'action',
        choices = [ 'list', 'show', 'apply', 'save' ],
        help = "list: all presets; show: plan of a preset; apply: load a preset "
               "(use -O to write it to the device); save: store the device configuration as user preset")

    parser_preset.add_argument(
        'name',
        nargs = '?',
        help = "Preset name")

    parser_preset.add_argument(
        '--description',
        help = "Description stored with a saved preset")

    parser_add_device(parser_preset)
    parser_add_only_clock(parser_preset)
    parser_add_multiinput(parser_preset)
    parser_add_multioutput(parser_preset)
    parser_add_pretend(parser_preset)
    parser_add_ignore_freq_limits(parser_preset)
    parser_add_verify(parser_preset)
    parser_add_json(parser_preset)
    parser_preset.set_defaults(func = command_preset)


    parser_gps = subparsers.add_parser(
        'gps',
        aliases = [ 'g' ],
        help = "Show GPS receiver data streamed by the device (experimental)")

    parser_add_device(parser_gps)
    parser_add_json(parser_gps)

    parser_gps.add_argument(
        '-t', '--duration',
        type = float,
        default = 3.0,
        metavar = 'S',
        help = "Listen for S seconds (default 3)")

    parser_gps.add_argument(
        '-f', '--follow',
        action = 'store_true',
        help = "Listen until interrupted, one line (or JSON object) per message")

    parser_gps.add_argument(
        '--enable-stream',
        action = 'store_true',
        help = "Ask the device to stream NAV-PVT, NAV-SAT and NAV-CLOCK first (LBE-Mini command set)")

    parser_gps.add_argument(
        '--version',
        dest = 'version',
        action = 'store_true',
        help = "Request the u-blox receiver version (UBX MON-VER)")

    parser_gps.add_argument(
        '--poll',
        action = 'store_true',
        help = "Ask the receiver once for version, antenna status, fix and satellites")

    parser_gps.add_argument(
        '--force',
        action = 'store_true',
        help = "Allow --enable-stream on devices where it is untested")

    parser_gps.add_argument(
        '--survey',
        type = float,
        metavar = 'S',
        help = "Ask the receiver for fix, satellites, signal per sky sector, antenna and clock accuracy "
               "every --interval seconds for S seconds and summarise (read-only, never the position)")

    parser_gps.add_argument(
        '--interval',
        type = float,
        default = 10.0,
        metavar = 'S',
        help = "Seconds between survey samples (default 10)")

    parser_gps.add_argument(
        '--csv',
        metavar = 'FILE',
        help = "Also write each survey sample to FILE as CSV")

    parser_gps.set_defaults(func = command_gps)


    parser_monitor = subparsers.add_parser(
        'monitor',
        aliases = [ 'M' ],
        help = "Log lock status over time, optionally as Prometheus metrics")

    parser_add_device(parser_monitor)
    parser_add_json(parser_monitor)

    parser_monitor.add_argument(
        '-i', '--interval',
        type = float,
        default = 10.0,
        metavar = 'S',
        help = "Seconds between samples (default 10)")

    parser_monitor.add_argument(
        '-n', '--count',
        type = int,
        default = 0,
        metavar = 'N',
        help = "Stop after N samples; the exit code is then 0 if all devices are locked, 3 otherwise")

    parser_monitor.add_argument(
        '-c', '--changes-only',
        action = 'store_true',
        help = "Only print events (lock lost or regained, loss count, device lost or found)")

    parser_add_receiver(parser_monitor)

    parser_monitor.add_argument(
        '--prometheus-file',
        metavar = 'FILE',
        help = "Write metrics to FILE after every sample (node_exporter textfile collector)")

    parser_monitor.add_argument(
        '--listen',
        metavar = 'ADDR:PORT',
        help = "Serve metrics over HTTP at /metrics, e.g. 127.0.0.1:9478")

    parser_monitor.set_defaults(func = command_monitor)


    parser_doctor = subparsers.add_parser(
        'doctor',
        help = "Check hidapi, udev rule, permissions and devices")

    parser_add_json(parser_doctor)
    parser_add_receiver(parser_doctor)
    parser_doctor.set_defaults(func = command_doctor)


    parser_selftest = subparsers.add_parser(
        'selftest',
        help = "Read-only check of a clock: transfers, settings, PLL, receiver, antenna, fix and "
               "the receiver's time and frequency accuracy")

    parser_add_device(parser_selftest)
    parser_add_json(parser_selftest)
    parser_selftest.add_argument(
        '--reports',
        type = int,
        default = 10,
        metavar = 'N',
        help = "Status reports to read (default 10)")
    parser_selftest.add_argument(
        '--strict',
        action = 'store_true',
        help = "Exit with code 3 if a check warns (1 if one fails, else 0)")
    parser_selftest.set_defaults(func = command_selftest)


    parser_pll = subparsers.add_parser(
        'pll',
        aliases = [ 'p' ],
        help = "Show PLL diagram")

    parser_pll.set_defaults(func = command_pll, json = False)

    return parser


parser = build_parser()



#
# Here we go.
#

def main(argv = None):
    if argv is None:
        argv = sys.argv[1:]
    diagnostic = bool(argv) and argv[0] in ('report', 'inspect-backup')
    try:
        if diagnostic:
            args, unknown = parser.parse_known_args(argv)
            if unknown:
                raise argparse.ArgumentError(None, "Unexpected arguments")
        else:
            args = parser.parse_args(argv)
    except argparse.ArgumentError as e:
        message = ("Invalid arguments. See lbgpsdo %s --help and quote paths with spaces." % argv[0]
                   if diagnostic else str(e))
        if '--json' in argv or '-j' in argv:
            _emit_json({ 'ok': False, 'error': message })
        else:
            sys.stderr.write(f"Parameter error: {message}\n")
        return 2
    if 'func' not in args:
        parser.print_help()
        return 0

    json_mode = getattr(args, 'json', False)

    try:
        return args.func(args)
    except GPSDOConfigurationException as e:
        if json_mode:
            _emit_json({ 'ok': False, 'error': "Parameter error", 'errors': e.args[0] })
        else:
            sys.stdout.write("Parameter error:\n")
            sys.stdout.write(e.errortext())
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
