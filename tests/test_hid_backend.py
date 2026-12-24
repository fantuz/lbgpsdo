"""Exercise the shared loader with synthetic modules and distribution metadata."""

import builtins
from importlib import metadata
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lbe142x  # noqa: E402
import lbgpsdo  # noqa: E402
import lbgpsdo_hid as backend  # noqa: E402


def unexpected_access(*args, **kwargs):
    pytest.fail("Loading a backend must not enumerate or open devices")


def binding(name, constructor="device"):
    module = ModuleType(name)
    module.enumerate = unexpected_access
    setattr(module, constructor, unexpected_access)
    return module


def missing_library(monkeypatch, module):
    original = builtins.__import__

    def broken_import(name, *args, **kwargs):
        if name == module:
            raise OSError("missing shared library")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", broken_import)


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    packages = set()

    def distribution(name):
        if name not in packages:
            raise metadata.PackageNotFoundError(name)
        return SimpleNamespace(name=name)

    monkeypatch.setattr(metadata, "distribution", distribution)
    monkeypatch.setattr(backend, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setitem(sys.modules, "hid", binding("hid"))
    monkeypatch.setitem(sys.modules, "hidraw", None)
    monkeypatch.delenv("LBGPSDO_SIMULATE", raising=False)
    for cli in (lbgpsdo, lbe142x):
        monkeypatch.setattr(cli, "hid", None)
    return packages


def test_legacy_binding_is_unchanged(monkeypatch, installed):
    installed.add("hid")
    legacy = binding("hid", "Device")
    monkeypatch.setitem(sys.modules, "hid", legacy)
    monkeypatch.setitem(sys.modules, "hidraw", binding("hidraw"))
    assert lbgpsdo._hid() is lbe142x._hid() is legacy


@pytest.mark.parametrize("platform, expected", [
    ("linux", "hidraw"), ("darwin", "hid"), ("win32", "hid"),
])
def test_clis_share_adapter_but_cache_independently(monkeypatch, platform, expected):
    backend.sys.platform = platform
    monkeypatch.setitem(sys.modules, "hidraw", binding("hidraw"))
    classic = lbgpsdo._hid()
    newer = lbe142x._hid()
    assert classic is not newer
    assert lbgpsdo._hid() is classic and lbe142x._hid() is newer
    for adapter in (classic, newer):
        assert isinstance(adapter, backend._CythonHidapi)
        assert adapter.module is sys.modules[expected]
    assert not hasattr(sys.modules["hid"], "Device")


@pytest.mark.parametrize("failure", ["missing", "wrong API", "library error"])
def test_linux_falls_back_when_hidraw_is_unusable(monkeypatch, failure):
    if failure == "wrong API":
        monkeypatch.setitem(sys.modules, "hidraw", binding("hidraw", "Device"))
    elif failure == "library error":
        missing_library(monkeypatch, "hidraw")
    assert backend.load_backend().module is sys.modules["hid"]


def test_main_binding_library_failure_is_actionable(monkeypatch):
    missing_library(monkeypatch, "hid")
    with pytest.raises(ImportError, match="Install hidapi") as error:
        backend.load_backend()
    assert isinstance(error.value.__cause__, OSError)


def test_conflict_surfaces_to_both_clis_and_doctor(installed):
    installed.update(["hid", "hidapi"])
    for cli in (lbgpsdo, lbe142x):
        with pytest.raises(cli.GPSDODeviceError, match="Both hid and hidapi") as error:
            cli._hid()
        assert isinstance(error.value.__cause__, ImportError)
        assert cli.hid is None
    check = lbgpsdo.doctor()[-1]
    assert check["check"] == "hidapi" and check["status"] == "fail"
    assert "fresh environment" in check["detail"]


@pytest.mark.parametrize("scenario", ["", " ", "normal,", "typo"])
def test_invalid_simulation_blocks_usb(monkeypatch, scenario):
    monkeypatch.setenv("LBGPSDO_SIMULATE", scenario)
    monkeypatch.setattr(lbgpsdo, "hid", None)
    monkeypatch.setattr(lbgpsdo, "load_backend", lambda: pytest.fail("unexpected HID access"))
    with pytest.raises(lbgpsdo.GPSDODeviceError, match="Invalid LBGPSDO_SIMULATE"):
        lbgpsdo._hid()
    assert lbgpsdo.hid is None


def test_simulation_and_frozen_build_ignore_host_distributions(monkeypatch, installed):
    installed.update(["hid", "hidapi"])
    monkeypatch.setenv("LBGPSDO_SIMULATE", "normal")
    assert type(lbgpsdo._hid()).__name__ == "SimulatedHid"
    backend.sys.frozen = True
    assert lbe142x._hid().module is sys.modules["hid"]


@pytest.mark.parametrize("method", ["device", "enumerate"])
def test_rejects_noncallable_api(method):
    setattr(sys.modules["hid"], method, None)
    with pytest.raises(ImportError, match="Unsupported hid module"):
        backend.load_backend()


def test_negative_transfer_without_error_method():
    fake = SimpleNamespace(open_path=lambda path: None, read=lambda size, timeout: -1)
    sys.modules["hid"].device = lambda: fake
    handle = backend.load_backend().Device(path=b"test")
    with pytest.raises(OSError, match="transfer failed"):
        handle.read(2)


@pytest.mark.parametrize("result", [2, 60, 0, None])
def test_read_never_synthesizes_a_zero_filled_report(result):
    fake = SimpleNamespace(open_path=lambda path: None, read=lambda size, timeout: result,
                           get_feature_report=lambda report_id, size: result)
    sys.modules["hid"].device = lambda: fake
    handle = backend.load_backend().Device(path=b"test")
    with pytest.raises(OSError, match="report data"):
        handle.read(64)
    with pytest.raises(OSError, match="report data"):
        handle.get_feature_report(9, 60)


def test_open_failure_closes_once_without_switching_backends(monkeypatch):
    raw = binding("hidraw")
    closed = []
    def denied(path):
        raise OSError("permission denied")
    raw.device = lambda: SimpleNamespace(open_path=denied, close=lambda: closed.append(True))
    monkeypatch.setitem(sys.modules, "hidraw", raw)
    with pytest.raises(OSError, match="permission denied"):
        backend.load_backend().Device(path=b"test")
    assert closed == [True]
