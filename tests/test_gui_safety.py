"""Desktop safeguards exercised without a display or a USB device."""

import os
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lbgpsdo  # noqa: E402
import lbgpsdo_gui as gui  # noqa: E402
import lbgpsdo_sim  # noqa: E402


@pytest.fixture
def physical(monkeypatch):
    """Count any attempt to reach a real backend, including from a worker."""
    monkeypatch.delenv("LBGPSDO_SIMULATE", raising=False)
    monkeypatch.setattr(lbgpsdo, "hid", None)
    load = Mock()
    load.return_value.enumerate.return_value = []
    monkeypatch.setattr(lbgpsdo, "load_backend", load)
    yield load
    load.assert_not_called()


@pytest.mark.parametrize("argument", ["", " ", "typo", "mini,,normal", "normal,typo"])
@pytest.mark.parametrize("env", [False, True])
def test_bad_simulation_stops_before_tk(physical, monkeypatch, argument, env):
    monkeypatch.setattr(gui, "tk", Mock())
    if env:
        monkeypatch.setenv("LBGPSDO_SIMULATE", argument)
    with pytest.raises(SystemExit) as exc:
        gui.main([] if env else ["--simulate", argument])
    assert exc.value.code == 2
    gui.tk.Tk.assert_not_called()


def widgets(app):
    app.simulate_var = Mock()
    app.device_box = Mock()
    app.device_var = Mock()
    app._set_banner = Mock()
    app._set_editor_state = Mock()
    app._clear_status = Mock()
    app.log = Mock()


def test_failed_setup_never_discovers_hardware(physical, monkeypatch):
    monkeypatch.setattr(gui.App, "_build", widgets)
    monkeypatch.setattr(lbgpsdo_sim.SimulatedHid, "from_spec", Mock(side_effect=ValueError("setup failed")))
    app = gui.App(Mock(), simulate="normal")
    try:
        app.worker.stop()
        app.worker.join(3)
        app._drain()
        assert not app.backend_ready
        app._set_banner.assert_called_once()
        app.scan()
        app.doctor()
        app.open_device({})
        assert not app.pending and app.worker.jobs.empty()
    finally:
        app.close()


def test_environment_simulation_owns_title_and_cannot_toggle_to_usb(physical, monkeypatch):
    monkeypatch.setattr(gui.App, "_build", widgets)
    monkeypatch.setenv("LBGPSDO_SIMULATE", "ublox7,mini")
    scan = Mock()
    monkeypatch.setattr(gui.App, "scan", scan)
    app = gui.App(Mock())
    try:
        app.worker.stop()
        app.worker.join(3)
        scan.assert_not_called()
        app._drain()
        scan.assert_called_once()
        assert app.backend_ready and app.simulate == "ublox7,mini"
        assert "(simulated)" in app.root.title.call_args.args[0]
        assert len(gui.scan_devices()) == 2
        app.simulate_var.get.return_value = False
        app._toggle_simulation()
        assert app.simulate and not app.pending
        assert len(gui.scan_devices()) == 2
    finally:
        app.close()


@pytest.mark.parametrize("spec", ["1", "yes", "TRUE", " on ", ", ".join(lbgpsdo_sim.SCENARIOS)])
def test_gui_and_simulator_accept_same_scenarios(physical, monkeypatch, spec):
    monkeypatch.setenv("LBGPSDO_SIMULATE", "bad")
    explicit = gui.simulation_spec(spec)
    clocks = lbgpsdo_sim.SimulatedHid.from_spec(explicit).clocks
    assert [c.scenario for c in clocks] == lbgpsdo_sim.simulation_names(spec)
    assert gui.build_parser().parse_args(["--simulate"]).simulate == "normal"


class ManualWorker:
    """Step the real job closures and replies independently, without sleeps."""

    def __init__(self, results):
        self.results = results
        self.jobs = []

    def start(self):
        pass

    def stop(self):
        pass

    def join(self, timeout):
        pass

    def submit(self, tag, fn, *args, **kwargs):
        self.jobs.append((tag, fn, args, kwargs))

    def run(self):
        while self.jobs:
            tag, fn, args, kwargs = self.jobs.pop(0)
            try:
                self.results.put((tag, True, fn(*args, **kwargs)))
            except (ValueError, RuntimeError) as exc:
                self.results.put((tag, False, exc))


