# Clock monitor

## From a desktop download

Unpack the archive and open `clock-monitor.html` in a desktop browser.
The single file contains the viewer, styles and demos. You can copy it
to another computer and run it offline. USB access requires a supported
browser and explicit device selection. If your browser restricts WebHID
on local files or your archive only includes the `web` folder, use the
localhost option below.

## From a source checkout or the web folder

From the repository root, start a local server with Python 3.

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory web
```

Open [the viewer](http://127.0.0.1:8000/) and choose a demo. The first
minute of demo history repeats a simulated reading. Switching demos
needs no USB permission. Stop the server with Ctrl+C when finished.
Use the local server for `web/index.html`, which imports separate modules.

## Connect a clock

Use a desktop browser that supports WebHID, such as Chrome or Edge.
Close other clock tools and select **Connect USB**. Pick a classic
LBE-1418 family clock (`1dd2:2210`) or Mini (`1dd2:2211`). On Linux,
check the [USB permissions](../README.md#installation). The browser
must expose an unnumbered input report on a vendor-defined collection.
For the LBE-142x family, use `lbe142x`.

- The viewer listens for status reports. It reads a settings feature
  report on connection and when you select **Read settings**. A missing
  or unrecognized settings report leaves the frequency fields blank.
  Live USB readings omit firmware because WebHID does not supply it.
- The lock history records the last report in each second, leaving gaps
  for missing reports. After four seconds without input, status goes
  stale. Output settings stay at their last read values.
- Frequencies are calculated from the divider settings. A clock may
  report its GPS flag incorrectly. Use the desktop tools for the
  receiver's own fix. A locked PLL can coexist with a range warning.
  An oscillator at 6.1 GHz is Leo Bodnar's
  [factory setting](../README.md#factory-setting-with-a-61-ghz-oscillator)
  and is marked as such.
- **Disconnect** clears the live history and returns to simulation.
  There is no automatic reconnection. No settings writes, receiver
  requests, uploads, analytics or persistent storage are used. Browser
  permissions can be revoked in the site settings.

## Test without a clock

Run `node --test web/clock.test.mjs` with a recent Node.js version.
The Python suite also checks the four demos against the simulator
when Node is present. Real USB operation still needs bench testing.
