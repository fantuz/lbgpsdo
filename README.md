Leo Bodnar GPSDO Configuration Utility
======================================

This project provides a set of command line utilities and a Python API to
calculate, analyze, retrieve and update the configuration of Leo Bodnar GPSDO
devices. The provided tools support the following devices:

| Tool         | USB ID      | Device                                                          |
|--------------|-------------|-----------------------------------------------------------------|
| `lbgpsdo.py` | `1dd2:2210` | Classic dual output "GPS Reference Clock" (part LBE-1418), Si5328 PLL, 450 Hz to 800 MHz |
| `lbgpsdo.py` | `1dd2:2211` | Classic "Mini GPS Reference Clock", single output               |
| `lbe142x.py` | `1dd2:2444` | LBE-1421 GPSDO Locked Clock Source                              |

Leo Bodnar sold the classic dual output unit as "Precision GPS Reference
Clock", part number LBE-1418; it has been replaced by the LBE-1421. Run
`lsusb | grep 1dd2` to see which USB ID your unit has.

The vendor firmware is closed source. Firmware updates need the vendor's
Windows tool Firmware Doctor; this project only configures the device.

Installation
------------

You need the python `hid` package, which wraps the hidapi C library
(`apt install libhidapi-hidraw0` on Debian and Ubuntu). See
<https://github.com/apmorton/pyhidapi> for more information. The offline
commands (`analyze`, `compute`, `pll`) and the Python API for frequency
planning work without it.

You can run the scripts straight from a checkout, or install the package
with pip, which also puts an `lbgpsdo` command on your `PATH`:

```
$ pip install git+https://github.com/fantuz/lbgpsdo
```

If the package is not provided by your linux distribution you can create an
virtual python environment.

```
$ virtualenv DIRECTORY
$ source DIRECTORY/bin/activate
$ pip install -r requirements.txt
```

Setup
-----

To access the device you need access permission to the device file. Placing
the file `99-lbgpsdo.rules` under `/etc/udev/rules.d` will ensure that your
systems `usb` group has access to the device. The rule also tags the device
with `uaccess`, so the user logged in at the local console gets access
without any group membership. Reload the rules with
`udevadm control --reload-rules && udevadm trigger`, or replug the device.

If you do not already have a `usb` system group, you must create one and add
your username to the group

```
# groupadd -r -U ${USERNAME} usb
```

where `${USERNAME}` is your local username. Then you will need to re-login for
the changes to be applied.

Usage
-----

The tools provide a set of subcommands for different tasks. Call them
without specifying a subcommand to get a list of the available commands.

```
$ ./lbgpsdo.py 
usage: lbgpsdo.py [-h]
                  {list,l,status,s,detail,d,modify,m,backup,b,restore,r,identify,i,analyze,a,pll,p}
                  ...

positional arguments:
  {list,l,status,s,detail,d,modify,m,backup,b,restore,r,identify,i,analyze,a,pll,p}
    list (l)            List devices
    status (s)          Show lock status of a device
    detail (d)          Show details of a device
    modify (m)          Change configuration of a single device
    backup (b)          Save configuration of a device
    restore (r)         Restore configuration of a device
    identify (i)        Identify output channel of a device
    analyze (a)         Analyze a configuration
    compute (c)         Compute PLL settings for output frequencies
    gps (g)             Show GPS receiver data streamed by the device (experimental)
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
Manufacturer: Leo Bodnar Electronics
S/N:          0C7BB80E7123
Firmware:     1.9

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

#### Modify configuration

You can alter the configuration of a device by means of the `modify` command.
Specify the parameters to alter on the command line.

This command will set the Output channel to a frequency of 10MHz and channel 2
to 25MHz.

```
$ ./lbe142x.py modify --f1 10000000 --f2 25000000
```

To see the available parameters use the help feature of the command.

```
Configuration:
  --f1 HZ            Output 1 frequency
  --f2 HZ            Output 2 frequency
  --save             Save frequency to flash memory
  --pll              Set PLL mode
  --fll              Set FLL mode
  --enable1          Enable output 1
  --disable1         Disable output 1
  --pps-enable       Enable PPS signal on output 1
  --pps-disable      Enable PPS signal on output 1
  --level1-low       Output 1 drive low level
  --level1-normal    Output 1 drive normal level
  --enable2          Enable output 2
  --disable2         Disable output 2
  --level2-low       Output 2 drive low level
  --level2-normal    Output 2 drive normal level
```

#### Identify device

The `identify` command let the channels LEDs blink to identify the device.

```
$ ./lbe142x.py identify
```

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
the number of instants where the satellite connection was lost.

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

If the device sends no status report within two seconds, the command fails
with a timeout error instead of waiting forever.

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
Firmware:     1.18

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
BWSEL  =      15  Loop bandwith code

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

Add `--verify` to read the configuration back after writing it; the command
fails if the device reports different values. `--verify` is also accepted by
`restore`, `analyze` and `compute`.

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
  --bw MODE             Bandwith mode
  --enable-out1         Enable output 1
  --disable-out1        Disable output 1
  --enable-out2         Enable output 2
  --disable-out2        Disable output 2
  --level CURRENT       Output drive level in mA
```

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
    "firmware": "1.18",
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
`{"value": float, "exact": "numerator/denominator"}`), `errors` and `valid`.

#### Backup and restore configuration

You can save the configuration of a device by means of the `backup` command.

```
$ ./lbgpsdo.py backup --output save.json
```

It will produce a JSON file containing the configuration.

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

You can even modifiy the file yourself with a text editor.

To restore the configuration use the `restore` command.

```
$ ./lbgpsdo.py restore --input save.json
```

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
u-blox UBX messages it carries: position and fix (NAV-PVT), satellites with
signal strength (NAV-SAT), receiver clock bias and drift (NAV-CLOCK) and the
receiver version (MON-VER). By default it only listens and sends nothing to
the device.

```
$ ./lbgpsdo.py gps --duration 5
$ ./lbgpsdo.py gps --follow --json
```

The Mini only streams GPS data after a vendor command sequence, which
`--enable-stream` sends; `--version` requests the receiver version. These
commands were documented by the [lbe-142x](https://github.com/bvernoux/lbe-142x)
project from USB captures of the Mini's vendor tool. They are untested on the
dual output GPS Reference Clock (LBE-1418), so there you need `--force` to
send them. If you try it, please report whether it works.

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
BWSEL  =      15  Loop bandwith code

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
```

Device errors raise `GPSDODeviceError` (`GPSDONotFound` when no device or more
than one matches, `GPSDOTimeout` when no status report arrives), invalid
settings raise `GPSDOConfigurationException`. `UBXParser` decodes UBX byte
streams independently of a device.

#### Miscellaneous

The `pll` command shows a diagram of the PLL together with the constraints of
the intermediate frequencies. It outputs just static text an doesn't acces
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

The datasheet specifies limits for the intermediate frequenciens. However it
was reported, the clock performs well even outside this limits. The parameter
`--ignore-freq-limits` skips the internal checks of these limits whenever a
configuration is written to the device or exported into a file (commands
`modify`, `backup`, `restore`, `analyze`). The limit violations are still shown
in the diagnostic output.

### Hardware testing status

The tests in `tests/` run without hardware against an emulated device
(`python -m pytest tests`). The commands that existed before this fork
(`list`, `status`, `detail`, `modify`, `backup`, `restore`, `identify`,
`analyze`) were developed by the upstream author against real devices; this
fork changes their error handling and adds options, which still need a check
on hardware. `compute` writes through the same code
path as `modify`. The `gps` command, `--enable-stream` and `--version` have
not been tried on real hardware with this tool yet.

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
