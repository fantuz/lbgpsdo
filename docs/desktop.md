Desktop app
===========

`lbgpsdo-gui` is a small window for the dual output GPS Reference Clock
(LBE-1418 family, USB `1dd2:2210`) and the Mini GPS Reference Clock
(`1dd2:2211`). It uses the same code as the `lbgpsdo` command line tool.
The LBE-1420, LBE-1421 and LBE-1423 are not supported by the window; the
command line tool `lbe142x` in the same download handles them.

![The window with a simulated clock: PLL locked, the receiver has a fix, the clock's own GPS flag says unlocked](../assets/screenshot.png)

Download
--------

Each [release](https://github.com/fantuz/lbgpsdo/releases/latest) has one
archive per system. It holds the window (`lbgpsdo-gui`, on macOS
`lbgpsdo.app`) and the command line tools `lbgpsdo` and `lbe142x` (for the
LBE-1420, LBE-1421 and LBE-1423), and needs no Python installation.

| System | Archive |
|--------|---------|
| Windows x64 | [lbgpsdo-windows-x86_64.zip](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-windows-x86_64.zip) |
| Windows Arm64 | [lbgpsdo-windows-arm64.zip](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-windows-arm64.zip) |
| macOS Apple silicon | [lbgpsdo-macos-arm64.zip](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-macos-arm64.zip) |
| macOS Intel | [lbgpsdo-macos-x86_64.zip](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-macos-x86_64.zip) |
| Linux x64 | [lbgpsdo-linux-x86_64.tar.gz](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-linux-x86_64.tar.gz) |
| Linux Arm64 | [lbgpsdo-linux-arm64.tar.gz](https://github.com/fantuz/lbgpsdo/releases/latest/download/lbgpsdo-linux-arm64.tar.gz) |

The links always point to the newest release. Each release also lists the
archives with the version in their name, and `SHA256SUMS` to check a download
(`shasum -a 256 FILE` on macOS and Linux, `Get-FileHash FILE -Algorithm SHA256`
in PowerShell).

The builds are not signed:

* **Windows**: unpack the zip and start `lbgpsdo-gui.exe`. If SmartScreen says
  the program is unknown, choose *More info*, then *Run anyway*. The clock is a
  standard USB HID device, no driver is needed. The window of version 0.4.0
  cannot read the settings of a real clock on Windows; use 0.4.1 or newer.
* **macOS**: unpack the zip and move `lbgpsdo.app` to Applications. The app is
  not notarized: the first time, Control-click it, choose *Open* and confirm.
* **Linux**: unpack the archive and run `./lbgpsdo-gui`. On an SDR box use
  the existing `plugdev` policy. For a standalone host with a configured
  `usb` group, install the udev rule once during maintenance.

  ```
  sudo cp 99-lbgpsdo.rules /etc/udev/rules.d/
  sudo udevadm control --reload-rules
  ```

  Reloading applies to future device events. Leave live references connected.
  See [Linux permissions](../README.md#setup) for details.
  The Linux builds are made on Ubuntu 22.04 and need glibc 2.35 or newer
  (Ubuntu 22.04, Debian 12 and later).

From source, the window needs Python 3.10 or newer with tkinter (Debian and
Ubuntu: `sudo apt install python3-tk`) and a hidapi package as described in
the README: `python3 lbgpsdo_gui.py`, or `lbgpsdo-gui` after
`pip install`.

Monitoring a live reference
---------------------------

Run `lbgpsdo-gui --passive` for a classic or Mini clock. This reads status
and settings and permits a local backup. Receiver polling, Identify,
Doctor, self-test, edits and restores are disabled. The title shows
passive mode. Close the window before opening another reader.

At startup the app can open a single clock with a unique, usable serial.
With several clocks, select one. Reconnection follows the selected model
and serial even if the USB path changes. If the identity disappears or
becomes ambiguous, monitoring waits. Switching clocks requires a new
selection and review.

A clock with a missing or all-zero serial has to be selected by hand. An
LBE-1418 on firmware 1.17 can report the serial `0000000000` after a restart.
If it is the only connected clock of its model, everything works as with
other clocks, and the review dialog says that the clock has no serial. The
window keeps it open after *Rescan* and *Doctor*. After unplugging it, select
it again. With several clocks of that model, or with duplicate serials, only
status and settings are read, and edits, restore, Identify, Doctor and the
self-test stay disabled. See
[clocks without a usable serial](clock-safety.md#clocks-without-a-usable-serial)
for the checks behind this. Versions up to 0.4.9 never change such a clock.

What the window shows
---------------------

The **banner** sums up the state:

| Banner | Meaning |
|--------|---------|
| Locked: PLL locked and the GPS receiver has a fix | The outputs are locked to a GPS steered reference |
| PLL locked, but the GPS receiver has no fix | The outputs are stable but not steered by GPS (holdover) |
| PLL unlocked | The outputs are not locked |
| PLL locked, the clock reports no GPS lock | The receiver was not read yet, does not answer, or cannot be asked |

**Clock status** comes from the clock's status report every two seconds: PLL
lock, the clock's own GPS flag, the loss count, the outputs, the drive level
and the device details. The firmware is shown as the vendor numbers it (USB
`bcdDevice` 0x0117 is firmware 1.17), together with the raw value.

**GPS receiver** comes from the u-blox receiver itself: the window asks it
for its version, antenna status, fix, satellites and clock accuracy when a
clock is opened, when you press *Read receiver now*, and once a minute while
*every minute* is ticked. This is what `lbgpsdo gps --poll` does; it changes
no setting. *Accuracy* is the receiver's own estimate of its time and
frequency error (UBX NAV-CLOCK), shown while it has a fix. The window never
shows or logs the position.

Only a successful answer updates the receiver age. A failed refresh,
a change of session or 66 seconds without a new answer removes the old
fix from the verdict, including when automatic polling is off. The
clock's own GPS flag and PLL state remain visible. A receiver fix cannot
override an unlocked PLL. Verify output accuracy independently.

A clock whose status reports have no room for receiver data (the LBE-1418
with firmware 1.05) is never asked: the panel says the receiver cannot be
asked, *Read receiver now* and *every minute* are greyed out, and the banner
goes by the PLL and the clock's own GPS flag. See "Which firmware passes
receiver data on" in the README.

On some clocks the clock's own GPS flag says "unlocked" although the
receiver has a fix and the output is steered by GPS (see "SAT unlocked
although the receiver has a fix" in the README). The window then says so
under the banner and in the row *Clock's GPS flag*, and goes by the receiver
and the PLL.

*Satellites* counts the satellites the receiver hears. Satellites it only
searches for have no signal and are left out.

Changing settings
-----------------

*Change settings* holds what the clock has now. Edit the frequencies
(`10 MHz`, `28.8 MHz`, `25000000` or `1000000/3` all work), switch outputs on
or off, choose the drive level, or pick a preset, then press *Review and
write…*:

1. The window works out the PLL settings with the same solver as
   `lbgpsdo compute`. It only does so when a frequency changed: switching an
   output or changing the drive level never reprograms the PLL.
2. A dialog lists every change. When the PLL changes it warns that the
   outputs drop out until the PLL locks again, and radios clocked from it lose
   lock for that time. *Cancel* is the default button.
3. The current settings are saved to the backups folder, in the format of
   `lbgpsdo backup`.
4. The app checks the reviewed settings again after the backup, including
   for frequency changes and restores. If it detects a change, it stops
   before sending any settings. Refresh and review the change again.
   Use only one writer at a time. USB reads and writes are separate operations.
5. The new settings are written and read back. A difference is reported
   together with the backup file.

### When the existing oscillator setting is outside the checked range

The internal oscillator frequency is calculated from the clock's divider
settings. The app checks it against 4.85–5.67 GHz. The GPS fix and PLL lock
indicators are separate checks.

A clock with 10 MHz outputs can run its oscillator at 6.1 GHz. This is Leo
Bodnar's factory setting, which can come back with a firmware flash. The app
accepts it, and also saves and restores it. Versions up to 0.4.9 log it as
"fosc: Oscillator frequency is 6.100 GHz". That line is a false alarm. The
[README](../README.md#factory-setting-with-a-61-ghz-oscillator) has the
details. The rest of this section is about any other frequency outside the
range.

If this is the only warning, you can review a change to the output switches
or drive level while leaving both frequencies alone. The dialog shows the
warning and the app sends only the requested control reports. It checks the
clock again after saving the backup and stops if the settings have changed.
The oscillator warning remains until the reported settings change.

Frequency edits, presets and file restores still require a valid plan.
The review dialog warns when standard restore would reject the automatic
backup. This can happen even if the new frequency plan is valid. A manual
save shows the warning after the file is written. Both files include the
reason in `meta.restore_warning`. Keep them for reference. To undo a switch
or drive change with the same dividers, review the previous control settings
in the editor. A restore always validates the settings again.

The drive level applies to both outputs. The window shows the peak to peak
voltage measured into 50 Ω on one LBE-1418 at 10 MHz. Terminate cables with
50 Ω: an open cable swings much higher.

Not every pair of frequencies is possible, because both outputs share the
oscillator: 10 MHz together with 28.8 MHz, for example, has no exact
solution, and the window says so.

Backups and files
-----------------

Automatic backups go to `~/.config/lbgpsdo/backups` (on Windows
`C:\Users\NAME\.config\lbgpsdo\backups`), or `$XDG_CONFIG_HOME/lbgpsdo/backups`,
or the folder in `LBGPSDO_BACKUPS`. Each file is named after the clock's
serial number and the time. *File > Open the backups folder* opens it.

*File > Back up settings to a file…* saves the current settings anywhere.
*File > Restore settings from a file…* loads a backup (from the window or from
`lbgpsdo backup`) or a frequency preset, and writes it through the same review,
backup and read-back steps. A backup for another clock is refused.
See [clock identity and replacement clocks](clock-safety.md) for the
migration option in the CLI. If a clock changes while the confirmation
dialog is open, review the change again on the intended clock.

Presets are the ones of `lbgpsdo preset list`, including your own in
`~/.config/lbgpsdo/presets`. A frequency preset fills in *Change settings*; a
saved configuration goes straight to the review.

Other commands
--------------

* *Clock > Blink the LED of output 1/2* lets the LED of an output that is on
  blink for five seconds.
* *Clock > Check the setup (doctor)* runs `lbgpsdo doctor` and shows the
  result in the log: hidapi, udev rule, permissions and each clock.
* *Clock > Run the self-test (read-only)* runs `lbgpsdo selftest` on the open
  clock: status reports, settings read twice, frequency plan, a backup round
  trip in a temporary file, PLL lock, receiver, antenna, fix, satellites and
  the receiver's accuracy. Every check goes to the log, and a dialog sums up
  failures and warnings. It writes nothing to the clock.
* If a uniquely identified clock disappears, the window waits for it
  to return. If the clock is still there but cannot be read, the
  banner says *Cannot read the clock*, and the window waits longer before each
  new try (3, 6, 12 seconds and so on, up to a minute) instead of reopening it
  every few seconds.

Trying it without hardware
--------------------------

*Clock > Simulated clock* switches to a simulated clock that answers like a
real one, with in-memory settings. From the command line:

```
lbgpsdo-gui --simulate            # a normal clock
lbgpsdo-gui --simulate ublox7     # its GPS flag says unlocked, the receiver has a fix
lbgpsdo-gui --simulate nofix      # receiver without fix
lbgpsdo-gui --simulate fw105      # firmware 1.05: the receiver cannot be asked
lbgpsdo-gui --simulate factory    # factory setting (6.1 GHz), serial 0000000000
lbgpsdo-gui --simulate mini       # Mini, single output
```

An explicit `--simulate` takes precedence over `LBGPSDO_SIMULATE`.
With no argument it selects `normal`. The GUI rejects an empty or invalid
scenario before discovery. If setup fails, scanning stops. While the
environment variable is set, switching to physical USB requires restarting
without that variable.

The command line tool uses the simulation when the environment variable
`LBGPSDO_SIMULATE` is set to one of these names (or a comma separated list of
them, for several clocks):

```
LBGPSDO_SIMULATE=ublox7 lbgpsdo status
LBGPSDO_SIMULATE=1 lbgpsdo compute -I -O --f1 10e6 --f2 27e6
```

Building the downloads
----------------------

The archives are built by the `build` jobs of `.github/workflows/ci.yml` on
GitHub's runners for Windows, macOS and Linux, each on x64 and Arm64, with
PyInstaller and the PyPI `hidapi` package. To build for your own computer:

```
python -m pip install -r packaging/requirements-build.txt
python packaging/build.py --smoke-test
```

`--smoke-test` runs the packaged programs before archiving: the command line
tool checks that hidapi loads, writes to and reads back from a simulated
clock, and runs `status --receiver --check`, `selftest` and `gps --survey`
there; `lbe142x` starts and lists devices with the real hidapi library; the
window goes through status, receiver, the self-test, a frequency and level
change, an output switch (which must not send a PLL command), a restore, a
USB unplug and a change to a clock without a usable serial, all on simulated
clocks. On Linux run it under `xvfb-run -a` when
there is no display.

CI can verify a tagged build again when only the publishing scripts, their
tests, workflows or this guide change. It compares the native job definition
and all package inputs to the tag, then checks the six archives from that
tag's successful master run. The three Python test jobs still run. Changes
to the application, dependencies, native build steps or release notes need
a fresh build. Missing or expired artifacts also trigger the full matrix.
A run that reused archives cannot itself supply packages for a release.

Publishing a release
--------------------

Use **Publish verified packages** to release the native archives that already
passed CI. This workflow runs on one Linux runner and needs no new builds.

1. Set `__version__` in both `lbgpsdo.py` and `lbe142x.py`. Add
   `docs/releases/vX.Y.Z.md` and merge to `master` after CI passes.
2. In **Actions → CI**, open the successful **push** run for that commit on
   `master`. Copy the number after `/actions/runs/` in the URL. Use the run
   ID even if some jobs passed on a later attempt.
3. In **Actions → Publish verified packages → Run workflow**, select
   `master`, enter the run ID and leave **Publish** unchecked for a read-only
   preview. Repeat with **Publish** checked to publish. The CLI equivalents
   for the v0.4.4 run are shown below.

```sh
gh workflow run publish.yml --ref master -f run_id=51255962763
gh workflow run publish.yml --ref master -f run_id=51255962763 -f publish=true
```

The workflow requires a successful test matrix, six native builds and the
CI gate from this repository. For an older commit, its version tag must
already resolve to the tested commit on the history of `master`, and both
CLI versions and the curated notes must still match. A new untagged version
must come from the current tip of `master`.

The publisher checks each Actions artifact's digest and archive name, then
creates stable download aliases and `SHA256SUMS`. It can resume a matching
private draft. It only uploads missing files and compares all uploaded names,
sizes and SHA-256 digests before making the release public. A conflicting draft,
expired package or unexpected file stops publication. A completed public
release cannot be replaced by this workflow.

To build everything again for the current version, the original **CI**
workflow still accepts `gh workflow run ci.yml --ref master -f publish=true`.
