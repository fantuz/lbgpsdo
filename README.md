Leo Bodnar GPSDO Configuration Utility
======================================

<!-- project-badges:start -->
<p align="center">
  <a href="https://github.com/fantuz/lbgpsdo/actions/workflows/ci.yml?query=branch%3Amaster"><img src="https://github.com/fantuz/lbgpsdo/actions/workflows/ci.yml/badge.svg?branch=master" alt="Tests and desktop packages on master" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/actions/workflows/publish.yml?query=branch%3Amaster"><img src="https://github.com/fantuz/lbgpsdo/actions/workflows/publish.yml/badge.svg?branch=master" alt="Verified release packages" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/releases/latest"><img src="https://img.shields.io/github/v/release/fantuz/lbgpsdo?sort=semver&amp;logo=github" alt="Latest release" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/releases"><img src="https://img.shields.io/github/downloads/fantuz/lbgpsdo/total?logo=github&amp;label=downloads" alt="Downloads" height="20"></a>
  <br>
  <a href="https://github.com/fantuz/lbgpsdo/releases/latest"><img src="https://img.shields.io/badge/Windows-x64_%7C_Arm64-0078d4" alt="Windows packages for x64 and Arm64" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/releases/latest"><img src="https://img.shields.io/badge/macOS-Apple_silicon_%7C_Intel-333333?logo=apple&amp;logoColor=white" alt="macOS packages for Apple silicon and Intel" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/releases/latest"><img src="https://img.shields.io/badge/Linux-x86--64_%7C_Arm64-6e5719?logo=linux&amp;logoColor=white" alt="Linux packages for x86-64 and Arm64" height="20"></a>
  <a href="docs/desktop.md#download"><img src="https://img.shields.io/badge/packages-no_Python_needed-2E7D32" alt="The packages run without a Python installation" height="20"></a>
  <br>
  <a href="#desktop-app"><img src="https://img.shields.io/badge/desktop_app-lbgpsdo--gui-365aa2" alt="Desktop app" height="20"></a>
  <a href="#usage"><img src="https://img.shields.io/badge/command_line-lbgpsdo_%7C_lbe142x-365aa2" alt="Command line tools lbgpsdo and lbe142x" height="20"></a>
  <a href="web/README.md"><img src="https://img.shields.io/badge/browser_monitor-WebHID,_read--only-365aa2" alt="Read-only browser monitor over WebHID" height="20"></a>
  <a href="#python-api"><img src="https://img.shields.io/badge/API-Python-365aa2?logo=python&amp;logoColor=white" alt="Python API" height="20"></a>
  <a href="#monitoring"><img src="https://img.shields.io/badge/metrics-Prometheus-365aa2?logo=prometheus&amp;logoColor=white" alt="Prometheus metrics from the lock monitor" height="20"></a>
  <br>
  <a href="#hardware-testing-status"><img src="https://img.shields.io/badge/LBE--1418-checked_on_a_real_clock-2E7D32" alt="LBE-1418: status, backup, self-test and drive level run on a real clock; frequency changes not yet" height="20"></a>
  <a href="#hardware-testing-status"><img src="https://img.shields.io/badge/Mini-simulated_clock-507269" alt="Mini GPS Reference Clock: tested on the simulated clock" height="20"></a>
  <a href="#hardware-testing-status"><img src="https://img.shields.io/badge/LBE--1421-used_by_the_upstream_author-507269" alt="LBE-1421: used on a real clock by the upstream author" height="20"></a>
  <a href="#hardware-testing-status"><img src="https://img.shields.io/badge/LBE--1420_%7C_LBE--1423-no_hardware_test_yet-8a6d00" alt="LBE-1420 and LBE-1423: not tested on hardware with this tool" height="20"></a>
  <br>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.10 or newer" height="20"></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/tests-Python_3.10_%7C_3.12_%7C_3.13-3776AB?logo=python&amp;logoColor=white" alt="Tests run on Python 3.10, 3.12 and 3.13" height="20"></a>
  <a href="COPYING.md"><img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue" alt="GPL-3.0-or-later license" height="20"></a>
  <a href=".github/dependabot.yml"><img src="https://img.shields.io/badge/Dependabot-weekly-025E8C?logo=dependabot&amp;logoColor=white" alt="Weekly Dependabot updates" height="20"></a>
  <a href="https://github.com/hamarituc/lbgpsdo"><img src="https://img.shields.io/badge/fork_of-hamarituc%2Flbgpsdo-6e7781" alt="Fork of hamarituc/lbgpsdo" height="20"></a>
  <br>
  <a href="https://github.com/fantuz/lbgpsdo/commits/master"><img src="https://img.shields.io/github/last-commit/fantuz/lbgpsdo/master" alt="Last commit on master" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/graphs/commit-activity"><img src="https://img.shields.io/github/commit-activity/m/fantuz/lbgpsdo" alt="Commit activity" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/issues"><img src="https://img.shields.io/github/issues/fantuz/lbgpsdo" alt="Open issues" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/pulls"><img src="https://img.shields.io/github/issues-pr/fantuz/lbgpsdo" alt="Open pull requests" height="20"></a>
  <a href="https://github.com/fantuz/lbgpsdo/discussions"><img src="https://img.shields.io/badge/discussions-community-507269" alt="Community discussions" height="20"></a>
</p>
<!-- project-badges:end -->

This project provides a desktop app, a set of command line utilities and a
Python API to calculate, analyze, retrieve and update the configuration of Leo
Bodnar GPSDO devices. The provided tools support the following devices:

| Tool         | USB ID      | Device                                                          |
|--------------|-------------|-----------------------------------------------------------------|
| `lbgpsdo.py` | `1dd2:2210` | Classic dual output "GPS Reference Clock" (part LBE-1418), Si5328 PLL, 450 Hz to 800 MHz |
| `lbgpsdo.py` | `1dd2:2211` | Classic "Mini GPS Reference Clock", single output               |
| `lbe142x.py` | `1dd2:2443` | LBE-1420, single output up to 1.6 GHz                           |
| `lbe142x.py` | `1dd2:2444` | LBE-1421 GPSDO Locked Clock Source, two outputs up to 1.4 GHz   |
| `lbe142x.py` | `1dd2:226f` | LBE-1423, same protocol as the LBE-1421                         |

Leo Bodnar sold the classic dual output unit as "Precision GPS Reference
Clock", part number LBE-1418; it has been replaced by the LBE-1421. Run
`lsusb | grep 1dd2` to see which USB ID your unit has.

The vendor firmware is closed source. Firmware updates need the vendor's
Windows tool Firmware Doctor; this project only configures the device.

Desktop app
-----------

