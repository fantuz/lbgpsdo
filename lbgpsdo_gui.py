#!/usr/bin/env python3

#
# Desktop window for Leo Bodnar GPS Reference Clocks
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
Desktop window for the Leo Bodnar GPS Reference Clock (LBE-1418 family)
and the Mini GPS Reference Clock, built on lbgpsdo.py.

It shows the clock's PLL lock next to the GPS receiver's own fix, and
changes output frequencies, output enables and the drive level. Every
change is reviewed first, the previous settings are backed up, and the
clock's settings are read back after writing.

    python3 lbgpsdo_gui.py               # real clocks
    python3 lbgpsdo_gui.py --simulate    # a simulated clock, no hardware

The functions above the `App` class need no display and no tkinter.
"""

import argparse
from fractions import Fraction
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser

import lbgpsdo
from lbgpsdo import CONFIG_KEYS, GPSDO, GPSDOConfigurationException, GPSDODevice, GPSDODeviceError, GPSDOTimeout

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter import font as tkfont
except ImportError:          # Debian and Ubuntu ship tkinter as python3-tk.
    tk = None


__version__ = lbgpsdo.__version__

APP_NAME = "lbgpsdo"
HOMEPAGE = "https://github.com/fantuz/lbgpsdo"

# How often the window reads the clock's status.
REFRESH_MS = 2000

# Wait before looking for a lost clock again. It doubles with every attempt
# in a row that finds the clock but cannot read it, up to RECONNECT_MAX_S,
# so a clock that stays connected but does not answer is not reopened every
# few seconds.
RECONNECT_S = 3
RECONNECT_MAX_S = 60

# How often the receiver is asked for its fix while "every minute" is on,
# and how long the window listens for its answers.
RECEIVER_EVERY_S = 60
RECEIVER_LISTEN_S = 2.0
# Allow the next poll and two GUI ticks, including when polling is manual.
RECEIVER_MAX_AGE_S = RECEIVER_EVERY_S + RECEIVER_LISTEN_S + 2 * REFRESH_MS / 1000

# How long "Identify" lets an output LED blink.
IDENTIFY_S = 5

# Peak to peak voltage into 50 Ω, measured on one LBE-1418 at 10 MHz
# (README, "Modify configuration").
LEVEL_VPP = { 0: "1.06", 1: "1.56", 2: "1.92", 3: "2.10" }

PLL_KEYS = ( 'fin', 'n3', 'n2_hs', 'n2_ls', 'n1_hs', 'nc1_ls', 'nc2_ls', 'skew', 'bw' )
PLL_NAMES = \
{
    'fin':    "GPS reference",
    'n3':     "N3",
    'n2_hs':  "N2_HS",
    'n2_ls':  "N2_LS",
    'n1_hs':  "N1_HS",
    'nc1_ls': "NC1_LS",
    'nc2_ls': "NC2_LS",
    'skew':   "skew",
    'bw':     "bandwidth",
}

PID_MINI = 0x2211


class WriteCheckError(Exception):
    """
    A write was refused or did not read back as written. The clock is still
    connected.
    """


#
# Frequencies and levels
#

_UNITS = { "": 1, "hz": 1, "k": 10**3, "khz": 10**3, "m": 10**6, "mhz": 10**6, "g": 10**9, "ghz": 10**9 }


def parse_frequency(text, name = "frequency"):
    """
    Turn "10 MHz", "10M", "28.8 MHz", "28,8 MHz", "10e6", "25000000" or
    "1000000/3" into an exact frequency in Hz (Fraction).
    """

    s = ( text or "" ).strip()
    for c in ( " ", "\u00a0", "\u202f", "_", "'" ):
        s = s.replace(c, "")
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    m = re.fullmatch(r"(.+?)([kKmMgG]?[hH][zZ]|[kKmMgG])?", s)
    if not s or not m:
        raise GPSDOConfigurationException({ name: "Enter a frequency like 10 MHz, 25000000 or 1000000/3." })
    value = lbgpsdo._to_fraction(m.group(1), name) * _UNITS[( m.group(2) or "" ).lower()]
    if value <= 0:
        raise GPSDOConfigurationException({ name: "The frequency must be above 0 Hz." })
    return value


def format_frequency(value):
    """
    Short exact text for a frequency, which `parse_frequency()` reads back
    to the same value: "10 MHz", "28.8 MHz", "450 Hz", "1000000/3 Hz".
    """

    if value is None:
        return "?"
    value = Fraction(value)
    if value.denominator != 1:
        return "%d/%d Hz" % ( value.numerator, value.denominator )
    hz = value.numerator
    for unit, scale in ( ( "MHz", 10**6 ), ( "kHz", 10**3 ) ):
        if hz >= scale:
            whole, rest = divmod(hz, scale)
            if not rest:
                return "%d %s" % ( whole, unit )
            digits = len(str(scale)) - 1
            return "%d.%s %s" % ( whole, ( "%0*d" % ( digits, rest ) ).rstrip("0"), unit )
    return "%d Hz" % hz


def level_text(level):
    """
    "32 mA (2.10 V peak to peak into 50 Ω)" for drive level register 3.
    """

    if level is None or level not in GPSDO.LEVEL_DISPLAY:
        return "?"
    return "%s (%s V peak to peak into 50 Ω)" % ( GPSDO.LEVEL_DISPLAY[level], LEVEL_VPP[level] )


#
# Planning a change
#

def plan_config(current, new, *, controls_only = False):
    """
    Validate the configuration `new` and compare it with `current`.
    A manual control edit can leave an existing oscillator warning in
    place. File restores and newly calculated PLL plans stay strict.

    :returns: (new, changes, freq): the complete new configuration, a list
              of (key, old, new) for every setting that differs, and the
              new frequency plan.
    :raises: :class:`GPSDOConfigurationException`: invalid configuration.
    """

    new = dict(new)
    g = GPSDO()
    g.update(**new)
    freq, errdict, errflag = g.freqplan()
    changes = [ ( k, current.get(k), new[k] ) for k in CONFIG_KEYS if current.get(k) != new[k] ]
    if errflag:
        errors = { k: v for k, v in errdict.items() if v is not None }
        if not controls_only or changes_pll(changes) or set(errors) != {'fosc'}:
            raise GPSDOConfigurationException(errors)
    return new, changes, freq


def plan_change(current, fout, wanted, single_output = False):
    """
    Work out the settings for what the user entered.

    :param current: Configuration read from the clock (keys of CONFIG_KEYS).
    :param fout: (fout1, fout2) the clock produces now.
    :param wanted: dict with out1, out2, f1, f2 (Fractions) and level (0..3).
    :param single_output: The clock has one output (Mini).

    The PLL dividers are only recomputed when a frequency changes, so
    switching an output on or off or changing the drive level never
    reprograms the PLL.

    :returns: Same as `plan_config()`.
    """

    new = { k: current[k] for k in CONFIG_KEYS }
    new['out1'] = bool(wanted['out1'])
    new['level'] = int(wanted['level'])
    f1 = Fraction(wanted['f1'])
    f2 = None
    if not single_output:
        new['out2'] = bool(wanted['out2'])
        f2 = Fraction(wanted['f2'])
    old1, old2 = fout
    if f1 != old1 or ( not single_output and f2 != old2 ):
        new.update(GPSDO.solve(f1, f2))
        return plan_config(current, new)
    return plan_config(current, new, controls_only = True)


def describe_changes(changes, old_freq, new_freq, single_output = False):
    """
    Plain language lines for the review dialog.
    """

    keys = { k for k, _, _ in changes }
    old = { k: a for k, a, _ in changes }
    new = { k: b for k, _, b in changes }
    lines = []
    outputs = ( 1, ) if single_output else ( 1, 2 )
    old_freq = old_freq or {}
    for n in outputs:
        f_old, f_new = old_freq.get('fout%d' % n), new_freq.get('fout%d' % n)
        if f_old != f_new:
            lines.append("Output %d frequency: %s to %s" % ( n, format_frequency(f_old), format_frequency(f_new) ))
        if 'out%d' % n in keys:
            lines.append("Output %d: %s" % ( n, "switch on" if new['out%d' % n] else "switch off" ))
    if 'level' in keys:
        lines.append("Drive level (both outputs): %s to %s" % ( level_text(old['level']), level_text(new['level']) ))
    pll = [ k for k in PLL_KEYS if k in keys ]
    if pll:
        parts = []
        for k in pll:
            a, b = old[k], new[k]
            if k == 'fin':
                a, b = format_frequency(a), format_frequency(b)
            parts.append("%s %s to %s" % ( PLL_NAMES[k], a, b ))
        lines.append("PLL settings: " + ", ".join(parts))
    return lines


PLL_WARNING = ("This reprograms the PLL. The outputs drop out until it locks "
               "again, and radios clocked from it lose lock for that time.")


def changes_pll(changes):
    return any(k in PLL_KEYS for k, _, _ in changes)


def review_warning(changes, freq, current = None):
    if changes_pll(changes):
        warning = lbgpsdo.backup_plan(current).get('restore_warning') if current is not None else None
        if warning:
            return PLL_WARNING + "\n\nAutomatic backup for reference only. " + warning
        return PLL_WARNING
    if not GPSDO.oscillator_ok(freq['fosc']):
        return ("The clock's existing settings give an internal oscillator frequency of "
                "%.3f GHz, outside the checked range of %.2f to %.2f GHz. "
                "This edit leaves the PLL and output frequencies unchanged. "
                "Standard restore will reject the automatic backup. To undo this edit, "
                "set the previous switches or drive level in the editor." %
                (freq['fosc'] / 1e9, GPSDO.LIMIT_FOSC_MIN / 1e9, GPSDO.LIMIT_FOSC_MAX / 1e9))
    return ""


#
# Receiver and verdict
#

def receiver_view(result):
    """
    Display rows for the receiver panel from `GPSDODevice.poll_gps_state()`.

    The position (latitude, longitude, height) is left out on purpose: the
    window, its log and screenshots of it never show where the antenna is.

    :returns: { 'answered': bool, 'fix_ok': bool | None, 'receiver_data': bool,
                'rows': [ (label, text) ] }
    """

    summary = result.get('summary') or {}
    messages = result.get('messages') or {}
    # A fragment or a corrupt UBX report is not a decoded answer.
    view = { 'answered': bool(messages), 'fix_ok': None,
             'receiver_data': result.get('receiver_data') is not False, 'rows': [] }
    if not view['receiver_data']:
        view['rows'] = [ ( "Receiver", NO_RECEIVER_DATA_ROW ) ]
        return view
    if not view['answered']:
        view['rows'] = [ ( "Receiver", "no answer: this clock may not pass receiver queries through" ) ]
        return view

    rows = view['rows']
    if 'fix' in summary:
        view['fix_ok'] = bool(summary.get('fix_ok'))
        fix = summary['fix']
        text = "no fix" if fix == "no fix" else "%s fix" % fix
        if summary.get('fix_ok'):
            text += ", valid"
        rows.append(( "Fix", text ))
    sats = summary.get('satellites')
    if sats:
        per = ", ".join("%s %d/%d" % ( name, v['used'], v['tracked'] ) for name, v in sorted(sats['per_system'].items()))
        rows.append(( "Satellites", "%d used of %d tracked (%s)" % ( sats['used'], sats['tracked'], per ) ))
        if sats['cno_max'] is not None:
            text = "best %d dB-Hz" % sats['cno_max']
            if sats['cno_used_mean'] is not None:
                text = "used ones %.1f dB-Hz on average, %s" % ( sats['cno_used_mean'], text )
            rows.append(( "Signal", text ))
    hw = messages.get("MON-HW")
    if hw:
        text = "%s, power %s" % ( hw['antenna'], hw['antenna_power'] )
        if hw['jamming'] not in ( "ok", "unknown" ):
            text += ", jamming %s" % hw['jamming']
        rows.append(( "Antenna", text ))
    report = lbgpsdo.receiver_report(result)
    acc = []
    if report.get('time_acc_ns') is not None:
        acc.append("time ±%d ns" % report['time_acc_ns'])
    if report.get('freq_acc_ppb') is not None:
        acc.append("frequency ±%s ppb" % lbgpsdo._short_number(report['freq_acc_ppb']))
    if acc:
        rows.append(( "Accuracy", ", ".join(acc) + " (receiver's estimate)" ))
    pvt = messages.get("NAV-PVT")
    if pvt and pvt.get('utc_valid'):
        rows.append(( "UTC", pvt['utc'].replace("T", " ").rstrip("Z") ))
    ver = summary.get('receiver')
    if ver:
        rows.append(( "Receiver", "software %s, hardware %s" % ( ver['sw_version'], ver['hw_version'] ) ))
    if not rows:
        rows.append(( "Receiver", "answered, but with no fix or satellite data" ))
    return view


NO_RECEIVER_DATA_ROW = ("cannot be asked: this clock's status reports have no room for receiver data "
                        "(firmware 1.05 of the LBE-1418). Lock is judged by the PLL and the clock's own GPS flag.")

FLAG_NOTE = ("The clock's own GPS flag says unlocked although its receiver has a fix. This is a known fault "
             "of some clocks, seen with firmware 1.17 and a u-blox 7. Go by the receiver and the PLL lock.")

SERIAL_NOTE = ("Changes are disabled: the clock has no unique, usable USB serial. "
               "Unplug the other clock and press Rescan.")

ONLY_CLOCK_NOTE = ("The clock reports no usable serial number. It can be changed while it is "
                   "the only connected clock of its model.")

ONLY_CLOCK_WARNING = ("This clock reports no usable serial number. It is the only connected clock of its model, "
                      "so the change goes to this one. Plug in no other clock of this model until it is done.")


def flag_text(status, receiver = None):
    """
    (text, colour) for the clock's own GPS flag. It is no warning when the
    receiver has a fix, because the banner goes by the receiver then.
    """

    if status['sat_lock']:
        return ( "locked", "" )
    if receiver and receiver.get('fix_ok'):
        return ( "unlocked, although the receiver has a fix", "" )
    return ( "unlocked", COLOURS['warn'] )


def verdict(status, receiver = None):
    """
    Overall state for the banner.

    :param status: Status from `read_status()` or None.
    :param receiver: View from `receiver_view()` or None.
    :returns: (level, headline, note), level is "good", "warn", "bad" or "unknown".
    """

    if not status:
        return ( "unknown", "Waiting for the clock's status", "" )
    fix = receiver.get('fix_ok') if receiver else None
    note = FLAG_NOTE if fix and not status['sat_lock'] else ""
    if not status['pll_lock']:
        return ( "bad", "PLL unlocked: the outputs are not locked", note )
    if fix:
        return ( "good", "Locked: PLL locked and the GPS receiver has a fix", note )
    if fix is False:
        return ( "warn", "PLL locked, but the GPS receiver has no fix: the outputs are not steered by GPS", note )
    if status['sat_lock']:
        return ( "good", "Locked: the clock reports GPS and PLL lock", note )
    if receiver and receiver.get('receiver_data') is False:
        return ( "warn", "PLL locked, the clock reports no GPS lock", note )
    return ( "warn", "PLL locked, the clock reports no GPS lock. Read the receiver to see its own fix", note )


#
# Backups
#

def backup_dir():
    """
    Folder for automatic backups: $LBGPSDO_BACKUPS, else
    $XDG_CONFIG_HOME/lbgpsdo/backups, else ~/.config/lbgpsdo/backups.
    """

    if os.environ.get('LBGPSDO_BACKUPS'):
        return os.environ['LBGPSDO_BACKUPS']
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "lbgpsdo", "backups")


def write_backup(device, config, path = None, reason = None, *, report = False):
    """Save the settings even when they can only serve as a reference.

    Return the path, or (path, restore warning) for the manual save dialog.
    """

    data = { k: config[k] for k in CONFIG_KEYS }
    meta = device.backup_meta(data)
    meta['tool'] = "lbgpsdo-gui " + __version__
    if reason:
        meta['reason'] = reason
    data['meta'] = meta

    if path is None:
        directory = backup_dir()
        os.makedirs(directory, exist_ok = True)
        serial = re.sub(r"[^A-Za-z0-9_-]+", "_", device.serial or "") or "clock"
        stem = os.path.join(directory, "%s-%s" % ( serial, time.strftime("%Y%m%d-%H%M%S") ))
        path = stem + ".json"
        n = 2
        while os.path.exists(path):
            path = "%s-%d.json" % ( stem, n )
            n += 1
    lbgpsdo._write_json_atomic(path, data)
    return (path, meta.get('restore_warning')) if report else path


def load_settings_file(path):
    """
    Read a file written by `lbgpsdo backup`, `preset save` or this window,
    or a frequency preset ({"f1": ..., "f2": ...}).

    :returns: (data, meta): data is either a configuration (CONFIG_KEYS) or
              a frequency preset, meta the 'meta' entry or {}.
    """

    try:
        with open(path) as f:
            data = json.load(f)
    except ValueError as e:
        raise GPSDOConfigurationException({ 'file': "%s is not valid JSON: %s" % ( path, e ) })
    except OSError as e:
        raise GPSDOConfigurationException({ 'file': "Cannot read %s: %s" % ( path, e ) })
    if isinstance(data, dict) and 'f1' in data:
        return data, data.get('meta', {})
    config = lbgpsdo.config_from_json(data)
    if not config:
        raise GPSDOConfigurationException({ 'file': "%s holds no clock settings." % path })
    return config, data.get('meta', {})


def config_with(current, data):
    """
    The configuration that results from applying a file or preset `data`
    (see `load_settings_file()`) to the `current` configuration.
    """

    g = GPSDO()
    g.update(**current)
    if 'f1' in data:
        lbgpsdo.apply_preset(g, data)
    else:
        g.update(**data)
    return { k: getattr(g, k) for k in CONFIG_KEYS }


#
# Device access (runs in the worker thread only)
#

class ClockSession(object):
    """
    An open clock. All methods block and are called from the worker thread.

    A `passive` session sends no command to the clock and does not query
    its GPS receiver. `only_clock` is for a clock without a usable serial:
    it accepts commands while it is the only one of its model.
    """

    def __init__(self, dinfo, *, passive = False, only_clock = False):
        self.passive = passive
        self.only_clock = only_clock
        self.device = GPSDODevice(dinfo)
        self.device.only_clock = only_clock
        self.single_output = self.device.pid == PID_MINI
        d = self.device
        self.identity = \
        {
            'path':     d.path,
            'serial':   d.serial,
            'model':    d.model,
            'product':  d.product,
            'usb_id':   "%04x:%04x" % ( d.vid, d.pid ),
            'firmware': d.firmware,
            'bcd':      "0x%02x%02x" % ( d.version_major, d.version_minor ),
            'single':   self.single_output,
        }


    def snapshot(self):
        d = self.device
        result = { 'status': None, 'status_error': None, 'freq': None, 'errors': {} }
        try:
            result['status'] = d.read_status()
        except GPSDOTimeout as e:
            result['status_error'] = str(e)
        config = d.read_config(update = False)
        result['config'] = config
        g = GPSDO()
        try:
            g.update(**config)
            freq, errdict, _ = g.freqplan()
            result['freq'] = freq
            result['errors'] = { k: v for k, v in errdict.items() if v is not None }
        except GPSDOConfigurationException as e:
            result['errors'] = e.args[0]
        return result


    def _require_active(self):
        if self.passive:
            raise PermissionError("Clock commands are disabled in passive mode.")


    def read_receiver(self, duration = RECEIVER_LISTEN_S):
        self._require_active()
        lbgpsdo._verify_identity(self.device, lbgpsdo._hid())
        # A slow poll or a blocked GUI must not make an old fix look new.
        sampled_at = time.monotonic()
        result = self.device.poll_gps_state(duration = duration)
        status = result['status'] if result['stats'].get('reports') else None
        return { 'view': receiver_view(result), 'status': status, 'sampled_at': sampled_at }


    def write(self, expected, new, reason = "automatic backup before a change from the desktop app"):
        """
        Back up the current settings, write `new` and read it back.

        `expected` is the configuration the user reviewed. If the clock has
        other settings by now, nothing is written.

        :returns: Path of the backup file.
        """

        self._require_active()
        d = self.device
        lbgpsdo._verify_identity(d, lbgpsdo._hid())
        now = d.read_config(update = False)
        if now != expected:
            raise WriteCheckError("The clock's settings changed since you reviewed them. "
                                  "Nothing was written; review the change again.")
        new, changes, _ = plan_config(now, new, controls_only = True)
        backup = write_backup(d, now, reason = reason)
        d.update(**new)
        if changes_pll(changes):
            try:
                d.write(expected = now)
            except lbgpsdo.GPSDOSettingsChanged as e:
                raise WriteCheckError(str(e)) from e
        else:
            # A new read after the backup must never turn an output edit
            # into an upload of the previously reviewed PLL settings.
            if d.read_config(update = False) != now:
                raise WriteCheckError("The clock's settings changed during backup. Nothing was written.")
            d._write_controls(update_level = new['level'] != now['level'],
                              update_output = new['out1'] != now['out1'] or new['out2'] != now['out2'])
        # Give the clock time to apply the settings before reading back.
        time.sleep(0.1)
        diff = d.verify()
        if diff:
            raise WriteCheckError("Read back differs from what was written: %s. The previous settings are in %s." % \
                ( ", ".join("%s expected %s, clock has %s" % ( k, a, b ) for k, ( a, b ) in sorted(diff.items())), backup ))
        return backup


    def save_backup(self, path, report = False):
        return write_backup(self.device, self.device.read_config(update = False), path = path,
                            reason = "saved from the desktop app", report = report)


    def identify(self, output):
        self._require_active()
        self.device.identify(output)


    def selftest(self):
        self._require_active()
        lbgpsdo._verify_identity(self.device, lbgpsdo._hid())
        return lbgpsdo.selftest(self.device)


    def close(self):
        self.device.close()


class Worker(threading.Thread):
    """
    Runs device jobs one after the other, so the window never waits for the
    clock and two requests never meet on the USB link.
    """

    def __init__(self, results):
        super().__init__(name = "lbgpsdo-device", daemon = True)
        self.jobs = queue.Queue()
        self.results = results


    def submit(self, kind, fn, *args, **kwargs):
        self.jobs.put(( kind, fn, args, kwargs ))


    def stop(self):
        self.jobs.put(None)


    def run(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            kind, fn, args, kwargs = job
            try:
                self.results.put(( kind, True, fn(*args, **kwargs) ))
            except Exception as e:      # reported in the window
                self.results.put(( kind, False, e ))


def scan_devices():
    return [ dict(d) for d in GPSDODevice.enumerate() ]


def clock_identity(dinfo, devices):
    """Use the same serial requirements as the command guard. Never trust a path alone."""
    serial = dinfo.get('serial_number')
    if not lbgpsdo._usable_serial(serial):
        return None
    matches = [ d for d in devices if isinstance(d.get('serial_number'), str) and
                d['serial_number'].casefold() == serial.casefold() ]
    if len(matches) != 1:
        return None
    return ( dinfo['vendor_id'], dinfo['product_id'], serial )


def only_clock_without_serial(dinfo, devices):
    """
    A clock without a usable serial can still be told apart when no other
    clock of its model is connected. The device layer checks this again
    before each command (see `lbgpsdo._verify_only_clock()`).
    """

    return (not lbgpsdo._usable_serial(dinfo.get('serial_number')) and
            [ d['product_id'] for d in devices ].count(dinfo['product_id']) == 1)


def device_label(dinfo):
    return "%s  ·  %s  ·  %s" % ( dinfo.get('serial_number') or "no serial",
                                  lbgpsdo.MODELS.get(dinfo['product_id'], "unknown model"),
                                  dinfo['path'].decode(errors = "replace") )


def reconnect_delay(failures, first = RECONNECT_S):
    """
    Seconds to wait before the next attempt after `failures` failed attempts
    in a row (1 for the first).
    """

    return min(first * 2 ** max(failures - 1, 0), RECONNECT_MAX_S)


def lost_banner(error, failures, delay):
    """
    Banner (headline, details) after losing the clock. From the second
    failure in a row the clock was found and opened again, so it is still
    connected but cannot be read.
    """

    if failures <= 1:
        return ( "Clock disconnected", error + "\nLooking for it again every few seconds." )
    return ( "Cannot read the clock",
             "%s\nThe clock is connected but could not be read %d times in a row. Trying again in %d s. "
             "Unplugging and replugging it may help; Clock > Check the setup shows more." % ( error, failures, delay ) )


def error_text(e):
    if isinstance(e, GPSDOConfigurationException):
        return e.errortext().strip()
    return str(e) or e.__class__.__name__


def simulation_spec(spec):
    """Validate a GUI scenario before starting Tk or any USB worker."""
    if spec is None:
        spec = os.environ.get("LBGPSDO_SIMULATE")
    if spec is not None:
        from lbgpsdo_sim import simulation_names
        simulation_names(spec)
    return spec


def use_simulation(spec):
    """
    Switch lbgpsdo between simulated clocks (spec like "ublox7") and real
    ones (spec None). Called from the worker thread.
    """

    if spec is not None:
        import lbgpsdo_sim
        lbgpsdo.hid = lbgpsdo_sim.SimulatedHid.from_spec(spec)
    else:
        lbgpsdo.hid = None
    return spec


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def open_folder(path):
    os.makedirs(path, exist_ok = True)
    if sys.platform == "win32":
        os.startfile(path)                                   # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen([ "open", path ])
    else:
        subprocess.Popen([ "xdg-open", path ])


#
# Window
#

COLOURS = { 'good': "#1b7a34", 'warn': "#a85d00", 'bad': "#b3261e", 'unknown': "#5f6368" }


class App(object):
    """
    The main window. Device access happens in a `Worker`; results come back
    through a queue that the Tk loop drains.
    """

    def __init__(self, root, simulate = None, passive = False):
        self.root = root
        self.passive = passive
        simulate = simulation_spec(simulate)
        self.simulate = None
        self.backend_ready = simulate is None
        self.results = queue.Queue()
        self.worker = Worker(self.results)
        self.worker.start()
        self.devices = []
        self.session = None
        self.snapshot = None
        self.receiver = None
        self.receiver_at = None
        self.receiver_attempt_at = None
        self.pending = set()
        self.cancelled = threading.Event()
        self.target = None
        self.selection = None
        # USB path of the clock the user picked if no serial identifies it.
        self.only_path = None
        self.editor_filled = False
        self.editor_dirty = False
        self._filling = False
        self.last_write = None
        self.closing = False
        self.reconnect_at = None
        self.searching = False
        # Failed attempts in a row to read the clock, see reconnect_delay().
        self.failures = 0
        self.reconnect_s = RECONNECT_S
        self._plan_session = self._plan_source = self._plan_base = None
        # Replaced by the smoke test.
        self.confirm = self._confirm_dialog
        self.show_error = lambda title, text: messagebox.showerror(title, text, parent = self.root)
        self.show_info = lambda title, text: messagebox.showinfo(title, text, parent = self.root)

        self._build()
        self.root.report_callback_exception = self._callback_error
        if simulate is not None:
            self.submit('simulate', use_simulation, simulate)
        else:
            self.scan()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(50, self._drain)
        self.root.after(REFRESH_MS, self._tick)


    # Layout

    def _build(self):
        r = self.root
        self._set_title()
        r.minsize(820, 640)
        style = ttk.Style(r)
        if sys.platform.startswith("linux") and "clam" in style.theme_names():
            style.theme_use("clam")
        try:
            self._icon = tk.PhotoImage(file = resource_path("assets", "icon.png"))
            r.iconphoto(True, self._icon)
        except (tk.TclError, OSError):
            pass

        self._build_menu()

        main = ttk.Frame(r, padding = 10)
        main.grid(row = 0, column = 0, sticky = "nsew")
        r.columnconfigure(0, weight = 1)
        r.rowconfigure(0, weight = 1)
        main.columnconfigure(0, weight = 1)

        bar = ttk.Frame(main)
        bar.grid(row = 0, column = 0, sticky = "ew")
        bar.columnconfigure(1, weight = 1)
        ttk.Label(bar, text = "Clock").grid(row = 0, column = 0, padx = ( 0, 6 ))
        self.device_var = tk.StringVar()
        self.device_box = ttk.Combobox(bar, textvariable = self.device_var, state = "readonly")
        self.device_box.grid(row = 0, column = 1, sticky = "ew")
        self.device_box.bind("<<ComboboxSelected>>", self._on_device_selected)
        self.rescan_button = ttk.Button(bar, text = "Rescan", command = self.scan)
        self.rescan_button.grid(row = 0, column = 2, padx = ( 6, 0 ))

        self._banner_font = tkfont.nametofont("TkDefaultFont").copy()
        self._banner_font.configure(size = max(11, self._banner_font.cget("size") + 2), weight = "bold")
        self.banner = tk.Label(main, anchor = "w", justify = "left", padx = 10, pady = 7, fg = "white",
                               bg = COLOURS['unknown'], font = self._banner_font, text = "Looking for clocks")
        self.banner.grid(row = 1, column = 0, sticky = "ew", pady = ( 10, 0 ))
        self.note = ttk.Label(main, text = "", justify = "left")
        self.note.grid(row = 2, column = 0, sticky = "ew", pady = ( 4, 0 ))
        main.bind("<Configure>", lambda e: self.note.configure(wraplength = max(200, e.width - 30)))

        panels = ttk.Frame(main)
        panels.grid(row = 3, column = 0, sticky = "nsew", pady = ( 8, 0 ))
        panels.columnconfigure(0, weight = 1, uniform = "panel")
        panels.columnconfigure(1, weight = 1, uniform = "panel")

        clock = ttk.LabelFrame(panels, text = "Clock status", padding = 8)
        clock.grid(row = 0, column = 0, sticky = "nsew", padx = ( 0, 5 ))
        self.clock_rows = {}
        for i, ( key, label ) in enumerate(( ( 'pll', "PLL" ), ( 'flag', "Clock's GPS flag" ), ( 'loss', "Loss count" ),
                                             ( 'out1', "Output 1" ), ( 'out2', "Output 2" ), ( 'level', "Drive level" ),
                                             ( 'serial', "Serial number" ), ( 'firmware', "Firmware" ), ( 'usb', "USB" ) )):
            ttk.Label(clock, text = label).grid(row = i, column = 0, sticky = "nw", padx = ( 0, 10 ))
            value = ttk.Label(clock, text = "", wraplength = "7c", justify = "left")
            value.grid(row = i, column = 1, sticky = "nw")
            self.clock_rows[key] = value
        clock.columnconfigure(1, weight = 1)

        rx = ttk.LabelFrame(panels, text = "GPS receiver (its own report)", padding = 8)
        rx.grid(row = 0, column = 1, sticky = "nsew", padx = ( 5, 0 ))
        rx.columnconfigure(0, weight = 1)
        self.receiver_frame = ttk.Frame(rx)
        self.receiver_frame.grid(row = 0, column = 0, sticky = "nsew")
        self.receiver_frame.columnconfigure(1, weight = 1)
        rx.rowconfigure(0, weight = 1)
        controls = ttk.Frame(rx)
        controls.grid(row = 1, column = 0, sticky = "ew", pady = ( 8, 0 ))
        self.receiver_button = ttk.Button(controls, text = "Read receiver now", command = self.read_receiver)
        self.receiver_button.grid(row = 0, column = 0)
        self.auto_receiver = tk.BooleanVar(value = not self.passive)
        self.auto_receiver_check = ttk.Checkbutton(controls, text = "every minute", variable = self.auto_receiver)
        self.auto_receiver_check.grid(row = 0, column = 1, padx = 8)
        self.receiver_age = ttk.Label(controls, text = "")
        self.receiver_age.grid(row = 0, column = 2, sticky = "e")
        controls.columnconfigure(2, weight = 1)
        self._set_receiver_controls(False)
        self._clear_status()

        editor = ttk.LabelFrame(main, text = "Change settings", padding = 8)
        editor.grid(row = 4, column = 0, sticky = "ew", pady = ( 8, 0 ))
        editor.columnconfigure(3, weight = 1)
        ttk.Label(editor, text = "On").grid(row = 0, column = 1)
        ttk.Label(editor, text = "Frequency").grid(row = 0, column = 2, sticky = "w")
        self.out_vars = {}
        self.freq_vars = {}
        self.out_checks = {}
        self.freq_entries = {}
        self.out_labels = {}
        for n in ( 1, 2 ):
            self.out_labels[n] = ttk.Label(editor, text = "Output %d" % n)
            self.out_labels[n].grid(row = n, column = 0, sticky = "w", padx = ( 0, 10 ))
            self.out_vars[n] = tk.BooleanVar()
            self.out_checks[n] = ttk.Checkbutton(editor, variable = self.out_vars[n])
            self.out_checks[n].grid(row = n, column = 1, padx = 6)
            self.freq_vars[n] = tk.StringVar()
            self.freq_entries[n] = ttk.Entry(editor, textvariable = self.freq_vars[n], width = 18)
            self.freq_entries[n].grid(row = n, column = 2, sticky = "w", pady = 2)
        ttk.Label(editor, text = "for example 10 MHz, 28.8 MHz, 25000000 or 1000000/3",
                  foreground = "#666").grid(row = 1, column = 3, sticky = "w", padx = 10)
        ttk.Label(editor, text = "Drive level").grid(row = 3, column = 0, sticky = "w", pady = ( 6, 0 ))
        self.level_choices = [ level_text(v) for v in sorted(GPSDO.LEVEL_DISPLAY) ]
        self.level_var = tk.StringVar()
        self.level_box = ttk.Combobox(editor, textvariable = self.level_var, values = self.level_choices,
                                      state = "readonly", width = 36)
        self.level_box.grid(row = 3, column = 2, columnspan = 2, sticky = "w", pady = ( 6, 0 ))
        ttk.Label(editor, text = "applies to both outputs; terminate cables with 50 Ω",
                  foreground = "#666").grid(row = 4, column = 2, columnspan = 2, sticky = "w")
        ttk.Label(editor, text = "Preset").grid(row = 5, column = 0, sticky = "w", pady = ( 6, 0 ))
        self.preset_var = tk.StringVar()
        self.preset_box = ttk.Combobox(editor, textvariable = self.preset_var, state = "readonly", width = 60)
        self.preset_box.grid(row = 5, column = 2, columnspan = 2, sticky = "w", pady = ( 6, 0 ))
        self.preset_box.bind("<<ComboboxSelected>>", self._on_preset)
        self._load_presets()

        buttons = ttk.Frame(editor)
        buttons.grid(row = 6, column = 0, columnspan = 4, sticky = "e", pady = ( 10, 0 ))
        self.revert_button = ttk.Button(buttons, text = "Undo edits", command = self.revert)
        self.revert_button.grid(row = 0, column = 0, padx = ( 0, 6 ))
        self.write_button = ttk.Button(buttons, text = "Review and write…", command = self.review)
        self.write_button.grid(row = 0, column = 1)

        for var in list(self.out_vars.values()) + list(self.freq_vars.values()) + [ self.level_var ]:
            var.trace_add("write", self._on_edit)

        logbox = ttk.LabelFrame(main, text = "Log", padding = 4)
        logbox.grid(row = 5, column = 0, sticky = "nsew", pady = ( 8, 0 ))
        main.rowconfigure(5, weight = 1)
        logbox.columnconfigure(0, weight = 1)
        logbox.rowconfigure(0, weight = 1)
        self.log_text = tk.Text(logbox, height = 6, wrap = "word", state = "disabled", relief = "flat",
                                font = "TkFixedFont")
        self.log_text.grid(row = 0, column = 0, sticky = "nsew")
        scroll = ttk.Scrollbar(logbox, orient = "vertical", command = self.log_text.yview)
        scroll.grid(row = 0, column = 1, sticky = "ns")
        self.log_text.configure(yscrollcommand = scroll.set)
        self._set_editor_state(False)


    def _build_menu(self):
        r = self.root
        menubar = tk.Menu(r)
        self.filemenu = filemenu = tk.Menu(menubar, tearoff = False)
        filemenu.add_command(label = "Back up settings to a file…", command = self.backup_to_file)
        filemenu.add_command(label = "Restore settings from a file…", command = self.restore_from_file)
        filemenu.add_command(label = "Open the backups folder", command = lambda: self._open_folder(backup_dir()))
        filemenu.add_separator()
        filemenu.add_command(label = "Quit", command = self.close)
        menubar.add_cascade(label = "File", menu = filemenu)

        self.clockmenu = clockmenu = tk.Menu(menubar, tearoff = False)
        clockmenu.add_command(label = "Rescan", command = self.scan)
        clockmenu.add_command(label = "Blink the LED of output 1", command = lambda: self.identify(GPSDO.OUTPUT1))
        clockmenu.add_command(label = "Blink the LED of output 2", command = lambda: self.identify(GPSDO.OUTPUT2))
        clockmenu.add_command(label = "Check the setup (doctor)", command = self.doctor)
        clockmenu.add_command(label = "Run the self-test (read-only)", command = self.selftest)
        clockmenu.add_separator()
        self.simulate_var = tk.BooleanVar(value = bool(self.simulate))
        clockmenu.add_checkbutton(label = "Simulated clock (no hardware)", variable = self.simulate_var,
                                  command = self._toggle_simulation)
        menubar.add_cascade(label = "Clock", menu = clockmenu)

        helpmenu = tk.Menu(menubar, tearoff = False)
        helpmenu.add_command(label = "Documentation", command = lambda: webbrowser.open(HOMEPAGE + "#desktop-app"))
        helpmenu.add_command(label = "About", command = self.about)
        menubar.add_cascade(label = "Help", menu = helpmenu)
        r.configure(menu = menubar)


    def _set_title(self):
        title = "lbgpsdo %s: Leo Bodnar GPS clock" % __version__
        if not self.backend_ready:
            title += " (disconnected)"
        elif self.simulate:
            title += " (simulated)"
        if self.passive:
            title += " (passive)"
        self.root.title(title)


    # Small helpers

    def log(self, text):
        line = "%s  %s\n" % ( time.strftime("%H:%M:%S"), text )
        self.log_text.configure(state = "normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.configure(state = "disabled")


    def submit(self, kind, fn, *args, **kwargs):
        # Jobs can outlive a rescan or a switch of clocks. Cancel queued
        # requests and tag replies from jobs which were already running.
        cancelled = self.cancelled
        def job():
            if not cancelled.is_set():
                return fn(*args, **kwargs)

        self.pending.add(kind)
        self.worker.submit(( cancelled, kind ), job)


    def busy(self):
        return bool(self.pending & { 'plan', 'write', 'open', 'scan', 'doctor', 'simulate', 'backup', 'selftest' })


    def _set_banner(self, level, text, note = ""):
        self.banner.configure(text = text, bg = COLOURS[level])
        self.note.configure(text = note)


    def _set_editor_state(self, enabled):
        enabled = enabled and self.session is not None and not self.session.passive
        state = "normal" if enabled else "disabled"
        for n in ( 1, 2 ):
            self.out_checks[n].configure(state = state)
            self.freq_entries[n].configure(state = state)
        self.level_box.configure(state = "readonly" if enabled else "disabled")
        self.preset_box.configure(state = "readonly" if enabled else "disabled")
        self.write_button.configure(state = state)
        self.revert_button.configure(state = state)


    def _show_receiver_rows(self, rows):
        for child in self.receiver_frame.winfo_children():
            child.destroy()
        for i, ( label, text ) in enumerate(rows):
            ttk.Label(self.receiver_frame, text = label).grid(row = i, column = 0, sticky = "nw", padx = ( 0, 10 ))
            ttk.Label(self.receiver_frame, text = text, wraplength = "7c", justify = "left").grid(row = i, column = 1, sticky = "nw")


    def _open_folder(self, path):
        try:
            open_folder(path)
        except OSError as e:
            self.show_error("Cannot open the folder", "%s\n\n%s" % ( path, e ))


    def _load_presets(self):
        self.presets = {}
        try:
            presets = lbgpsdo.list_presets()
        except Exception as e:                   # broken preset folder
            self.log("Cannot read presets: %s" % e)
            presets = {}
        labels = []
        for name, p in sorted(presets.items()):
            if 'error' in p:
                continue
            label = "%s: %s" % ( name, p.get('description') or ( "saved settings" if 'f1' not in p else name ) )
            self.presets[label] = p
            labels.append(label)
        self.preset_box.configure(values = labels)


    # Device selection

    def scan(self):
        if not self.backend_ready or self.busy():
            return
        self.submit('scan', scan_devices)


    def _on_scan(self, ok, value):
        self.devices = value if ok else []
        self.device_box.configure(values = [ device_label(d) for d in self.devices ])
        if not ok:
            self.device_var.set("")
            self._close_session()
            self._set_banner('bad', "Cannot look for clocks", error_text(value))
            self.log("Cannot look for clocks: %s" % error_text(value))
            if self.target:
                self.searching = True
                self.reconnect_at = time.monotonic() + self.reconnect_s
            return

        # First visit: only pick an unambiguous clock. After that, never
        # substitute a different target, even if the OS reused its USB path.
        if self.target:
            for i, d in enumerate(value):
                if d.get('serial_number') == self.target[2] and clock_identity(d, value) == self.target:
                    self.device_box.current(i)
                    self.selection = i
                    if not self.session or self.session.identity['path'].encode() != d['path']:
                        self.open_device(d)
                    return
        elif self.target is None and len(value) == 1 and clock_identity(value[0], value):
            self.open_device(value[0])
            return
        elif self.only_path is not None:
            # A rescan, or the check of the setup, of a clock the user picked.
            for i, d in enumerate(value):
                if d['path'] == self.only_path and only_clock_without_serial(d, value):
                    self.device_box.current(i)
                    self.selection = i
                    if not self.session:
                        self.open_device(d)
                    return

        self.device_var.set("")
        self._close_session()
        if self.target:
            self.searching = True
            self.reconnect_at = time.monotonic() + self.reconnect_s
            self._set_banner('warn', f"Waiting for clock {self.target[2]}",
                             "The selected model and serial are missing or ambiguous. Select a clock to switch.")
        elif value:
            self._set_banner('unknown', "Select a clock",
                             "A clock without a usable serial is not opened by itself. "
                             "It can be changed while it is the only one of its model.")
        else:
            self._set_banner('unknown', "No clock found",
                             "Check the USB cable and permissions. Clock > Simulated clock tries the window without hardware.")


    def _on_device_selected(self, _event = None):
        i = self.device_box.current()
        if self.busy():
            if self.selection is None:
                self.device_var.set("")
            else:
                self.device_box.current(self.selection)
            return
        if 0 <= i < len(self.devices) and (not self.session or self.selection != i):
            self.searching = False
            self.failures = 0
            self.open_device(self.devices[i])


    def open_device(self, dinfo):
        if not self.backend_ready or self.busy():
            return
        self._close_session()
        self.selection = self.devices.index(dinfo)
        self.device_box.current(self.selection)
        self.reconnect_at = None
        # None means first startup. An empty tuple means explicitly selected
        # but unidentifiable, so never reconnect automatically.
        self.target = clock_identity(dinfo, self.devices) or ()
        identifiable = bool(self.target)
        only_clock = only_clock_without_serial(dinfo, self.devices)
        self.only_path = dinfo['path'] if only_clock else None
        passive = self.passive or not ( identifiable or only_clock )
        self._set_banner('unknown', "Opening %s" % ( dinfo.get('serial_number') or "the clock" ))

        def job():
            session = ClockSession(dinfo, passive = passive, only_clock = only_clock)
            try:
                # The clock may have changed between enumeration and open.
                if identifiable or only_clock:
                    lbgpsdo._verify_identity(session.device, lbgpsdo._hid())
                return session
            except Exception:
                session.close()
                raise

        self.submit('open', job)


    def _on_open(self, ok, value):
        if not ok:
            if self.searching:
                # Found again but not opened yet (still starting up, or busy):
                # keep looking.
                self._retry(value)
                return
            self._set_banner('bad', "Cannot open the clock", error_text(value))
            self.log(error_text(value))
            return
        self.session = value
        self._set_receiver_controls(True)
        if value.passive and not self.passive:
            self._show_receiver_rows([ ( "Receiver", "Passive only. No unique, usable clock serial." ) ])
        self.searching = False
        ident = value.identity
        self.log("Opened %s (%s, %s)" % ( ident['serial'], ident['model'], ident['path'] ))
        single = ident['single']
        for widget in ( self.out_labels[2], self.out_checks[2], self.freq_entries[2] ):
            if single:
                widget.grid_remove()
            else:
                widget.grid()
        self.refresh()
        if self.auto_receiver.get():
            self.read_receiver()


    def _close_session(self):
        old, self.session = self.session, None
        self.cancelled.set()
        self.cancelled = threading.Event()
        self.pending.clear()
        self.selection = None
        self.only_path = None
        self.snapshot = self.receiver = self.receiver_at = self.receiver_attempt_at = None
        self._plan_session = self._plan_base = self._plan_source = None
        self.editor_filled = self.editor_dirty = False
        self.write_button.configure(text = "Review and write…")
        self._set_editor_state(False)
        self._set_receiver_controls(False)
        self._clear_status()
        if old is not None:
            self.worker.submit(( self.cancelled, 'closed' ), old.close)


    def _toggle_simulation(self):
        requested = self.simulate_var.get()
        self.simulate_var.set(bool(self.simulate))
        if self.busy():
            self.log("Wait for the current operation to finish before switching clocks.")
            return
        if not requested and "LBGPSDO_SIMULATE" in os.environ:
            self.log("Real clocks are disabled by LBGPSDO_SIMULATE. Restart without it to use USB.")
            return
        self.searching = False
        self.reconnect_at = None
        self.failures = 0
        self.backend_ready = False
        self._set_title()
        self._close_session()
        self.devices = []
        self.device_box.configure(values = [])
        self.device_var.set("")
        self.submit('simulate', use_simulation, "normal" if requested else None)


    def _on_simulate(self, ok, value):
        # Do not queue a scan alongside simulator setup. The worker continues
        # after a failed job and discovery could otherwise reach real hardware.
        if not ok:
            self._set_banner("bad", "Clock setup failed. Discovery stopped.", error_text(value))
            self.log("Clock setup failed: %s" % error_text(value))
            return
        self.target = None
        self.simulate = value
        self.backend_ready = True
        self.simulate_var.set(bool(value))
        self._set_title()
        self.log("Using %s" % ( "a simulated clock" if value else "real clocks" ))
        self.scan()


    # Status

    def refresh(self):
        if self.session and 'snapshot' not in self.pending:
            self.submit('snapshot', self.session.snapshot)


    def _tick(self):
        if self.closing:
            return
        if self.session and not self.busy():
            self.refresh()
            if self.auto_receiver.get() and 'receiver' not in self.pending and self._receiver_can_answer() and \
               ( self.receiver_attempt_at is None or time.monotonic() >= self.receiver_attempt_at + RECEIVER_EVERY_S ):
                self.read_receiver()
        elif not self.session and self.reconnect_at and time.monotonic() > self.reconnect_at:
            self.reconnect_at = None
            self.scan()
        if self.receiver_at is not None and self._receiver_can_answer():
            self._update_banner()
        self.root.after(REFRESH_MS, self._tick)


    def _lost(self, error):
        # Jobs of a session that is already closed can fail after it; the
        # loss counts once.
        if self.session is None:
            return
        self._retry(error)


    def _retry(self, error):
        self.failures += 1
        delay = reconnect_delay(self.failures, self.reconnect_s)
        self.log("Lost the clock: %s" % error_text(error))
        self._close_session()
        self._set_banner('bad', *lost_banner(error_text(error), self.failures, delay))
        self.searching = True
        self.reconnect_at = time.monotonic() + delay


    def _clear_status(self):
        for label in self.clock_rows.values():
            label.configure(text = "", foreground = "")
        text = "Passive mode. Only status and settings are read." if self.passive else "not read yet"
        self._show_receiver_rows([ ( "Receiver", text ) ])
        self.receiver_age.configure(text = "")


    def _display_status(self, st):
        # The GPS flag row follows in _update_banner(): its meaning depends
        # on the receiver.
        rows = self.clock_rows
        if st:
            rows['pll'].configure(text = "● locked" if st['pll_lock'] else "● unlocked",
                                  foreground = COLOURS['good'] if st['pll_lock'] else COLOURS['bad'])
            rows['loss'].configure(text = str(st['loss_count']))
        else:
            rows['pll'].configure(text = "no status report", foreground = COLOURS['warn'])
            rows['flag'].configure(text = "", foreground = "")
            rows['loss'].configure(text = "")


    def _on_snapshot(self, ok, value):
        if not ok:
            if isinstance(value, GPSDODeviceError):
                self._lost(value)
            else:
                self.log("Reading the clock failed: %s" % error_text(value))
            return
        if not self.session:
            return
        self.failures = 0
        previous_errors = self.snapshot['errors'] if self.snapshot else {}
        self.snapshot = value
        rows = self.clock_rows
        self._display_status(value['status'])
        if value['status_error']:
            self.log(value['status_error'])
        config, freq = value['config'], value['freq'] or {}
        for n in ( 1, 2 ):
            on = config['out%d' % n]
            rows['out%d' % n].configure(text = "%s, %s" % ( format_frequency(freq.get('fout%d' % n)), "on" if on else "off" ),
                                        foreground = "" if on else "#666")
        if self.session.identity['single']:
            rows['out2'].configure(text = "(single output clock)")
        rows['level'].configure(text = level_text(config['level']))
        ident = self.session.identity
        rows['serial'].configure(text = ident['serial'] or "none reported")
        rows['firmware'].configure(text = "%s (USB bcdDevice %s)" % ( ident['firmware'], ident['bcd'] ))
        rows['usb'].configure(text = "%s, %s" % ( ident['usb_id'], ident['path'] ))
        if value['errors'] and value['errors'] != previous_errors:
            self.log("The clock's settings are outside the checked range: %s" %
                     "; ".join(str(e).rstrip(".") for e in value['errors'].values()))
        self._update_banner()
        if not self.editor_filled or not self.editor_dirty:
            self._fill_editor()
        if not self.busy():
            self._set_editor_state(True)


    def _update_banner(self):
        if not self.snapshot:
            return
        if self.receiver_at is not None and self._receiver_can_answer():
            now = time.monotonic()
            age = now - self.receiver_at
            self.receiver_age.configure(text = f"last answer {int(age)} s ago")
            if now >= self.receiver_at + RECEIVER_MAX_AGE_S and self.receiver and self.receiver['answered']:
                self.receiver = None
                self._show_receiver_rows([ ( "Receiver", "last answer expired" ) ])
        evidence = self.receiver if not self.session.passive else { 'receiver_data': False }
        status = self.snapshot['status']
        level, text, note = verdict(status, evidence)
        if status:
            flag, colour = flag_text(status, evidence)
            self.clock_rows['flag'].configure(text = flag, foreground = colour)
        if not self.passive and ( self.session.passive or self.session.only_clock ):
            note = " ".join(filter(None, ( note, SERIAL_NOTE if self.session.passive else ONLY_CLOCK_NOTE )))
        self._set_banner(level, text, note)


    # Receiver

    def read_receiver(self):
        if not self.session or 'receiver' in self.pending or not self._receiver_can_answer():
            return
        self.receiver_button.configure(state = "disabled")
        self.receiver_attempt_at = time.monotonic()
        self.submit('receiver', self.session.read_receiver)


    def _set_receiver_controls(self, usable):
        # A clock that cannot pass receiver data on is never asked: no
        # button, no "every minute", no age of the last answer.
        passive = self.passive or (self.session is not None and self.session.passive)
        command_state = "disabled" if passive else "normal"
        self.filemenu.entryconfigure("Restore settings*", state = command_state)
        for label in ("Blink the LED of output 1", "Blink the LED of output 2", "Check the setup*", "Run the self-test*"):
            self.clockmenu.entryconfigure(label, state = command_state)
        state = "normal" if usable and not passive else "disabled"
        self.receiver_button.configure(state = state)
        self.auto_receiver_check.configure(state = state)
        self.receiver_age.configure(text = "" if usable or not self.session else "not available on this clock")


    def _receiver_can_answer(self):
        # False once the clock turned out to have no room for receiver data;
        # the device layer then sends no receiver query anyway.
        return (self.session is not None and not self.session.passive and
                not ( self.receiver and self.receiver.get('receiver_data') is False ))


    def _on_receiver(self, ok, value):
        self.receiver_button.configure(state = "normal")
        if not ok:
            if isinstance(value, GPSDODeviceError):
                self._lost(value)
            else:
                self.receiver = None
                self._show_receiver_rows([ ( "Receiver", "read failed. See the log." ) ])
                self._update_banner()
                self.log("Reading the receiver failed: %s" % error_text(value))
            return
        self.receiver = value['view']
        # The receiver poll itself can report a more recent PLL unlock.
        if (self.snapshot and value.get('status') and
                time.monotonic() < value['sampled_at'] + RECEIVER_MAX_AGE_S):
            self.snapshot['status'] = value['status']
            self._display_status(value['status'])
        self._show_receiver_rows(self.receiver['rows'])
        if not self.receiver['receiver_data']:
            self._set_receiver_controls(False)
            self.log("The receiver of this clock cannot be asked: its status reports have no room for "
                     "receiver data. Lock is judged by the PLL and the clock's own GPS flag.")
        elif self.receiver['answered']:
            self.receiver_at = value['sampled_at']
        self._update_banner()


    # Editing

    def _on_edit(self, *_):
        if not self._filling:
            self.editor_dirty = True


    def _fill_editor(self):
        if not self.snapshot:
            return
        config, freq = self.snapshot['config'], self.snapshot['freq'] or {}
        self._filling = True
        try:
            for n in ( 1, 2 ):
                self.out_vars[n].set(bool(config['out%d' % n]))
                f = freq.get('fout%d' % n)
                self.freq_vars[n].set(format_frequency(f) if f is not None else "")
            if config['level'] in GPSDO.LEVEL_DISPLAY:
                self.level_var.set(self.level_choices[config['level']])
        finally:
            self._filling = False
        self.editor_filled = True
        self.editor_dirty = False


    def revert(self):
        self._fill_editor()


    def _on_preset(self, _event = None):
        p = self.presets.get(self.preset_var.get())
        if not p or not self.session or self.session.passive:
            return
        try:
            lbgpsdo.check_backup_target(p.get('meta', {}), self.session.identity['serial'], self.session.identity['usb_id'])
        except GPSDOConfigurationException as e:
            self.show_error("Cannot use this preset", error_text(e))
            return
        if 'f1' not in p:
            # Saved settings: write them as they are, through the review.
            self.preset_var.set("")
            self._review_data(p, "preset")
            return
        self.freq_vars[1].set(format_frequency(lbgpsdo._to_fraction(p['f1'])))
        self.freq_vars[2].set(format_frequency(lbgpsdo._to_fraction(p.get('f2') or p['f1'])))
        self.out_vars[1].set(True)
        if p.get('f2') is not None:
            self.out_vars[2].set(True)
        if p.get('level') in GPSDO.LEVEL_DISPLAY:
            self.level_var.set(self.level_choices[p['level']])
        self.preset_var.set("")
        self.log("Filled in the preset; review and write it to use it.")


    def wanted(self):
        """
        What the editor holds, as input for `plan_change()`.
        """

        single = self.session.identity['single']
        if self.level_var.get() not in self.level_choices:
            raise GPSDOConfigurationException({ 'level': "Choose a drive level." })
        wanted = \
        {
            'out1':  self.out_vars[1].get(),
            'out2':  self.out_vars[2].get(),
            'f1':    parse_frequency(self.freq_vars[1].get(), "output 1"),
            'f2':    None if single else parse_frequency(self.freq_vars[2].get(), "output 2"),
            'level': self.level_choices.index(self.level_var.get()),
        }
        return wanted


    def review(self):
        if not self.session or self.session.passive or not self.snapshot or self.busy():
            return
        try:
            wanted = self.wanted()
        except GPSDOConfigurationException as e:
            self.show_error("Check the settings", error_text(e))
            return
        snap = self.snapshot
        fout = ( ( snap['freq'] or {} ).get('fout1'), ( snap['freq'] or {} ).get('fout2') )
        self.write_button.configure(text = "Computing…")
        self._set_editor_state(False)
        self._plan_session = self.session
        self._plan_source = None
        self._plan_base = snap['config']
        self.submit('plan', plan_change, snap['config'], fout, wanted, self.session.identity['single'])


    def _review_data(self, data, source):
        if not self.session or self.session.passive or not self.snapshot or self.busy():
            return
        self._plan_session = self.session
        current = self.snapshot['config']
        self._set_editor_state(False)
        self._plan_source = source
        self._plan_base = current
        self.submit('plan', lambda: plan_config(current, config_with(current, data)))


    def _on_plan(self, ok, value):
        self.write_button.configure(text = "Review and write…")
        session, source, base = self._plan_session, self._plan_source, self._plan_base
        self._plan_session = self._plan_source = self._plan_base = None
        if not session or session is not self.session or session.passive:
            self.log("Clock changed during review. Nothing written.")
            return
        if not ok:
            self._set_editor_state(True)
            self.show_error("These settings do not work", error_text(value))
            return
        new, changes, freq = value
        if not changes:
            self._set_editor_state(True)
            self.show_info("Nothing to write", "The clock already has these settings.")
            return
        single = self.session.identity['single']
        lines = describe_changes(changes, ( self.snapshot['freq'] or {} ), freq, single)
        warning = review_warning(changes, freq, base)
        if session.only_clock:
            warning = "\n\n".join(filter(None, ( warning, ONLY_CLOCK_WARNING )))
        if source:
            lines.insert(0, "From the %s:" % source)
        if not self.confirm(lines, warning):
            self._set_editor_state(True)
            self.log("Change cancelled.")
            return
        # Tk keeps processing device events during the confirmation dialog.
        if session is not self.session:
            self.log("Clock changed during confirmation. Nothing written.")
            return
        self.log("Writing: " + "; ".join(lines))
        self.submit('write', session.write, base, new)


    def _confirm_dialog(self, lines, warning):
        text = "\n".join("• " + line for line in lines)
        if warning:
            text += "\n\n" + warning
        text += "\n\nThe current settings are saved to the backups folder first, and the clock is read back afterwards."
        return messagebox.askokcancel("Write to the clock?", text, icon = messagebox.WARNING,
                                      default = messagebox.CANCEL, parent = self.root)


    def _on_write(self, ok, value):
        self.last_write = ( ok, value )
        if not ok:
            self.log("Writing failed: %s" % error_text(value))
            self.show_error("Writing failed", error_text(value))
            if isinstance(value, GPSDODeviceError) and not isinstance(value, lbgpsdo.GPSDOIdentityError):
                self._lost(value)
            else:
                self._set_editor_state(True)
            return
        self.log("Written and read back. Previous settings saved in %s" % value)
        self.editor_dirty = False
        self.editor_filled = False
        self.refresh()


    # Files

    def backup_to_file(self):
        if not self.session or self.busy():
            return
        session = self.session
        name = "%s-%s.json" % ( re.sub(r"[^A-Za-z0-9_-]+", "_", session.identity['serial'] or "") or "clock",
                                time.strftime("%Y%m%d-%H%M%S") )
        path = filedialog.asksaveasfilename(parent = self.root, title = "Back up settings", initialfile = name,
                                            defaultextension = ".json", filetypes = [ ( "Settings", "*.json" ) ])
        if path and session is self.session:
            self.submit('backup', session.save_backup, path, True)


    def _on_backup(self, ok, value):
        if not ok:
            self.show_error("Backup failed", error_text(value))
            return
        path, warning = value
        self.log("Saved the settings to %s" % path)
        if warning:
            self.log(warning)
            self.show_info("Backup saved for reference only", warning)


    def restore_from_file(self):
        if not self.session or self.session.passive or self.busy():
            return
        session = self.session
        directory = backup_dir()
        path = filedialog.askopenfilename(parent = self.root, title = "Restore settings",
                                          initialdir = directory if os.path.isdir(directory) else None,
                                          filetypes = [ ( "Settings", "*.json" ), ( "All files", "*" ) ])
        if path and session is self.session:
            self.restore_file(path)


    def restore_file(self, path):
        if not self.session or self.session.passive:
            return
        try:
            data, meta = load_settings_file(path)
            lbgpsdo.check_backup_target(meta, self.session.identity['serial'], self.session.identity['usb_id'])
        except GPSDOConfigurationException as e:
            self.show_error("Cannot use this file", error_text(e))
            return
        source = "file %s" % os.path.basename(path)
        self._review_data(data, source)


    # Other actions

    def identify(self, output):
        if not self.session or self.session.passive:
            return
        self.submit('identify', self.session.identify, output)
        session = self.session
        def stop_blinking():
            if session is self.session and not self.closing:
                self.submit('identify_off', session.identify, 0)
        self.root.after(IDENTIFY_S * 1000, stop_blinking)
        self.log("Blinking the LED of output %d for %d s (the output must be on)." % ( 1 if output == GPSDO.OUTPUT1 else 2, IDENTIFY_S ))


    def _on_identify(self, ok, value):
        if not ok:
            self.log("Identify failed: %s" % error_text(value))


    def doctor(self):
        if self.passive or (self.session and self.session.passive) or not self.backend_ready or self.busy():
            return
        only_path = self.only_path
        self._close_session()
        self.only_path = only_path               # open it again afterwards
        self.submit('doctor', lbgpsdo.doctor)


    def selftest(self):
        if self.busy() or not self.session or self.session.passive:
            return
        self.log("Self-test started: reads status, settings and the receiver; writes nothing.")
        self.submit('selftest', self.session.selftest)


    def _on_selftest(self, ok, value):
        if not ok:
            self.log("Self-test failed: %s" % error_text(value))
            self.show_error("Self-test", error_text(value))
            return
        for c in value:
            self.log("[%s] %s: %s" % ( c['status'].upper(), c['check'], c['detail'] ))
        fails = [ c['check'] for c in value if c['status'] == "fail" ]
        warns = [ c['check'] for c in value if c['status'] == "warn" ]
        text = "%d checks: %d failed, %d warnings." % ( len(value), len(fails), len(warns) )
        if fails or warns:
            text += "\n\n" + "\n".join("%s: %s" % ( "Failed" if c in fails else "Warning", c ) for c in fails + warns)
        text += "\n\nThe log shows every check."
        if fails:
            self.show_error("Self-test failed", text)
        else:
            self.show_info("Self-test passed", text)


    def _on_doctor(self, ok, value):
        if not ok:
            self.log("Doctor failed: %s" % error_text(value))
        else:
            for c in value:
                self.log("[%s] %s: %s" % ( c['status'].upper(), c['check'], c['detail'] ))
        self.scan()


    def about(self):
        messagebox.showinfo("About lbgpsdo",
            "lbgpsdo %s\n\nConfiguration utility for Leo Bodnar GPS Reference Clocks.\n"
            "Not made or endorsed by Leo Bodnar Electronics.\n\n"
            "Licence: GNU GPL version 3 or later\n%s" % ( __version__, HOMEPAGE ), parent = self.root)


    # Plumbing

    def _callback_error(self, exc, value, tb):
        # Tk prints these to stderr, which a windowed program does not have.
        self.log("Internal error:\n" + "".join(traceback.format_exception(exc, value, tb)))


    def _drain(self):
        try:
            while True:
                ( cancelled, kind ), ok, value = self.results.get_nowait()
                if cancelled.is_set():
                    if kind == 'open' and ok and value is not None:
                        self.worker.submit(( cancelled, 'closed' ), value.close)
                    continue
                self.pending.discard(kind)
                handler = getattr(self, "_on_" + kind, None)
                if handler is not None:
                    try:
                        handler(ok, value)
                    except Exception:            # keep the window alive, but say so
                        self.log("Internal error:\n" + traceback.format_exc())
                elif not ok and kind not in ( 'closed', 'identify_off' ):
                    self.log("%s failed: %s" % ( kind, error_text(value) ))
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(50, self._drain)


    def close(self):
        self.closing = True
        self.cancelled.set()
        if self.session is not None:
            self.worker.submit(( self.cancelled, 'closed' ), self.session.close)
        self.worker.stop()
        self.worker.join(timeout = 3)
        self.root.destroy()


#
# Smoke test: drives the window against a simulated clock, as a user would
#

class SmokeTest(object):
    """
    Runs through status, receiver, the self-test, a frequency and level
    change, a change that must not touch the PLL, a restore, a USB unplug and a clock
    that cannot be read, against the simulated "ublox7" clock, then opens a
    simulated clock on firmware 1.05 and changes one without a serial. Used
    by CI on every packaged build.
    """

    TIMEOUT_S = 120

    def __init__(self, app):
        self.app = app
        self.failed = None
        self.done = False
        self.confirmations = []
        app.confirm = self._confirm
        app.show_error = self._error
        app.show_info = lambda title, text: app.log("%s: %s" % ( title, text ))
        self.deadline = time.monotonic() + self.TIMEOUT_S
        self.steps = iter(self._steps())
        self.waiting = None
        self.step = "starting"
        app.root.after(200, self._run)


    def _confirm(self, lines, warning):
        self.confirmations.append(( lines, warning ))
        return True


    def _error(self, title, text):
        self.fail("%s: %s" % ( title, text ))


    def fail(self, text):
        if self.failed is None:
            self.failed = text if text.startswith("timed out") else "while %s: %s" % ( self.step, text )


    def check(self, condition, text):
        if not condition:
            raise AssertionError(text)


    def clock(self):
        return lbgpsdo.hid.clocks[0]


    def _steps(self):
        app = self.app

        def editable():
            return app.write_button.instate([ "!disabled" ]) and not app.busy()

        yield "waiting for the first status with PLL lock", lambda: app.snapshot is not None and app.snapshot['status'] and app.snapshot['status']['pll_lock'] \
            and app.editor_filled and editable()
        self.check(app.freq_vars[1].get() == "10 MHz" and app.freq_vars[2].get() == "25 MHz",
                   "editor shows %r / %r" % ( app.freq_vars[1].get(), app.freq_vars[2].get() ))

        app.receiver_button.invoke()
        yield "reading the receiver", lambda: app.receiver is not None and 'receiver' not in app.pending
        self.check(app.receiver['fix_ok'] is True, "receiver fix not shown: %r" % app.receiver)
        level, _, note = verdict(app.snapshot['status'], app.receiver)
        self.check(level == "good" and note == FLAG_NOTE, "verdict %s, note %r" % ( level, note ))
        self.check(app.banner.cget("text").startswith("Locked"), "banner: %r" % app.banner.cget("text"))

        yield "waiting for the editor before the self-test", editable
        app.selftest()
        def log():
            return app.log_text.get("1.0", "end")

        yield "running the self-test", lambda: 'selftest' not in app.pending and "Self-test passed" in log()
        self.check("[OK] lock: locked" in log() and "[WARN] GPS flag" in log(), "self-test results missing from the log")
        self.check(not [ c for c in self.clock().commands if c[1] != 8 ], "the self-test sent more than receiver polls")

        yield "waiting for the editor after the self-test", editable
        app.freq_vars[2].set("27 MHz")
        app.level_var.set(app.level_choices[3])
        app.write_button.invoke()
        yield "writing 27 MHz and 32 mA", lambda: app.last_write is not None
        ok, backup = app.last_write
        self.check(ok, "write failed: %r" % ( backup, ))
        self.check(os.path.isfile(backup), "no backup file %r" % backup)
        self.check(self.confirmations and self.confirmations[-1][1] == PLL_WARNING, "PLL warning missing")
        cfg = lbgpsdo.GPSDO()
        state = lbgpsdo.GPSDODevice(self.clock().dinfo())
        try:
            cfg.update(**state.read_config(update = False))
        finally:
            state.close()
        freq = cfg.freqplan()[0]
        self.check(freq['fout2'] == 27000000 and freq['fout1'] == 10000000 and cfg.level == 3,
                   "clock has %s / %s at level %s" % ( freq['fout1'], freq['fout2'], cfg.level ))

        # The status read after the write enables the editor again.
        yield "waiting for the status after the write", lambda: app.snapshot and app.snapshot['config']['level'] == 3 \
            and not app.editor_dirty and app.freq_vars[2].get() == "27 MHz" and editable()
        app.last_write = None
        sent = len(self.clock().commands)
        app.out_vars[2].set(False)
        app.write_button.invoke()
        yield "switching output 2 off", lambda: app.last_write is not None
        self.check(app.last_write[0], "switching output 2 off failed: %r" % ( app.last_write[1], ))
        new = self.clock().commands[sent:]
        self.check(not any(c[1] == 4 for c in new), "switching an output reprogrammed the PLL")
        self.check(self.clock().state[0] == 1, "output 2 still on")
        self.check(self.confirmations[-1][1] == "", "PLL warning shown for an output switch")

        yield "waiting for the status with output 2 off", lambda: app.snapshot and not app.snapshot['config']['out2'] \
            and not app.editor_dirty and editable()
        app.last_write = None
        app.restore_file(backup)
        yield "restoring the backup", lambda: app.last_write is not None
        self.check(app.last_write[0], "restore failed: %r" % ( app.last_write[1], ))
        state = self.clock().state
        self.check(state[0] == 3 and state[1] == 0, "restore did not bring back outputs and level")
        yield "waiting for the status after the restore", lambda: app.snapshot and app.freq_vars[2].get() == "25 MHz" and not app.editor_dirty

        # Pull the USB cable and plug it in again.
        self.clock().connected = False
        yield "waiting for the window to notice the unplugged clock", lambda: app.session is None and app.searching
        self.check(app.banner.cget("text") == "Clock disconnected", "banner: %r" % app.banner.cget("text"))
        self.clock().connected = True
        yield "waiting for the window to find the clock again", lambda: app.session is not None and app.snapshot is not None and not app.searching

        # The clock stays connected but its settings cannot be read: the
        # window says so and waits longer each time instead of reopening it
        # every few seconds. Shorter waits keep the test quick.
        app.reconnect_s = 1
        self.clock().settings_read_fails = True
        yield "waiting for the window to give up reading the clock", lambda: app.failures >= 2 and app.session is None
        self.check(app.banner.cget("text") == "Cannot read the clock", "banner: %r" % app.banner.cget("text"))
        self.check(app.reconnect_at - time.monotonic() > 1, "no longer wait after the second failure")
        self.clock().settings_read_fails = False
        yield "waiting for the window to read the clock again", lambda: app.session is not None and app.snapshot is not None \
            and not app.searching and app.failures == 0
        app.reconnect_s = RECONNECT_S

        # A clock on firmware 1.05 has no room for receiver data: it is never
        # asked, and the receiver controls say so.
        app._close_session()
        app.submit('simulate', use_simulation, "fw105")
        yield "opening a clock on firmware 1.05", lambda: app.session is not None and app.receiver is not None \
            and 'receiver' not in app.pending and not app.busy()
        self.check(app.receiver['receiver_data'] is False, "receiver view: %r" % app.receiver)
        self.check(app.receiver_button.instate([ "disabled" ]) and app.auto_receiver_check.instate([ "disabled" ]),
                   "receiver controls still usable")
        self.check(app.receiver_age.cget("text") == "not available on this clock",
                   "receiver age: %r" % app.receiver_age.cget("text"))
        self.check(not [ c for c in self.clock().commands if c[1] == 8 ], "a receiver query was sent")

        # A clock in factory state that reports no usable serial: the user
        # picks it, its 6.1 GHz oscillator is no fault, and it can be changed
        # because it is the only one.
        app._close_session()
        app.submit('simulate', use_simulation, "factory")
        yield "waiting for the choice of a clock", lambda: app.banner.cget("text") == "Select a clock" and not app.busy()
        app.device_box.current(0)
        app._on_device_selected()
        yield "opening a clock without a serial", lambda: app.session is not None and app.receiver is not None \
            and 'receiver' not in app.pending and editable()
        self.check(app.banner.cget("text").startswith("Locked"), "banner: %r" % app.banner.cget("text"))
        self.check(not app.snapshot['errors'], "factory setting refused: %r" % app.snapshot['errors'])
        app.last_write = None
        app.level_var.set(app.level_choices[2])
        app.write_button.invoke()
        yield "changing the only clock without a serial", lambda: app.last_write is not None
        self.check(app.last_write[0], "write failed: %r" % ( app.last_write[1], ))
        self.check(self.confirmations[-1][1] == ONLY_CLOCK_WARNING, "review does not mention the missing serial")
        self.check(self.clock().state[1] == 2, "drive level not changed")


    def _state(self):
        app = self.app
        lines = app.log_text.get("1.0", "end").strip().splitlines()[-15:]
        return "\n  pending jobs: %s\n  session: %s, searching: %s\n  banner: %r\n  window log:\n    %s" % \
            ( sorted(app.pending) or "none", "open" if app.session else "none", app.searching,
              app.banner.cget("text"), "\n    ".join(lines) or "(empty)" )


    def _run(self):
        try:
            if self.failed is None:
                if self.waiting is None or self.waiting():
                    self.step, self.waiting = next(self.steps)
                if time.monotonic() > self.deadline:
                    self.fail("timed out while %s%s" % ( self.step, self._state() ))
        except StopIteration:
            self.done = True
        except Exception:
            self.fail(traceback.format_exc())
        if self.failed is not None or self.done:
            self.app.close()
            return
        self.app.root.after(100, self._run)


#
# Entry point
#

def check_hidapi():
    """
    Load the real hidapi bindings and enumerate devices once. Used by the
    smoke test of packaged builds to prove hidapi is bundled.
    """

    saved = lbgpsdo.hid
    lbgpsdo.hid = None
    try:
        h = lbgpsdo._hid()
        found = list(GPSDODevice.enumerate())
        backend = h.module.__name__ if isinstance(h, lbgpsdo._CythonHidapi) else getattr(h, "__name__", type(h).__name__)
        return backend, len(found)
    finally:
        lbgpsdo.hid = saved


def build_parser():
    parser = argparse.ArgumentParser(
        prog = "lbgpsdo-gui",
        description = "Desktop window for Leo Bodnar GPS Reference Clocks (LBE-1418 family and Mini).")
    parser.add_argument('--version', action = 'version', version = "%(prog)s " + __version__)
    parser.add_argument('--passive', action = 'store_true',
                        help = "Monitor status and settings only. No receiver polls, setup checks or clock commands")
    parser.add_argument('--simulate', nargs = '?', const = "normal", metavar = "KIND",
                        help = "Use a simulated clock instead of hardware: normal (default), ublox7, nofix, fw105, factory or mini")
    parser.add_argument('--smoke-test', action = 'store_true',
                        help = "Run a scripted check against a simulated clock and exit (for CI)")
    parser.add_argument('--require-hidapi', action = 'store_true',
                        help = "With --smoke-test: fail unless the real hidapi bindings load")
    parser.add_argument('--smoke-report', metavar = "FILE",
                        help = "With --smoke-test: also write the result to FILE (a windowed program has no console)")
    return parser


def _say(stream, text, report = None):
    # A windowed program on Windows has no stdout or stderr at all.
    if stream is not None:
        stream.write(text + "\n")
        stream.flush()
    if report:
        with open(report, "a", encoding = "utf-8") as f:
            f.write(text + "\n")


def main(argv = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.simulate = simulation_spec(args.simulate)
    except ValueError as e:
        parser.error(str(e))
    if args.passive and (args.smoke_test or args.require_hidapi):
        parser.error("--passive cannot be combined with smoke testing")
    if args.require_hidapi and args.simulate is not None:
        parser.error("--require-hidapi cannot be combined with a requested simulation")

    report = args.smoke_report
    if tk is None:
        _say(sys.stderr, "The desktop window needs tkinter. On Debian and Ubuntu: sudo apt install python3-tk", report)
        return 1

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    smoke = None
    if args.smoke_test:
        if args.require_hidapi:
            try:
                backend, count = check_hidapi()
            except Exception as e:
                _say(sys.stderr, "smoke test: hidapi does not load: %s" % e, report)
                return 1
            _say(sys.stdout, "smoke test: hidapi loads (%s), %d clock(s) attached" % ( backend, count ), report)
        args.simulate = "ublox7"
        import tempfile
        os.environ['LBGPSDO_BACKUPS'] = tempfile.mkdtemp(prefix = "lbgpsdo-smoke-")

    root = tk.Tk()
    app = App(root, simulate = args.simulate, passive = args.passive)
    if args.smoke_test:
        smoke = SmokeTest(app)
    root.mainloop()

    if smoke is not None:
        if smoke.failed or not smoke.done:
            _say(sys.stderr, "smoke test FAILED: %s" % ( smoke.failed or "window closed early" ), report)
            return 1
        _say(sys.stdout, "smoke test passed: status, receiver, self-test, frequency and level change, "
                         "output switch without PLL change, restore, reconnect after unplug, unreadable clock, clock without receiver data", report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