def settle(app):
    for _ in range(12):
        app.worker.run()
        app._drain()
        if not app.worker.jobs:
            break
    assert not app.pending
    assert not any("Internal error" in str(call) for call in app.log.call_args_list)


@pytest.fixture
def desktop(physical, monkeypatch):
    def build(app):
        widgets(app)
        app.write_button = Mock()
        app.receiver_button = Mock()
        app.receiver_age = Mock()
        app.auto_receiver = Mock()
        app.auto_receiver.get.return_value = False
        app.auto_receiver_check = Mock()
        app.clockmenu = Mock()
        app.filemenu = Mock()
        app._show_receiver_rows = Mock()
        app._fill_editor = Mock()
        app.out_labels = app.out_checks = app.freq_entries = {2: Mock()}
        app.clock_rows = {k: Mock() for k in ("serial", "firmware", "usb", "pll", "flag", "loss",
                                               "out1", "out2", "level")}

    monkeypatch.setattr(gui.App, "_build", build)
    monkeypatch.setattr(gui, "Worker", ManualWorker)
    backend = lbgpsdo_sim.SimulatedHid(("ublox7", "normal"))
    backend.clocks[1].connected = False
    monkeypatch.setattr(lbgpsdo, "hid", backend)
    app = gui.App(Mock())
    settle(app)
    assert app.session and app.snapshot
    yield app, backend.clocks
    app.close()
    app.worker.run()


def test_failed_toggle_blocks_discovery(physical, desktop, monkeypatch):
    app, _ = desktop
    monkeypatch.setattr(lbgpsdo_sim.SimulatedHid, "from_spec", Mock(side_effect=RuntimeError("setup failed")))
    app.simulate_var.get.return_value = True
    app._toggle_simulation()
    settle(app)
    assert app.session is None and not app.backend_ready
    app.scan()
    app.doctor()
    app._tick()
    assert not app.worker.jobs and not app.pending
    assert "(disconnected)" in app.root.title.call_args.args[0]


def test_reconnect_only_selected_clock_on_reordered_bus(desktop):
    app, (a, b) = desktop
    b.connected = True
    lbgpsdo.hid.clocks.reverse()
    app.scan()
    settle(app)
    assert app.selection == 1 and a.opened == 1 and b.opened == 0
    a.connected = False
    b.index = 0  # B now occupies A's old path.
    app._lost(gui.GPSDODeviceError("disconnected"))
    app.auto_receiver.get.return_value = True
    app.scan()
    settle(app)
    assert app.session is None and app.searching and app.reconnect_at is not None
    assert b.opened == 0 and not b.commands
    a.connected, a.index = True, 3
    app.scan()
    settle(app)
    assert app.session.identity["path"] == "sim:3"
    assert app.session.identity["serial"] == a.serial and app.receiver["fix_ok"]
    assert not app.searching and app.reconnect_at is None and not b.commands


@pytest.mark.parametrize("kind", ["missing", "zero", "duplicate", "model"])
def test_untrusted_identity_pauses_until_explicit_selection(desktop, kind):
    app, (a, b) = desktop
    app.auto_receiver.get.return_value = True
    if kind == "model":
        a.pid = 0x2211
    elif kind == "duplicate":
        b.connected, b.serial = True, a.serial.lower()
    else:
        a.serial = None if kind == "missing" else "00000000"
    app.scan()
    settle(app)
    assert app.session is None and app.searching and a.opened == 1
    assert not b.opened and not b.commands and not a.commands
    app.device_box.current.return_value = 0
    app._on_device_selected()
    settle(app)
    assert app.session and app.snapshot
    if kind != "model":
        assert app.session.passive == (kind == "duplicate")
        assert app.session.only_clock == (kind != "duplicate")
    if kind == "duplicate":
        assert not a.commands and app.receiver is None


def select_without_serial(app, a, serial="0000000000"):
    """The clock restarts without a usable serial and the user picks it."""
    a.serial = serial
    app._close_session()
    app.scan()
    settle(app)
    assert app.session is None
    app.device_box.current.return_value = 0
    app._on_device_selected()
    settle(app)


