"""Desktop safeguards exercised without a display or a USB device."""

import sys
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