`lbgpsdo-gui` shows the clock's PLL lock next to the GPS receiver's own fix
and changes output frequencies, output on/off and the drive level. Every
change is reviewed first, the current settings are backed up, and the clock is
read back afterwards. Clock > Run the self-test checks the clock without
changing anything (see [Self-test](#self-test)). It supports the `1dd2:2210`
and `1dd2:2211` clocks.

![The desktop app with a simulated clock](assets/screenshot.png)

Download it for your system from the
[latest release](https://github.com/fantuz/lbgpsdo/releases/latest); each
archive also holds the standalone command line tools `lbgpsdo` and `lbe142x`
and needs no Python installation:

| Windows | macOS | Linux |
|---------|-------|-------|
| [x64](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-windows-x86_64.zip) · [Arm64](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-windows-arm64.zip) | [Apple silicon](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-macos-arm64.zip) · [Intel](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-macos-x86_64.zip) | [x64](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-linux-x86_64.tar.gz) · [Arm64](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-linux-arm64.tar.gz) |

The builds are not signed. The [desktop app guide](docs/desktop.md) explains
the first start on each system, what the window shows, how changes are made
safe, and how to try it with a simulated clock (*Clock > Simulated clock*).
See [clock identity and read-back checks](docs/clock-safety.md) before
changing a real reference.

Browser monitor
---------------

Try the [read-only clock monitor](web/README.md) with a simulated dual
output or Mini clock. The demos include firmware 1.17 with the
[factory setting](#factory-setting-with-a-61-ghz-oscillator) and firmware
1.05 with an unlocked PLL. In a desktop
browser with WebHID you can also choose a classic clock to view status,
calculated output frequencies and the last minute of lock history.
Hardware support is experimental. From v0.4.9, open `clock-monitor.html`
directly in the unpacked desktop archive. The demos work offline without Python.
Starting with v0.4.7, the `web` folder and local startup instructions in
`README.txt` also support browsers that require a localhost connection.
For v0.4.6 or earlier, follow the [source checkout instructions](web/README.md)
in the current `master` branch.

Installation
------------

The desktop packages and new pip installs use
[`hidapi`](https://pypi.org/project/hidapi/). Both CLIs share the physical
device loader in `lbgpsdo_hid.py`. Keep that file beside the scripts when
running from source. On Debian or Ubuntu you can use the distribution's
`python3-hid` with the system interpreter. Linux prefers the `hidraw`
module for both discovery and opening.

Existing [`hid`](https://github.com/apmorton/pyhidapi) installations with
the native HIDAPI library still work from source. The two distributions
share the import name `hid`. When upgrading an older pip installation,
start a fresh virtual environment. Pip can leave the old provider installed
alongside the new one, in which case the tools refuse to open hardware.
There is no need to remove system packages. Offline planning, simulation
and backup inspection work from source without a HID binding.

You can run the scripts straight from a checkout, or install the package
with pip, which also puts the `lbgpsdo`, `lbe142x` and `lbgpsdo-gui` commands
on your `PATH`:

```
$ pip install git+https://github.com/fantuz/lbgpsdo
```

To run a checkout in a fresh Python environment on Linux or macOS:

```
$ virtualenv DIRECTORY
$ source DIRECTORY/bin/activate
$ pip install -r requirements.txt
```

The desktop app (`lbgpsdo_gui.py`, `lbgpsdo-gui`) also needs tkinter, which
Debian and Ubuntu ship as `python3-tk`.

For status and configuration reads on a clock already serving radios, use
`lbgpsdo-gui --passive`. It suppresses receiver queries and clock changes.
See the [desktop guide](docs/desktop.md) for selection and reconnect rules.

The classic `lbgpsdo` commands and desktop app can simulate a clock.
Set the environment variable `LBGPSDO_SIMULATE` to `normal`,
`ublox7` (its GPS flag says unlocked while the receiver has a fix), `nofix`,
`fw105` (firmware 1.05, whose status reports have no room for receiver data),
`factory` (like `ublox7`, with the factory setting and the serial
`0000000000`) or `mini`, or a comma separated list of them. Settings written to a simulated
clock live in memory only. The separate `lbe142x` CLI refuses device access
while this variable is set because it has no simulator.

```
$ LBGPSDO_SIMULATE=ublox7 ./lbgpsdo.py status
SIM00001  sim:0: SAT unlocked  PLL locked    Loss: 1
```

Setup
-----

On an **SDR box** host, keep its `60-sdr-box.rules` for clock access.
It uses `plugdev`. The rules of SDR box 0.21.0 or later mark the HID event with
`.SDR_BOX_CLOCK`, so the companion rule skips that device. Older rule
pairs can change the group to `usb`. Check `id`, the group, mode and ACL
of the actual HID node. Preserve the read-only LBE-142x service policy
even if a companion HID library requires a read/write handle.

On a **standalone Linux host**, `99-lbgpsdo.rules` in `/etc/udev/rules.d`
grants the `usb` group access to supported clock HID nodes and the serial
port of the LBE-1421 and 1423. The rule tags them with `uaccess`. Console
access depends on local seat policy. Reload with
`sudo udevadm control --reload-rules`. The rules take effect on the next
device event. Schedule that during maintenance and leave an in-service
reference connected.

If you do not already have a `usb` system group, you must create one and add
your username to the group

```
# groupadd -r -U ${USERNAME} usb
```

where `${USERNAME}` is your local username. Then you will need to re-login for
the changes to be applied.

The `doctor` command checks the whole chain and says what is missing: the
hidapi library, the udev rule and the permissions of each device node (Linux),
and whether each device answers and is locked. It exits with code 1 if a check
failed. With `--receiver` it also asks each clock's GPS receiver for its own
fix (see [Showing status](#showing-status)).

```
$ ./lbgpsdo.py doctor --receiver
[OK  ] python                       Python 3.12.3
[OK  ] hidapi                       python 'hidapi' package (python3-hid) loaded, using its hidraw module
[OK  ] udev rule                    found /etc/udev/rules.d/99-lbgpsdo.rules
[OK  ] device G42610 (/dev/hidraw0) GPS Reference Clock (dual output, LBE-1418 family), firmware 1.17, GPS flag locked, PLL locked, loss count 1, output 1 10000000 Hz, output 2 25000000 Hz
[OK  ] receiver G42610              3D fix (valid), 9 of 12 satellites used, best 41 dB-Hz, antenna OK, time +-25 ns, frequency +-0.31 ppb
```

The firmware version is the USB release number read as binary coded decimal,
as `lsusb` shows it and the vendor numbers it: `bcdDevice` 0x0117 is
firmware 1.17. Versions before 0.4.0 printed it as 1.23.

For local permission errors, check the udev rule above.
`doctor` can include device identifiers and paths. For a smaller report
to share, use the following commands.

### Diagnostics for classic and Mini clocks

The following commands are available in the current source and in desktop
packages starting with v0.4.7.

```sh
lbgpsdo report
lbgpsdo report --json
lbgpsdo inspect-backup save.json --json
```

`report` reads one status report and the clock settings without requesting
receiver data or sending configuration commands. Select one clock with
`--serial` or `--device` if needed. The report includes UTC, app version,
OS, architecture, backend, model, firmware, PLL lock, the clock's GPS flag,
loss count, report length, calculated oscillator frequency and any restore
limit errors. It omits serial numbers, USB paths, raw reports, positions,
output settings and backend error text. Review the result before sharing.
Nothing is uploaded. A simulation is labelled explicitly.

An exit code of 0 means both reads succeeded. Check the reported flags and
warnings separately. An oscillator outside the checked range produces a
`fosc` warning even when the PLL is locked. The
[factory setting](#factory-setting-with-a-61-ghz-oscillator) of 6.1 GHz does
not. A GPS flag alone cannot establish the
receiver's fix. An access or read failure returns 1 and preserves any
available fields.

For a hardware-free example on Linux or macOS, run
`LBGPSDO_SIMULATE=ublox7 lbgpsdo report --json`. To check a saved file
without opening a clock on any platform, see
[Inspect a clock backup offline](docs/inspect-backup.md).

Usage
-----

The tools provide a set of subcommands for different tasks. Call them
without specifying a subcommand to get a list of the available commands.

```
$ ./lbgpsdo.py --help
usage: lbgpsdo.py [-h] [--version]
                  {list,l,status,s,detail,d,report,inspect-backup,modify,m,backup,b,restore,r,identify,i,analyze,a,compute,c,preset,gps,g,monitor,M,doctor,selftest,pll,p} ...

Configuration utility for Leo Bodnar GPS Reference Clocks (dual output
LBE-1418 family and Mini).

positional arguments:
  {list,l,status,s,detail,d,report,inspect-backup,modify,m,backup,b,restore,r,identify,i,analyze,a,compute,c,preset,gps,g,monitor,M,doctor,selftest,pll,p}
    list (l)            List devices
    status (s)          Show lock status of a device
    detail (d)          Show details of a device
    report              Read a diagnostic summary without identifiers or receiver queries
    inspect-backup      Check a settings backup offline without accessing a clock
    modify (m)          Change configuration of a single device
    backup (b)          Save configuration of a device
    restore (r)         Restore configuration of a device
    identify (i)        Identify output channel of a device
    analyze (a)         Analyze a configuration
    compute (c)         Compute PLL settings for output frequencies
    preset              List, show, apply or save named configurations
    gps (g)             Show GPS receiver data streamed by the device
                        (experimental)
    monitor (M)         Log lock status over time, optionally as Prometheus
                        metrics
    doctor              Check hidapi, udev rule, permissions and devices
    selftest            Read-only check of a clock: transfers, settings, PLL,
                        receiver, antenna, fix and the receiver's time and
                        frequency accuracy
    pll (p)             Show PLL diagram

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
```

All `lbgpsdo.py` commands return a non-zero exit code on errors: `1` for
device errors (no device, no access, timeout), `2` for invalid parameters.

### LBE-142x series

#### Listing devices

The `list` command shows all connected devices.

```
$ ./lbe142x.py list
1dd2:2444 /dev/hidraw1      0C7BB80E7123  LBE-1421 GPSDO Locked Clock Source
```

The list contains the USB vendor and product IDs as well as the device path,
the serial number of the GPSDO and the product string.

#### Showing configuration

The `detail` command shows the configuration of a device. If more than one
device is connected, you must select the proper device by its serial number
or device path.

```
$ ./lbe142x.py detail
Device information
------------------
VID, PID:     0x1dd2:0x2444
Device:       /dev/hidraw1
Product:      LBE-1421 GPSDO Locked Clock Source
Model:        LBE-1421
Manufacturer: Leo Bodnar Electronics
S/N:          0C7BB80E7123
Firmware:     1.09

Device status
-------------
SAT lock:     LOCKED
PLL lock:     LOCKED
Antenna:      OK
Mode:         PLL

Output settings
---------------
Output 1:      10000000 Hz  level: NORMAL
Output 2:      25000000 Hz  level: NORMAL
```

The LBE-1420 has one output and doesn't report whether it is enabled.

On the LBE-1421, `detail` also shows the configured GNSS systems and receiver
dynamic model when the status report contains those fields. Use the NMEA
monitor below for live satellite data. The optional
`receiver` object in `detail --json` and `status --json` includes `systems`,
`gnss_mask`, `dynamic_code` and `dynamic_model`. Unconfirmed model codes keep
their numeric value with a null model name. Short or zero-padded reports
omit this object. Reading these fields sends no configuration commands.

`detail --json` and `list --json` give the same as JSON. `status` prints one
line per device; `status --check` exits with 0 if every device has GPS and
PLL lock, 3 if not, and 1 if no device was found.

#### Modify configuration

You can alter the configuration of a device by means of the `modify` command.
Specify the parameters to alter on the command line.

This command will set the Output channel to a frequency of 10MHz and channel 2
to 25MHz.

```
$ ./lbe142x.py modify --f1 10000000 --f2 25000000
```

Without `--save` a frequency is temporary and lost at power off; with
`--save` it is stored in flash. Frequencies are whole Hz (`10e6` is accepted)
and checked against the model's range (1 Hz to 1.6 GHz on the LBE-1420, 1 Hz
to 1.4 GHz on the LBE-1421/1423) before anything is sent. Settings that only
exist on the LBE-1421/1423 (output 2, 1PPS) are refused on the LBE-1420.
After the change the status is read back and the command fails if it doesn't
match; `--no-verify` skips that.

To see the available parameters use the help feature of the command.

```
Configuration:
  --f1 HZ            Output 1 frequency in Hz (e.g. 10000000 or 10e6)
  --f2 HZ            Output 2 frequency in Hz (LBE-1421/1423)
  --save             Save the frequencies to flash memory (default: temporary
                     until power off)
  --pll              Set PLL mode
  --fll              Set FLL mode
  --enable1          Enable output 1
  --disable1         Disable output 1
  --pps-enable       Enable PPS signal on output 1 (LBE-1421/1423)
  --pps-disable      Disable PPS signal on output 1 (LBE-1421/1423)
  --level1-low       Output 1 drive low level
  --level1-normal    Output 1 drive normal level
  --enable2          Enable output 2
  --disable2         Disable output 2
  --level2-low       Output 2 drive low level
  --level2-normal    Output 2 drive normal level
  --no-verify        Don't read the status back after the change
```

The upstream options `--out1-enable`, `--out1-disable`, `--out2-enable`
and `--out2-disable` are aliases for `--enable1`, `--disable1`, `--enable2`
and `--disable2` respectively. The same model checks apply to both spellings.
Opposing settings for one output, drive level, PPS or clock mode return
exit code 2 before opening the clock. Both CLIs reject conflicting output
switches, including mixed spellings of the LBE-142x options.

For automation, `lbe142x modify --json` returns a single JSON object.
`ok` reports whether the command completed successfully. Require
`verified: true` if every requested setting must match the clock's read-back.

| `verification` | Meaning |
| --- | --- |
| `verified` | Every requested setting matched. |
| `partial` | The readable settings matched. The LBE-1420 cannot report its output switch. |
| `unavailable` | Only the LBE-1420 output switch was requested. Check the output independently. |
| `skipped` | Verification was disabled or no settings were requested. |
| `mismatch` | A readable setting differed. The same object includes `error` and the expected and observed values in `mismatch`. The process exits with code 1. |

`unverifiable` lists requested fields the device cannot report, such as
`out1` on the LBE-1420. In text mode the CLI warns on standard error.
A successful read-back checks the settings reported by the clock. Checking
the physical output requires an independent measurement.

#### Identify device

The `identify` command let the channels LEDs blink to identify the device.

```
$ ./lbe142x.py identify
```

#### GPS monitor and 1PPS timing

The LBE-1421 and LBE-1423 also appear as a USB serial port (`/dev/ttyACM*`)
which carries the NMEA output of the GPS receiver; the 1PPS signal drives the
port's DCD line. `monitor` finds that port through sysfs (or take `--port`),
and prints position, fix, satellites and the measured 1PPS interval once per
second; `--json` prints one JSON object per line.

```
$ ./lbe142x.py monitor
2026-12-20 12:35:19.00  3D     used  8/12  lat +47.376900 lon +8.541700 alt 450.2 m  PPS 10 edges, interval 1000.0 ms (min 999.0, max 1001.0)
```

The interval is measured with the computer's clock while polling the DCD
line every 20 ms, so it shows whether the 1PPS is present and roughly
regular. It is not a precision timing measurement. Access to the serial port
needs the `dialout` group or the udev rule.

### Classic GPSDO

Configuring the classic Leo Bodnar GPSDO by hand requires a detailed
understanding of the internal PLL and the constraints for the different
intermediate frequencies and dividers. The `compute` command (see below) does
this for you.

#### Listing devices

The `list` command shows all connected devices.

```
$ ./lbgpsdo.py list
1dd2:2210 /dev/hidraw0      G42610  GPS Reference Clock
```

The list contains the USB vendor and product IDs as well as the device path,
the serial number of the GPSDO and the product string.

#### Showing status

The `status` command shows the status of all connected devices.

```
$ ./lbgpsdo.py status
G42610    /dev/hidraw0: SAT unlocked  PLL locked    Loss: 1
```

The output shows the lock status of satellite receiver and the PLL and contains
the number of instants where the satellite connection was lost. The satellite
status can be wrong, see
[SAT unlocked although the receiver has a fix](#sat-unlocked-although-the-receiver-has-a-fix).

If more than one device is present, you can limit the list to specific devices
by applying a filter based on the serial number or the device path.

```
$ ./lbgpsdo.py status -s G42610
G42610    /dev/hidraw0: SAT unlocked  PLL locked    Loss: 1
```

For monitoring scripts, `--check` sets the exit code: `0` if every device has
satellite and PLL lock, `3` if one has not, `1` if no device was found.

```
$ ./lbgpsdo.py status --check || echo "GPSDO not locked"
```

`--receiver` (`-r`) also asks the GPS receiver for its own fix, satellites,
antenna status and clock accuracy, the way `gps --poll` does, but without the
position. Both values are shown: the clock's flag and the receiver's fix.
`--check` then counts a clock as locked when its PLL is locked and the
receiver has a valid fix; if the receiver does not answer, the clock's flag
decides as before. Use it on clocks whose GPS flag is wrong. A clock that
cannot pass receiver data on (firmware 1.05, see
[Which firmware passes receiver data on](#which-firmware-passes-receiver-data-on))
is not asked: the receiver line says "not asked" and the clock's flag decides.

```
$ ./lbgpsdo.py status --receiver --check
G42610    /dev/hidraw0: SAT unlocked  PLL locked    Loss: 1
          receiver: 3D fix (valid), 9 of 12 satellites used, best 41 dB-Hz, antenna OK, time +-25 ns, frequency +-0.31 ppb
          note: the clock's GPS flag disagrees with its receiver; going by the receiver (the flag is wrong on some clocks, see README)
          LOCKED
```

With `--json` each device gets a `receiver` object, and its `status` gets
`gps_from` (`receiver` or `clock flag`) and `flag_disagrees`. The receiver's
time and frequency accuracy (`time_acc_ns`, `freq_acc_ppb`) are its own
estimates from UBX NAV-PVT and NAV-CLOCK, given only while it has a fix.

If the device sends no status report within two seconds, the command fails
with a timeout error instead of waiting forever.

#### Self-test

`selftest` checks a clock without changing anything. It reads ten status
reports, reads the settings twice and compares them, checks the frequency
plan, saves a backup to a temporary file and reads it back, and asks the
receiver for its version, antenna status, fix, satellites and the accuracy of
its own clock. It sends nothing but status reads and receiver queries without
payload, so it is safe on a clock that feeds other equipment.

```
$ ./lbgpsdo.py selftest
Self-test of G42610 (/dev/hidraw0), nothing is written to the clock
[OK  ] device              GPS Reference Clock (dual output, LBE-1418 family) (1dd2:2210), serial G42610, firmware 1.17
[OK  ] status reports      10 reports in 0.50 s, loss count 1
[OK  ] PLL lock            locked in all 10 reports
[OK  ] settings            read twice, both reads agree
[OK  ] frequency plan      output 1 10000000 Hz, output 2 25000000 Hz, drive 32 mA
[OK  ] backup              saved to a temporary file and read back unchanged
[OK  ] receiver            u-blox, software 1.00 (59842), hardware 00040007
[OK  ] antenna             OK, power on, jamming indicator ok, noise 82, gain 41.5 %
[OK  ] fix                 3D fix, valid
[OK  ] satellites          9 of 12 used, 31.1 dB-Hz on average for the used ones, best 41 dB-Hz
[OK  ] reference accuracy  receiver's own estimate: time +-25 ns, frequency +-0.31 ppb, +-0.0031 Hz at 10000000 Hz. The outputs follow the receiver through the PLL; their real error is best measured against another reference
[WARN] GPS flag            the clock reports GPS unlocked, its receiver has a fix. Known fault of some clocks (LBE-1418 with u-blox 7, firmware 1.17); judge lock by the receiver and the PLL
[OK  ] lock                locked: PLL locked and GPS by the receiver
PASSED: 0 failed, 1 warnings
```

The exit code is 1 if a check failed (PLL unlocked, settings that read back
differently, an antenna short or open), else 0; with `--strict` it is 3 if a
check warned. `--json` gives every check with its measured values.

The reference accuracy is the receiver's estimate of its own time and
frequency error. The PLL is steered by the receiver, so this is a lower bound
for the outputs: to calibrate a radio against the clock, compare the output
with another reference, for example a broadcast transmitter, as in
[SAT unlocked although the receiver has a fix](#sat-unlocked-although-the-receiver-has-a-fix).

#### Showing configuration

The `detail` command shows the configuration of a device. If more than one
device is connected, you must select the proper device by its serial number
or device path.

```
$ ./lbgpsdo.py detail
Device information
------------------
VID, PID:     0x1dd2:0x2210
Device:       /dev/hidraw0
Product:      GPS Reference Clock
Model:        GPS Reference Clock (dual output, LBE-1418 family)
Manufacturer: Leo Bodnar
S/N:          G42610
Firmware:     1.17

Device status
-------------
Loss count:   1
SAT lock:     unlocked
PLL lock:     LOCKED

Output settings
---------------
Output 1:     25.000 MHz
Output 2:     10.000 MHz
Phase:         0.000 °
Drive level:       8 mA

PLL settings
------------
N3     =       3  Input divider factor
N2_HS  =      10  Feedback divider factor
N2_LS  =     270
N1_HS  =       9  Output common divider factor
NC1_LS =      24  Output 1 divider factor
NC2_LS =      60  Output 2 divider factor
SKEW   =      +0  Clock skew
BWSEL  =      15  Loop bandwidth code

Frequency plan
--------------
fin    =                         6000000 Hz     GPS reference frequency
f3     =    2000000/   1 Hz =    2000000 Hz     Phase detector frequency
fosc   = 5400000000/   1 Hz = 5400000000 Hz     Oscillator frequency
fout1  =   25000000/   1 Hz =   25000000 Hz     Output 1 frequency
fout2  =   10000000/   1 Hz =   10000000 Hz     Output 2 frequency
phase  =          0/   1 s  =      0.000 s      Phase offset output 1 --> 2
       =          0/   1 °  =      0.000 °      Phase angle w.r.t output 2
pres   =          5/   3 ns =      1.667 ns     Phase offset resolution
       =          6/   1 °  =      6.000 °
```

#### Modify configuration

You can alter the configuration of a device by means of the `modify` command.
Specify the parameters to alter on the command line.

This command will set the Output channel 1 divider to 12 and disable Output
channel 2.

```
$ ./lbgpsdo.py modify --nc1-ls 12 --disable-out2
```

After writing, every command reads the configuration back and fails if the
device reports different values. `--no-verify` skips that check. This applies
to `modify`, `restore`, `analyze`, `compute` and `preset apply`. Reads can
take up to three attempts. Commands that change the clock are sent once
after checking its USB identity, even with `--no-verify`.

Some clocks report the serial number `0000000000`, which identifies no clock.
Commands that change something refuse such a clock unless you add
`--only-clock`. They then check that it is the only connected clock of its
model (see [clock identity](docs/clock-safety.md#clocks-without-a-usable-serial)).

```
$ ./lbgpsdo.py modify --level 16 --only-clock
```

To see the available parameters use the help feature of the command.

```
Configuration:
  --fin HZ              GPS reference frequency
  --n3 N                Input divider factor
  --n2-hs N             Feedback divider factor (high speed)
  --n2-ls N             Feedback divider factor (low speed)
  --n1-hs N             Output divider factor (high speed)
  --nc1-ls N            Output 1 divider factor (low speed)
  --nc2-ls N            Output 2 divider factor (low speed)
  --skew N              Output 2 clock skew
  --bw MODE             Bandwidth mode
  --enable-out1         Enable output 1
  --disable-out1        Disable output 1
  --enable-out2         Enable output 2
  --disable-out2        Disable output 2
  --level CURRENT       Output drive level in mA
```

The drive level applies to both outputs. Measured on one LBE-1418, output 1 at
10 MHz into a 50 Ω terminator:

| `--level` | Peak to peak |
|-----------|--------------|
| 8         | 1.06 V       |
| 16        | 1.56 V       |
| 24        | 1.92 V       |
| 32        | 2.10 V       |

Terminate the cable with 50 Ω before connecting equipment. On an open cable the
same output peaked at about +4.2 V and -2.4 V at 16 mA.

To check the effect of your changes, append the `--show-freq` parameter. By
appending `--pretend` the changes are only shown, but not uploaded to the
device.

If you specify an invalid configuration an error is written out.

```
$ ./lbgpsdo.py modify --nc1-ls 13 --disable-out2
Parameter error:
nc1_ls: Output 1 divider NC1_LS must be 1 or even.
```

#### Computing settings from frequencies

The `compute` command finds the PLL settings for the output frequencies you
want, so you don't have to work out the dividers yourself. It works without a
device.

```
$ ./lbgpsdo.py compute --f1 10000000 --f2 25000000
...
PLL settings
------------
N3     =       4  Input divider factor
N2_HS  =      11  Feedback divider factor
N2_LS  =     250
N1_HS  =      11  Output common divider factor
NC1_LS =      50  Output 1 divider factor
NC2_LS =      20  Output 2 divider factor
...
fin    =                         8000000 Hz     GPS reference frequency
f3     =    2000000/   1 Hz =    2000000 Hz     Phase detector frequency
fosc   = 5500000000/   1 Hz = 5500000000 Hz     Oscillator frequency
fout1  =   10000000/   1 Hz =   10000000 Hz     Output 1 frequency
fout2  =   25000000/   1 Hz =   25000000 Hz     Output 2 frequency
```

Frequencies are given in Hz and may be written as `10e6` or as a fraction like
`1000000/3`. Only exact solutions are accepted. Among them `compute` picks the
one with the highest phase detector frequency f3, which gives the lowest PLL
phase noise. Reference frequencies are taken from integer fractions of 48 MHz
up to 10 MHz, because the u-blox timepulse is derived from a 48 MHz clock and
those come out without timepulse jitter. If none of them fits, a reference
frequency that divides the output frequencies is used. Use `--fin` to set the
reference frequency yourself, or `--keep-fin` to keep the one of the loaded
configuration.

Both outputs share the oscillator and the N1_HS divider, so not every pair of
frequencies is possible. If you leave out `--f2`, output 2 gets the same
divider as output 1 and its enable state is left unchanged; `--f1` enables
output 1 and `--f2` enables output 2.

`compute` takes the same input and output options as `analyze` (described
below). To program a device directly, read its current configuration and
write the result back:

```
$ ./lbgpsdo.py compute -I -O --f1 10000000 --f2 25000000 --verify
```

#### Machine readable output

`list`, `status`, `detail`, `modify`, `restore`, `analyze`, `compute` and `gps`
accept `--json` (`-j`) and then write JSON to stdout. Errors are reported as
`{"ok": false, "error": ...}` with the same exit codes as in text mode.

```
$ ./lbgpsdo.py status --json
[
  {
    "vid": 7634,
    "pid": 8720,
    "usb_id": "1dd2:2210",
    "model": "GPS Reference Clock (dual output, LBE-1418 family)",
    "path": "/dev/hidraw0",
    "product": "GPS Reference Clock",
    "manufacturer": "Leo Bodnar",
    "serial": "G42610",
    "firmware": "1.17",
    "status": {
      "loss_count": 1,
      "sat_lock": false,
      "pll_lock": true,
      "locked": false
    }
  }
]
```

`detail --json` adds `config` (all settings, with the drive level also in mA
as `level_ma`), `freq` (every frequency of the plan as
`{"value": float, "exact": "numerator/denominator"}`), `errors`, `notes`
(unusual values that are no errors) and `valid`.

#### Backup and restore configuration

You can save the configuration of a device by means of the `backup` command.

```
$ ./lbgpsdo.py backup --output-file save.json
```

It will produce a JSON file containing the configuration. The file is only
written once the configuration was read successfully, through a temporary
file, so a failed backup never destroys an older one. `--output-file -`
writes to stdout.

```
{
  "out1": true,
  "out2": false,
  "level": 0,
  "fin": 6000000,
  "n3": 3,
  "n2_hs": 10,
  "n2_ls": 270,
  "n1_hs": 9,
  "nc1_ls": 12,
  "nc2_ls": 60,
  "skew": 0,
  "bw": 15
}
```

The file also holds a `meta` object with the serial number, model, firmware,
output frequencies, time and tool version. The serial and USB model bind
the backup to that clock. If the clock reports no usable serial, only the
model does. If the saved settings fail the standard restore
checks, `meta.restore_warning` explains why. The desktop warns before the
change and after a manual save. The CLI prints the warning on standard
error when saving such a configuration. Keep the file for reference.
Older files without metadata still work. See
[restoring a replacement clock](docs/clock-safety.md#replacement-clocks)
for the explicit same-model migration option.

You can even modify the file yourself with a text editor. `restore` checks the
types of all values (an integer must not be written as `true` or `"6000000"`)
and validates the complete frequency plan before anything is sent.

To restore the configuration use the `restore` command.

```
$ ./lbgpsdo.py restore --input-file save.json
```

#### Presets

Presets are named configurations. Built-in presets name target frequencies,
which `compute` turns into divider settings; saved presets hold a complete
configuration like a backup.

```
$ ./lbgpsdo.py preset list
10m          builtin  10 MHz on output 1 and 2 (common lab and SDR reference)
10m-25m      builtin  10 MHz on output 1, 25 MHz on output 2
10m-27m      builtin  10 MHz on output 1, 27 MHz on output 2
1m           builtin  1 MHz on output 1 and 2
25m          builtin  25 MHz on output 1 and 2
27m          builtin  27 MHz on output 1 and 2
28m8         builtin  28.8 MHz on output 1 and 2 (RTL-SDR clock)

$ ./lbgpsdo.py preset show 10m-25m              # frequency plan, no device needed
$ ./lbgpsdo.py preset apply 10m-25m -I -O        # write it to the device
$ ./lbgpsdo.py preset save shack --description "10 MHz + 25 MHz, 16 mA"
```

`preset save` stores the current device configuration in
`~/.config/lbgpsdo/presets/NAME.json` (or `$XDG_CONFIG_HOME`, or the directory
in `$LBGPSDO_PRESETS`). A file there may also contain only target frequencies,
for example `{"f1": 10000000, "f2": 27000000, "description": "..."}`. User
presets override built-in presets of the same name. `preset apply` takes the
same input and output options as `analyze`.

Not every pair of frequencies can be produced at the same time, because both
outputs share the oscillator and the N1_HS divider. 10 MHz together with
28.8 MHz, for example, has no exact solution.

#### Identify channels

The `identify` command let the channels LED blink. The channel must be enabled.

```
$ ./lbgpsdo.py identify --out1
```

Resume to normal operation by using the `--off` parameter.

```
$ ./lbgpsdo.py identify --off
```

With `--seconds` the LED blinks for that time and then stops by itself.

```
$ ./lbgpsdo.py identify --out1 --seconds 3
```

#### GPS receiver data (experimental)

The `gps` command listens on the device's interrupt endpoint and decodes the
u-blox UBX messages it carries: position, fix and dilution of precision
(NAV-PVT, NAV-STATUS, NAV-DOP), UTC time and its accuracy (NAV-TIMEUTC),
satellites with signal strength and health (NAV-SAT, or NAV-SVINFO on older
receivers), receiver clock bias and
drift (NAV-CLOCK), the receiver version (MON-VER) and the antenna status with
noise and jamming indicators (MON-HW). With `--json` the result
includes a `summary` with satellites tracked and used per constellation and
the mean signal level of the used ones. A satellite counts as tracked when the
receiver hears it; the list also holds some it only searches for, with a C/N0
of 0. By default it only listens and sends
nothing to the device.

```
$ ./lbgpsdo.py gps --duration 5
$ ./lbgpsdo.py gps --follow --json
$ ./lbgpsdo.py gps --poll
```

`--poll` asks the receiver once for its version, antenna status, fix,
satellites and clock accuracy, and changes no setting. Use it when the clock
reports no GPS lock. The output contains your position; `status --receiver`
and `selftest` show the same receiver state without it.

`--survey S` asks the receiver every `--interval` seconds (default 10) for S
seconds and summarises: how often it had a fix and lost it, satellites used
and tracked, signal levels, antenna and jamming status, and its time and
frequency accuracy. It also averages the signal level per sky sector (eight
compass directions and three elevation bands) and points out directions that
are 6 dB or more weaker than the rest, which usually means something blocks
the antenna's view there. `--csv FILE` writes every sample to a file. A survey
is read-only and never records the position; Ctrl-C ends it early with a
summary of the samples so far. Don't let other programs read the clock during
a survey (`sdrbox gpsdo status`, for example): they can take a receiver answer
away, which the sample then marks as "no fix answer" or "no satellite answer".

```
$ ./lbgpsdo.py gps --survey 600 --csv antenna-roof.csv
Surveying G42610 for 600 s, a sample every 10 s (Ctrl-C ends early). Read-only, the position is not recorded.
    0.0 s  3D       9/12 sats  31.1 dB-Hz  tAcc 25 ns  fAcc 0.31 ppb  PLL locked  LOCKED
   10.0 s  3D       9/12 sats  31.4 dB-Hz  tAcc 24 ns  fAcc 0.3 ppb  PLL locked  LOCKED
...
Survey: 61 samples over 600.0 s, receiver answered 61
  fix 100.0 % of the time (3D 100.0 %), lost 0 times; locked 100.0 %, PLL 100.0 %, clock's GPS flag 0.0 %
  satellites used    min / mean / max  7 / 8.8 / 10 (tracked 11 / 12.1 / 13)
  signal, used ones  min / mean / max  29.8 / 31.2 / 32.9 dB-Hz, best 43 dB-Hz
  time accuracy      min / median / max  19 / 25 / 41 ns
  frequency accuracy min / median / max  0.22 / 0.31 / 0.55 ppb
  antenna            OK 61
  sky, mean C/N0     N 38  NE 36  E 33  SE 34  S 35  SW 31  W 22  NW 30
  by elevation       low 24  middle 33  high 38
  note: The clock's own GPS flag said unlocked all the time while the receiver had a fix (known fault of some clocks, see README).
  note: Signals from W are 6 dB or more below the average: something may block the view there.
```

Run a survey per antenna position to compare them; `--json` gives all samples
and the summary for further processing.

The Mini only streams GPS data after a vendor command sequence, which
`--enable-stream` sends; `--version` requests the receiver version. These
commands were documented by the [lbe-142x](https://github.com/bvernoux/lbe-142x)
project from USB captures of the Mini's vendor tool. `--version` and `--poll`
also work on the dual output GPS Reference Clock (LBE-1418) with firmware
1.17. The stream is untested there and needs `--force`. A u-blox 7 does not
know NAV-SAT, which is one of the streamed messages.

#### Which firmware passes receiver data on

The receiver's answers travel in the clock's status reports, after the loss
count and the status bits. The receiver commands (`--receiver`, `gps --poll`,
`gps --version`, `gps --survey`, `selftest` and the window's receiver panel)
were tested on an LBE-1418 with firmware 1.17 and a u-blox 7, whose status
reports have 64 bytes. With firmware 1.05 the LBE-1418 sends status reports
of 2 bytes, which leave no room for receiver data. What 1.05 does with a
receiver query is unknown, so lbgpsdo never sends one there: it reads one
status report first and asks the receiver only if the report is longer than
2 bytes. On a clock with short reports, `gps --poll`, `--version`,
`--enable-stream` and `--survey` stop with an error; `status`, `monitor` and
`doctor --receiver`, `selftest` and the window say the receiver cannot be
asked, and judge the lock by the PLL and the clock's own GPS flag. Other
firmware versions and the Mini have not been checked; the same rule applies
to them.

#### SAT unlocked although the receiver has a fix

An older LBE-1418 with a u-blox 7 receiver reports `SAT unlocked` since its
owner updated it with the vendor's Firmware Doctor (USB `bcdDevice` 0x0117).
Its receiver has a 3D fix with 7 to 10 satellites, and the 10 MHz output is
still steered by GPS:

* Compared with an oscilloscope's timebase, the output read 115 Hz high with a
  fix, 99.9 Hz after a receiver cold start without antenna, and 115 Hz again
  with a fix. The 1.6 ppm step matches the crystal drift the receiver reports.
* An Airspy R2 running from the output measured 0.000 ± 0.002 ppm against a
  DAB+ transmitter.

On such a clock, use `status --receiver --check`, `monitor --receiver` and
`doctor --receiver`: they show the clock's flag and the receiver's fix side by
side and judge the lock by the PLL and the fix. Plain `status --check` returns
3 there, even when the output is good. `selftest` flags the case as a warning.
On the clock described here, `status --receiver --check` returns 0, and a two
minute `gps --survey` showed a 3D fix in every sample with 8 to 10 satellites
used, while the clock's flag said unlocked in every sample.

After the cold start, the PLL stayed unlocked for almost 20 minutes although the
fix had come back. Unplugging the clock and plugging it in again, with the antenna
connected, locked it within 12 seconds. A 13 second gap while swapping antennas
did not unlock it.

#### Factory setting with a 6.1 GHz oscillator

Leo Bodnar's own divider setting for 10 MHz runs the internal oscillator at
6.1 GHz: 97600 Hz × 10 × 6250, divided by 5 × 122. The manual of the PLL chip
specifies 4.85 to 5.67 GHz. The same dividers were
[reported by the owner of a Mini](https://github.com/hamarituc/lbgpsdo/issues/3),
and the [lbe-142x](https://github.com/bvernoux/lbe-142x) project found their
97600 Hz reference after a firmware flash. So flashing a clock can bring the
setting back, whatever was configured before.

Up to 0.4.9 the tools reported this setting as an error and refused to restore
a backup of it. They now accept exactly this oscillator frequency:
`detail` explains it under *Notes*, and `backup`, `restore` and the desktop
app treat it like any valid setting. Every other frequency outside 4.85 to
5.67 GHz is still an error. `compute` never chooses an oscillator outside that
range. As with any setting, the PLL lock tells whether the clock runs on it.

#### Analyzing configurations

Even without a GPSDO device connected you can prepare a configuration by means
of the `analyze` command. The command computes the frequency plan based on the
specified parameters. You don't have to start with a whole parameter set.
Values which cannot be computed will be left undefined.

```
$ ./lbgpsdo.py analyze --fin 5000000 --n3 5 --n2-hs 11 --n2-ls 450
Output settings
---------------
Output 1:
Output 2:
Phase:
Drive level:       8 mA

PLL settings
------------
N3     =       5  Input divider factor
N2_HS  =      11  Feedback divider factor
N2_LS  =     450
N1_HS  =     ---  Output common divider factor
NC1_LS =     ---  Output 1 divider factor
NC2_LS =     ---  Output 2 divider factor
SKEW   =      +0  Clock skew
BWSEL  =      15  Loop bandwidth code

Frequency plan
--------------
fin    =                         5000000 Hz     GPS reference frequency
f3     =    1000000/   1 Hz =    1000000 Hz     Phase detector frequency
fosc   = 4950000000/   1 Hz = 4950000000 Hz     Oscillator frequency
fout1  =                --- =           ---  !! Output 1 frequency
fout2  =                --- =           ---  !! Output 2 frequency
phase  =                --- =           ---     Phase offset output 1 --> 2
       =                --- =           ---     Phase angle w.r.t output 2
pres   =                --- =           ---     Phase offset resolution
       =                --- =           ---

Errors
------
n1_hs:  Output common divider N1_HS undefined.
nc1_ls: Output 1 divider NC1_LS undefined.
nc2_ls: Output 2 divider NC2_LS undefined.
fout1:  Output 1 frequency undefined.
fout2:  Output 2 frequency undefined.
```

You can load a backup file with the `--input-file` parameter to initialize the
parameters before changes are applied. Although the command is designed to work
without a device, you can load the configuration directly from a device using
the `--input-device` parameter.

You can export the computed frequency plan to a file or a device by using the
`--output-file` or `--output-device` parameters. It is only possible to read
an write to the same device.

The `analyze` command is thus a more general version of the `modify`, `backup`
and `restore` commands.

#### Monitoring

The `monitor` command samples all devices periodically and reports changes:
GPS lock or PLL lock lost or regained, the loss counter going up, a changed
output configuration, and a device being unplugged or coming back. It keeps
running when the device disappears and picks it up again when it returns.

```
$ ./lbgpsdo.py monitor --interval 10
2026-12-20T13:00:00Z G42610     device available
2026-12-20T13:00:00Z G42610     SAT locked   PLL locked   loss 1  out1 10000000 Hz  out2 25000000 Hz
2026-12-20T13:00:10Z G42610     GPS lock lost
2026-12-20T13:00:10Z G42610     GPS loss count 1 -> 2
...
```

`--changes-only` prints only the events, `--json` prints one JSON object per
line, and `--count N` stops after N samples with exit code 0 if every device
is locked (3 otherwise). For Prometheus, `--listen 127.0.0.1:9478` serves
`/metrics` over HTTP and `--prometheus-file FILE` writes the same metrics
for the node_exporter textfile collector. The metrics are `lbgpsdo_up`,
`lbgpsdo_info`, `lbgpsdo_sat_locked` (the clock's own GPS flag),
`lbgpsdo_pll_locked`, `lbgpsdo_locked`,
`lbgpsdo_loss_count`, `lbgpsdo_output_enabled`, `lbgpsdo_output_frequency_hz`,
`lbgpsdo_lock_lost_total` and `lbgpsdo_last_sample_timestamp_seconds`, each
labelled with the serial number.

`--receiver` also asks each receiver for its fix on every sample, judges the
lock by the PLL and that fix (see [Showing status](#showing-status)), reports
"receiver fix lost/regained" and antenna changes as events, and adds the
metrics `lbgpsdo_receiver_answered`, `lbgpsdo_receiver_fix`,
`lbgpsdo_receiver_satellites_used`, `lbgpsdo_receiver_satellites_tracked`,
`lbgpsdo_receiver_cno_mean_dbhz`, `lbgpsdo_receiver_antenna_ok`,
`lbgpsdo_receiver_time_accuracy_seconds` and
`lbgpsdo_receiver_frequency_accuracy_ppb`. A receiver query takes up to a few
seconds, so keep `--interval` at 10 seconds or more.

`contrib/lbgpsdo-monitor.service` runs the monitor as a systemd service, with
lock changes in the journal and metrics on `127.0.0.1:9478`.

#### Python API

`lbgpsdo.py` is also an importable module (after `pip install`, or with the
checkout on `PYTHONPATH`). Everything the command line shows is available as
plain data:

```python
import lbgpsdo

# Offline: find settings for 10 MHz and 25 MHz and look at the plan.
g = lbgpsdo.GPSDO()
g.compute(10e6, 25e6)
g.update(out1 = True, out2 = True)
print(g.plan()['freq']['fosc'])

# With a device: status, configuration and plan as a JSON-ready dict.
with lbgpsdo.GPSDODevice.open() as d:
    info = d.info()
    print(info['status']['locked'], info['freq']['fout1']['value'])

    d.compute(10e6, 25e6)
    d.write()
    assert not d.verify()

# Receiver fix without the position, lock judged by PLL and fix, read-only checks.
with lbgpsdo.GPSDODevice.open() as d:
    rec = d.read_receiver()
    print(rec['fix_ok'], rec.get('freq_acc_ppb'))
    print(lbgpsdo.lock_state(d.read_status(), rec)['locked'])
    checks = lbgpsdo.selftest(d)
    result = lbgpsdo.survey(d, 60, interval = 10)
```

Device errors raise `GPSDODeviceError` (`GPSDONotFound` when no device or more
than one matches, `GPSDOTimeout` when no status report arrives), invalid
settings raise `GPSDOConfigurationException`. `UBXParser` decodes UBX byte
streams independently of a device.

#### Miscellaneous

The `pll` command shows a diagram of the PLL together with the constraints of
the intermediate frequencies. It outputs just static text and doesn't access
any device.

```
$ ./lbgpsdo.py pll
  fin          f3   +-------+                                       fout1  
------> ÷ N3 -----> |       |   fosc                 +-> ÷ NC1_LS -------->
                    |  PLL  | --------+--> ÷ N1_HS --|                     
          +-------> |       |         |              +-> ÷ NC2_LS -------->
          |         +-------+         |                             fout2  
          |                           |                                    
          +-- ÷ N2_LS <--- ÷ N2_HS <--+                                    

fin   =                                   10.000 kHz ...  16.000 MHz
f3    = fin / N3                       =  10.000 kHz ...   2.000 MHz
fosc  = fin * (N2_LS * N2_HS) / N3     =   4.850 GHz ...   5.670 GHz
fout1 = fosc / (N1_HS * NC1_LS)        = 450.000 Hz  ... 808.000 MHz
fout2 = fosc / (N1_HS * NC2_LS)        = 450.000 Hz  ... 808.000 MHz
```

### Frequency Limit

The datasheet specifies limits for the intermediate frequencies. However it
was reported, the clock performs well even outside these limits. The parameter
`--ignore-freq-limits` skips the internal checks of these limits whenever a
configuration is written to the device or exported into a file (commands
`modify`, `backup`, `restore`, `analyze`, `compute`, `preset`). The limit violations are still shown
in the diagnostic output. The
[factory setting](#factory-setting-with-a-61-ghz-oscillator) needs no such
parameter.

### Hardware testing status

The tests in `tests/` run without hardware against an emulated device and the
simulated clock of `lbgpsdo_sim.py` (`python -m pytest tests`; the window test
needs a display, use `xvfb-run -a` on a headless Linux). The commands that existed before this fork
(`list`, `status`, `detail`, `modify`, `backup`, `restore`, `identify`,
`analyze`) were developed by the upstream author against real devices; this
fork changes their error handling and adds options. On a real LBE-1418 with a
u-blox 7 (Debian 13, Debian's `python3-hid`), `list`, `status`, `detail`,
`backup`, `doctor`, `monitor`, `gps`, `gps --version`, `gps --poll` and
`modify --level` with its read-back check have been run. Not yet tried on hardware:
`restore`, `identify`, frequency changes with `modify`, `compute` and
`preset apply`, which write through the same code path, and
`gps --enable-stream`. New in 0.4.0 and run on that LBE-1418 too: `selftest`,
`status --receiver --check`, `doctor --receiver`, `monitor --receiver`,
`gps --survey` and `lbe142x.py list` with `python3-hid`; the clock's settings
were the same before and after.

Windows 11 (x64), on a real LBE-1418 with firmware 1.05: the 0.4.0 download
runs `list` and `status`, but every command that reads the clock's settings
fails, and `doctor` reports missing permissions although there are none. Both
are fixed in 0.4.1. With the fix, `detail`, `backup`,
`monitor` and `doctor` have been run there from source, through a read-only
stand-in for hidapi that makes the same Windows calls. Writing to a clock from
Windows has not been tried.

Firmware 1.05 of the LBE-1418 sends status reports of 2 bytes, without room
for receiver data, where 1.17 has 64. Since 0.4.1 lbgpsdo sends no receiver
query to such a clock (see
[Which firmware passes receiver data on](#which-firmware-passes-receiver-data-on)).
The simulated clock checks that no query is sent. A Windows 11 operator
also [confirmed the read-only behaviour on firmware 1.05](https://github.com/fantuz/lbgpsdo/issues/10).

Desktop app: built and smoke tested by CI on Windows, macOS and Linux (x64 and
Arm64) against the simulated clock. It uses the code paths of `status`,
`gps --poll`, `backup`, `restore` and `modify` listed above. Read-only
desktop checks on Windows 11 used a real LBE-1418 with firmware 1.05 and
the 0.4.1 download. Desktop writes still need hardware verification.
Changes to a clock without a usable serial and the 6.1 GHz factory setting
(new in 0.4.10) have been checked on the simulated clock only.

`lbe142x.py`: the LBE-1421 commands come from the upstream author, who used
them on a real LBE-1421. Since 0.4.0 it also works with Debian's
`python3-hid`, through the same adapter as `lbgpsdo.py`. The LBE-1420 and LBE-1423 support, the read-back
check and `monitor` follow the lbe-142x project's protocol notes and are
untested on hardware with this tool.

Acknowledgements
----------------

Thanks to the Leo Bodnar technical support for providing details information.

The automatic divider search and the GPS stream support were inspired by
[lbe-142x](https://github.com/bvernoux/lbe-142x) by Benjamin Vernoux (MIT
licence), which documents the LBE-Mini protocol. The Python code here is a new
implementation.

See

 * <https://github.com/simontheu/lb-gps-linux>
 * <https://github.com/simontheu/lbe-1420>
 * <https://github.com/bvernoux/lbe-142x>

for further configuration utilities.