@pytest.mark.parametrize("serial", [None, "", "0000000000"])
def test_only_clock_without_serial_reads_its_receiver(desktop, serial):
    app, (a, b) = desktop
    app.auto_receiver.get.return_value = True
    select_without_serial(app, a, serial)
    # The clock's own flag says "unlocked" here. Only the receiver shows the fix.
    assert not app.snapshot["status"]["sat_lock"] and app.receiver["fix_ok"]
    level, _, note = app._set_banner.call_args.args
    assert level == "good" and note == " ".join([gui.FLAG_NOTE, gui.ONLY_CLOCK_NOTE])
    assert a.commands and all(command[1] == 8 for command in a.commands)
    assert not b.opened


@pytest.mark.parametrize("serial", ["0000000000", "SIM00002"])
def test_clock_without_serial_next_to_its_twin_refuses_changes(desktop, serial):
    app, (a, b) = desktop
    b.connected, b.serial = True, serial
    select_without_serial(app, a)
    s = app.session
    assert "Changes are disabled" in app._set_banner.call_args.args[2]
    before = dict(s.device.read_config(update=False))
    for command, args in [(s.write, (before, before)), (s.identify, (1,)), (s.selftest, ())]:
        with pytest.raises(PermissionError, match="passive"):
            command(*args)
    app.identify(1)
    app.selftest()
    app.restore_file("bad.json")
    app.review()
    assert not app.pending and not a.commands
    assert s.device.read_config(update=False) == before


@pytest.mark.parametrize("serial", ["0000000000", "SIM00002"])
def test_second_clock_of_the_model_keeps_receiver_unread(desktop, serial):
    app, (a, b) = desktop
    b.connected, b.serial = True, serial
    app.auto_receiver.get.return_value = True
    select_without_serial(app, a)
    assert app.session and app.snapshot and app.receiver is None
    app.read_receiver()
    assert not app.pending and not a.commands and not b.commands


@pytest.mark.parametrize("change", ["second clock", "other path", "new serial"])
def test_changed_bus_stops_commands_without_serial(desktop, tmp_path, monkeypatch, change):
    app, (a, b) = desktop
    monkeypatch.setenv("LBGPSDO_BACKUPS", str(tmp_path / "backups"))
    select_without_serial(app, a)
    s, before = app.session, app.snapshot["config"]
    if change == "second clock":
        b.connected = True
    elif change == "other path":
        a.connected, b.connected, b.serial = False, True, a.serial
    else:
        a.serial = "SIM00001"
    for command in (lambda: s.read_receiver(duration=0.5), lambda: s.identify(1),
                    lambda: s.write(before, dict(before, level=3))):
        with pytest.raises(lbgpsdo.GPSDOIdentityError, match="only clock"):
            command()
    # An unplugged clock already fails to give its settings.
    with pytest.raises(lbgpsdo.GPSDODeviceError, match="only clock|unplugged"):
        s.save_backup(tmp_path / "manual.json")
    assert not a.commands and not b.commands and not list(tmp_path.iterdir())


def test_only_clock_without_serial_can_be_changed_after_review(desktop, tmp_path, monkeypatch):
    app, (a, b) = desktop
    monkeypatch.setenv("LBGPSDO_BACKUPS", str(tmp_path))
    select_without_serial(app, a)
    before = app.snapshot["config"]
    reviews = []
    app.confirm = lambda lines, warning: reviews.append(warning) or True
    app.show_info = Mock()
    app._review_data(dict(before, level=3), "test")
    settle(app)
    assert reviews == [gui.ONLY_CLOCK_WARNING]
    assert app.last_write[0] and [c[1] for c in a.commands] == [3]
    # The automatic backup names the model only, so it still fits once the
    # clock reports its real serial again. The settings come back exactly.
    data, meta = gui.load_settings_file(app.last_write[1])
    assert data == before and "serial" not in meta and meta["usb_id"] == "1dd2:2210"
    app.restore_file(app.last_write[1])
    settle(app)
    assert app.snapshot["config"] == before and len(reviews) == 2
    app.identify(1)
    app.selftest()
    settle(app)
    assert 2 in [c[1] for c in a.commands]
    assert app.show_info.call_args.args[0] == "Self-test passed"
    assert not b.opened


