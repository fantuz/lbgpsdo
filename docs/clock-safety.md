# Clock identity and read-back checks

`lbgpsdo`, `lbe142x` and the desktop app check the selected device before
each command that changes a setting, blinks an LED or enables a receiver
stream. The USB path, product ID and serial must still match the current
device list. The open HID handle must also report the same serial.
A duplicated serial blocks changes, even when selecting a USB path.
Use `list`, `status` and `detail` to investigate.
Do not unplug a clock that supplies a running station.

Backups and saved device presets also require a verified identity.
Changing clocks during a save or restore dialog cancels that operation.
An offline plan exported from a device backup keeps its model and
serial, even if the output frequencies change.

If a transfer fails, the command may have reached the clock. A sequence
can be partly applied. The tools stop without replaying the command.
Read the settings again and check the outputs before deciding how to
recover. `--no-verify` only skips the final read-back. It cannot override
the identity check. USB identity helps prevent wrong selection. Verifying a clock's
authenticity and output accuracy requires independent checks.

## Clocks without a usable serial

A missing or all-zero serial identifies no clock. An LBE-1418 on firmware
1.17 can report `0000000000` after a restart. Changes to such a clock are
possible under a stricter rule, checked again before every command:

- It is the only connected clock of its model.
- It is still at the USB path where it was opened. Unplugging it ends the
  open connection, so a clock plugged in later is never reached by accident.
- It still reports no usable serial. A clock whose serial returns has to be
  selected again.

The command line needs `--only-clock` for this. In the desktop app you select
the clock by hand, and the review dialog says that the clock has no serial.
With a second clock of the same model connected, changes stay blocked.
`--only-clock` never relaxes the checks of a clock that has a serial.

This rule cannot tell one clock from another that was swapped in before you
opened it. Look at the clock you are about to change. A backup of a clock
without a usable serial names only the model, so it can also be restored
after the serial has returned. `lbe142x` has no such rule: it always needs a
usable serial for changes.

## Replacement clocks

Keep a fresh backup of the destination. Check the serial on the intended
clock and compare both USB models. For an intentional migration, the
`restore` command requires `--allow-different-clock` together with
`--serial TARGET`, or with `--only-clock` if the target reports no usable
serial. The backup must identify the same USB model. Review
the plan with `--pretend` first. Legacy configurations without device
metadata and portable frequency presets remain usable.

## Test coverage

The automated tests simulate a classic Windows settings read with a zero
report ID, an LBE-142x numbered report with ID `0x4B`, command failures,
device changes during a batch and a clock change during desktop review.
On simulated Linux and Windows report layouts, the desktop changes
output 2 and restores its automatic backup. A second test moves between
the desktop and CLI to check drive, output enables, a saved preset,
preview and exact restoration of the original settings. Tests for concurrent
edits change the simulated drive during backup and check that the app sends
zero commands for the pending frequency edit or restore.
A simulated clock with the serial `0000000000` checks that changes need
`--only-clock` or a selection by hand, and stop when a second clock of the
model appears, the path changes or the serial returns.
The separate `lbe142x` CLI refuses device access when `LBGPSDO_SIMULATE`
is set. The automated LBE-142x tests use an in-memory USB fixture.
A simulator cannot validate USB driver behaviour, physical signal level
or recovery of a real clock. See [desktop testing](https://github.com/fantuz/lbgpsdo/issues/10)
and [Windows hardware testing](https://github.com/fantuz/lbgpsdo/issues/17)
for outstanding physical checks.

## Field test record

Use one record per combination of operating system, clock and build.
Use **pass**, **fail**, **inconclusive** or **not run** for each item.
Keep a separate record for simulations. Record the UTC time, OS and
architecture, build version or commit, USB product ID, firmware and HID
backend. Keep serial numbers, raw USB data and backups private.

- [ ] **Classic USB access** — The regular user can see the intended clock with
  `lbgpsdo list`. Check Linux udev permissions, Windows HID access and macOS
  access separately.
- [ ] **Classic status** — `lbgpsdo status -s SERIAL --check` and
  `lbgpsdo detail -s SERIAL --json` agree with independent readings for the
  same clock. Record the GPS flag, PLL and losses separately.
- [ ] **Desktop** — When receiver queries are permitted, observe two status
  refreshes and **Clock → Check the setup**. Check fix and satellite counts
  separately from the GPS flag. No position appears in the window or log.
- [ ] **Older firmware** — With two-byte reports, both receiver controls stay
  disabled for over a minute. The clock flags still refresh.
- [ ] **Local backup** — **File → Back up settings to a file** saves the
  expected model and serial. Close the app, then inspect the plan with
  `lbgpsdo restore --pretend -s SERIAL -i FILE`. Compare identity separately.
  Previewing a plan does not establish target compatibility. Check for
  `meta.restore_warning` before relying on the file for recovery.
- [ ] **Numbered Windows reports** — On each available LBE-1420, 1421 or 1423,
  run `lbe142x list`, then `lbe142x status -s SERIAL --check` and
  `lbe142x detail -s SERIAL --json`. Record report errors and compare supported
  fields with a separate reader.
- [ ] **Baseline after the run** — The original settings and output enables are
  unchanged. Record any change in lock or loss count.

Replace `SERIAL` and `FILE` locally. Use one reader at a time. For passive
checks use `list`, `status` and `detail` without receiver options, or
`lbgpsdo-gui --passive` (version 0.4.8 or later).
Check the passive title before proceeding. The default desktop can
automatically query compatible receivers. If a report appears
shifted, record the driver and error. Do not guess at a new offset.

### Deferred bench checks

Keep physical writes and disconnect tests on hold. Require a separate
decision for each test, an isolated clock, independent measurement,
a known load and an agreed recovery plan. Each item below needs its own
before and after evidence.

- [ ] **USB disconnect on a spare clock** — The window reports disconnection,
  rediscovers the correct clock and discards any pending review.
- [ ] **Desktop drive level** — An automatic backup exists. The drive change
  leaves the divider plan unchanged. Verify both outputs because drive is
  shared.
- [ ] **Desktop output 2** — Record enable and frequency checks separately.
  Verify output 1 independently before and after restoring the baseline.
- [ ] **Windows write paths** — Qualify modify, restore, preset and desktop
  changes independently. Each needs verified identity, read-back, measured
  output and exact restoration.

Stop on identity change, incomplete transfer, unexpected output or a
read-back disagreement. Treat the clock state as unknown until verified.
