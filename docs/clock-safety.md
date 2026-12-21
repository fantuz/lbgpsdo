# Clock identity and read-back checks

`lbgpsdo`, `lbe142x` and the desktop app check the selected device before
each command that changes a setting, blinks an LED or enables a receiver
stream. The USB path, product ID and serial must still match the current
device list. The open HID handle must also report the same serial.
A missing, all-zero or duplicated serial blocks changes, even when
selecting a USB path. Use `list`, `status` and `detail` to investigate.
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

## Replacement clocks

Keep a fresh backup of the destination. Check the serial on the intended
clock and compare both USB models. For an intentional migration, the
`restore` command requires `--allow-different-clock` together with
`--serial TARGET`. The backup must identify the same USB model. Review
the plan with `--pretend` first. Legacy configurations without device
metadata and portable frequency presets remain usable.

## Test coverage

The automated tests simulate a classic Windows settings read with a zero
report ID, an LBE-142x numbered report with ID `0x4B`, command failures,
device changes during a batch and a clock change during desktop review.
The separate `lbe142x` CLI refuses device access when `LBGPSDO_SIMULATE`
is set. The automated LBE-142x tests use an in-memory USB fixture.
A simulator cannot validate USB driver behaviour, physical signal level
or recovery of a real clock. See [desktop testing](https://github.com/fantuz/lbgpsdo/issues/10)
and [Windows hardware testing](https://github.com/fantuz/lbgpsdo/issues/17)
for outstanding physical checks.