def test_only_clock_without_serial_survives_rescan_and_doctor(desktop):
    app, (a, b) = desktop
    select_without_serial(app, a)
    session, opened = app.session, a.opened
    app.scan()
    settle(app)
    assert app.session is session and a.opened == opened and app.selection == 0
    app.doctor()
    settle(app)
    assert app.session and app.session is not session and app.session.only_clock
    # A second clock of the model ends it. The user has to choose again.
    b.connected = True
    app.scan()
    settle(app)
    assert app.session is None and not b.opened
    # So does a failed read, as after unplugging. The next clock that shows
    # up without a serial is not taken for the old one.
    b.connected = False
    select_without_serial(app, a)
    app._lost(gui.GPSDODeviceError("unplugged"))
    app.scan()
    settle(app)
    assert app.session is None


def test_gps_flag_row_explains_the_banner(desktop):
    app, (a, _) = desktop
    flag = app.clock_rows["flag"].configure
    assert flag.call_args.kwargs == dict(text="unlocked", foreground=gui.COLOURS["warn"])
    app.read_receiver()
    settle(app)
    assert flag.call_args.kwargs == dict(text="unlocked, although the receiver has a fix", foreground="")
    a.receiver_fix = False
    app.read_receiver()
    settle(app)
    assert flag.call_args.kwargs["text"] == "unlocked"
    a.sat_flag = True
    app.refresh()
    settle(app)
    assert flag.call_args.kwargs == dict(text="locked", foreground="")


def test_factory_setting_is_not_logged_as_a_fault(desktop):
    app, (a, _) = desktop
    config = lbgpsdo.GPSDO()
    config.update(**lbgpsdo_sim.FACTORY_CONFIG)
    a._load(config)
    app.refresh()
    settle(app)
    assert app.snapshot["freq"]["fosc"] == 6100000000 and not app.snapshot["errors"]
    config.update(fin=99200, nc1_ls=124, nc2_ls=124)
    a._load(config)
    app.refresh()
    settle(app)
    logged = [call.args[0] for call in app.log.call_args_list if "Oscillator" in call.args[0]]
    assert logged == ["The clock's settings are outside the checked range: Oscillator frequency is "
                      "6.200 GHz, but must be in the range of 4.85 GHz to 5.67 GHz"]


def test_passive_window_never_asks_clock_without_serial(desktop):
    app, (a, _) = desktop
    app.passive = True
    app.auto_receiver.get.return_value = True
    select_without_serial(app, a)
    app.read_receiver()
    with pytest.raises(PermissionError, match="passive"):
        app.session.read_receiver()
    assert not app.pending and not a.commands and app.receiver is None


def test_late_jobs_cannot_change_the_selected_clock(desktop):
    app, (a, b) = desktop
    b.connected = True
    app.scan()
    settle(app)
    app.read_receiver()
    app.worker.run()  # A's good answer is waiting in the UI queue.
    app.refresh()
    app.worker.run()
    app._plan_session = app.session
    app._plan_base = app.snapshot["config"]
    app.editor_dirty = True
    app.identify(1)  # Queued, but has not started yet.
    stop_blinking = app.root.after.call_args.args[1]
    app.device_box.current.return_value = 1
    app._on_device_selected()
    assert app._plan_session is None and app._plan_base is None and not app.editor_dirty
    assert app.snapshot is app.receiver is None
    stop_blinking()
    settle(app)
    assert app.session.identity["serial"] == b.serial
    assert app.snapshot["status"]["sat_lock"]
    assert app.receiver is None and not b.commands
    assert all(command[1] == 8 for command in a.commands)


def test_path_substitution_between_discovery_and_open(desktop):
    app, (a, b) = desktop
    app._lost(gui.GPSDODeviceError("disconnected"))
    app.scan()
    app.worker.run()
    app._drain()
    assert "open" in app.pending
    a.connected, b.connected, b.index = False, True, a.index
    settle(app)
    assert not app.session and app.searching and not b.commands


def test_passive_session_and_gui_issue_no_commands(desktop, tmp_path, monkeypatch):
    app, (a, _) = desktop
    app.passive = True
    app.auto_receiver.get.return_value = True
    app._close_session()
    app.scan()
    settle(app)
    s = app.session
    assert s.passive and app.snapshot["status"]["pll_lock"]
    monkeypatch.setattr(lbgpsdo, "doctor", Mock())
    app._tick()
    app.read_receiver()
    app.selftest()
    app.doctor()
    app.identify(1)
    app.restore_from_file()
    app.restore_file("bad.json")
    app.review()
    app._review_data({}, "test")
    assert app.pending == {"snapshot"}
    settle(app)
    lbgpsdo.doctor.assert_not_called()
    for command, args in [(s.write, ({}, {})), (s.identify, (1,)), (s.read_receiver, ()), (s.selftest, ())]:
        with pytest.raises(PermissionError, match="passive"):
            command(*args)
    path = tmp_path / "passive.json"
    s.save_backup(str(path))
    assert gui.load_settings_file(path)[1]["serial"] == a.serial
    assert not a.commands and app.receiver is None and app.receiver_attempt_at is None


