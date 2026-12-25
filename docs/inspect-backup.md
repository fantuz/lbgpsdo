# Inspect a clock backup offline

Use `lbgpsdo inspect-backup` to check a classic or Mini clock settings file
before planning a restore. The command reads one UTF-8 JSON object. It does
not load HID, contact a clock, change the file or write any settings.

```sh
lbgpsdo inspect-backup save.json
lbgpsdo inspect-backup save.json --json
lbgpsdo inspect-backup - --json < save.json
```

Use `-` to read standard input. From a source checkout, the following example
checks a complete legacy file.

```sh
python lbgpsdo.py inspect-backup examples/25_10.json
```

```text
Settings complete | Binding unbound (legacy file)
fosc 5400000000 Hz
fout1 10000000 Hz
fout2 25000000 Hz
Offline check only. Target clock compatibility has not been checked.
```

## Reading the result

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `complete` | All twelve settings are present and pass the normal checks. |
| 1 | `unreadable` | The input could not be opened or read. |
| 2 | `partial` | Some settings are missing. Every check possible with the supplied fields passed. |
| 2 | `invalid` | The input, identity fields or settings failed validation. |

`--json` returns one object. Only `complete` has `ok` set to true.
`missing` lists absent settings and `errors` describes failed checks.
An incomplete file still gets `invalid` if the available fields show a
problem. For example, a missing drive level leaves the oscillator and skew
checks possible. The inspector never fills missing settings with defaults.
Only files with all twelve settings can include `frequencies_hz`. It gives the oscillator
and both outputs as numeric values and exact fractions. These are calculated
from the saved settings. An oscillator outside 4.85–5.67 GHz fails the normal
range check even if both outputs calculate to 10 MHz. Keep such a backup for
reference. The one exception is 6.1 GHz, Leo Bodnar's
[factory setting](../README.md#factory-setting-with-a-61-ghz-oscillator),
which passes.

`binding` indicates whether the file specifies a USB model, serial number,
both or neither. The values are `model`, `serial`, `model+serial` and
`unbound`. Invalid constraints give `invalid`. When the file cannot be
interpreted the value is `unknown`. Files without a metadata block have
`legacy` set to true. The command never compares the file with a device,
so `target_checked` is always false. Confirm the intended clock separately.

The output omits file paths, serial numbers, USB identifiers and free text
from the file. Saved warnings and frequency labels are ignored. Duplicate
JSON keys, nonstandard numeric constants and frequency presets are rejected.
Inspect the calculated frequencies before sharing a report.