@pytest.mark.parametrize("arg", ["--smoke-test", "--require-hidapi"])
def test_cannot_override_passive_with_smoke_test(physical, arg):
    with pytest.raises(SystemExit) as exc:
        gui.main(["--passive", arg])
    assert exc.value.code == 2


def test_delayed_receiver_reply_and_manual_expiry(desktop, monkeypatch):
    app, _ = desktop
    assert not app.auto_receiver.get()
    reply = app.session.read_receiver(duration=0.5)
    # At this fractional uptime (start + 66) - start rounds below 66.
    now = reply["sampled_at"] = 62.003
    monkeypatch.setattr(gui.time, "monotonic", lambda: now)
    app._on_receiver(True, reply)
    assert app._set_banner.call_args.args[0] == "good"
    reply["status"] = dict(reply["status"], pll_lock=False)
    app._on_receiver(True, reply)
    assert app._set_banner.call_args.args[0] == "bad"
    app.snapshot["status"]["pll_lock"] = True
    now += gui.RECEIVER_MAX_AGE_S
    app._tick()
    assert not app.receiver and app._set_banner.call_args.args[0] == "warn"
    assert "expired" in str(app._show_receiver_rows.call_args)
    app._on_receiver(True, reply)  # A delayed delivery cannot restart the timer.
    assert not app.receiver and app._set_banner.call_args.args[0] == "warn"


@pytest.mark.parametrize("failure", [ValueError("poll failed"), None])
def test_failed_receiver_refresh_does_not_renew_last_success(desktop, monkeypatch, failure):
    app, _ = desktop
    reply = app.session.read_receiver(duration=0.5)
    # Reproduce a fractional uptime where subtracting the retry epoch loses a tick.
    reply["sampled_at"] = 0.005
    now = reply["sampled_at"]
    monkeypatch.setattr(gui.time, "monotonic", lambda: now)
    app._on_receiver(True, reply)
    success = app.receiver_at
    now = success + 32
    no_reply = {"view": gui.receiver_view({"stats": {"ubx_reports": 1}}), "sampled_at": now}
    assert not no_reply["view"]["answered"]
    app.session.read_receiver = Mock(side_effect=failure, return_value=no_reply)
    app.read_receiver()
    settle(app)
    assert app.receiver_at == success and app.receiver_attempt_at == now
    assert app._set_banner.call_args.args[0] == "warn"
    assert "32 s ago" in str(app.receiver_age.configure.call_args)
    app.auto_receiver.get.return_value = True
    now += gui.RECEIVER_EVERY_S - 1
    app._tick()
    assert "receiver" not in app.pending
    now += 1
    app._tick()
    assert "receiver" in app.pending


@pytest.mark.skipif(gui.tk is None or (sys.platform.startswith("linux") and not os.environ.get("DISPLAY")),
                    reason="needs tkinter and a display")
def test_passive_window_disables_commands_and_keeps_status(physical):
    root = gui.tk.Tk()
    root.withdraw()
    app = gui.App(root, simulate="ublox7", passive=True)
    try:
        deadline = time.monotonic() + 10
        while app.snapshot is None and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert app.snapshot and app.snapshot["status"]["pll_lock"]
        assert "passive" in root.title() and "simulated" in root.title()
        assert app.receiver_button.instate(["disabled"]) and not app.auto_receiver.get()
        assert app.auto_receiver_check.instate(["disabled"]) and app.write_button.instate(["disabled"])
        assert app.filemenu.entrycget("Restore settings*", "state") == "disabled"
        for label in ("Blink the LED of output 1", "Blink the LED of output 2", "Check the setup*", "Run the self-test*"):
            assert app.clockmenu.entrycget(label, "state") == "disabled"
        assert "Read the receiver" not in app.banner.cget("text")
        assert not lbgpsdo.hid.clocks[0].commands
    finally:
        app.close()
