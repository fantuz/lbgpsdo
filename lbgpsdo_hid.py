# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared physical HID backend. Importing this module never opens a clock."""

import sys
from contextlib import suppress


def _installed(name):
    from importlib import metadata
    try:
        metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return False
    return True


def _has_api(module, constructor):
    return callable(getattr(module, "enumerate", None)) and callable(getattr(module, constructor, None))


def load_backend():
    """Load the physical binding lazily. Each CLI owns its own session."""
    # A pip upgrade can leave the old wrapper alongside the native extension.
    # A frozen app carries only the build's chosen binding, with no pip metadata.
    if not getattr(sys, "frozen", False) and _installed("hid") and _installed("hidapi"):
        raise ImportError("Both hid and hidapi are installed. Use a fresh environment with only hidapi.")
    try:
        import hid
    except (ImportError, OSError) as exc:
        raise ImportError("Cannot load the HID binding. Install hidapi in a fresh environment "
                          "or use Debian/Ubuntu's python3-hid. %s" % exc) from exc

    if _has_api(hid, "Device"):
        return hid
    if not _has_api(hid, "device"):
        raise ImportError("Unsupported hid module. Install hidapi in a clean environment.")
    return _CythonHidapi(hid)


class _CythonHidapi:
    """
    Make cython-hidapi look like pyhidapi.

    Two python packages install a module named `hid`. PyPI's `hid` (pyhidapi)
    has the class `Device`; PyPI's `hidapi`, which Debian and Ubuntu ship as
    `python3-hid`, has `device` with another calling convention. The latter
    also brings a separate `hidraw` module on Linux. It is preferred, because
    the plain `hid` module then uses libusb, which needs access to the raw USB
    device and takes the device away from the kernel driver.
    """

    def __init__(self, module):
        if sys.platform.startswith("linux"):
            try:
                import hidraw
                if _has_api(hidraw, 'device'):
                    module = hidraw
            except (ImportError, OSError):
                pass
        self.module = module


    def enumerate(self, vid = 0, pid = 0):
        return self.module.enumerate(vid, pid)


    def Device(self, path):
        return _CythonHidapiDevice(self.module, path)



class _CythonHidapiDevice:
    """
    An open device of cython-hidapi with the methods of `hid.Device`.
    """

    def __init__(self, module, path):
        self.device = module.device()
        try:
            self._check(self.device.open_path(path))
        except Exception:
            # The caller never receives a handle to close on this path.
            with suppress(OSError):
                self.device.close()
            raise


    def _check(self, result):
        # Depending on its version the library returns -1 instead of raising.
        if isinstance(result, int) and result < 0:
            error = getattr(self.device, "error", None)
            raise OSError((error() if callable(error) else None) or "transfer failed")
        return result


    @property
    def serial(self):
        return self.device.get_serial_number_string()


    def send_feature_report(self, data):
        return self._check(self.device.send_feature_report(data))


    def _report(self, result):
        data = self._check(result)
        # bytes(n) would silently manufacture a report containing n zeroes.
        if isinstance(data, int) or data is None:
            raise OSError("Expected HID report data")
        return bytes(data)


    def get_feature_report(self, report_id, size):
        return self._report(self.device.get_feature_report(report_id, size))


    def read(self, size, timeout = None):
        # A timeout of 0 means "wait forever" for cython-hidapi.
        return self._report(self.device.read(size, 0 if timeout is None else max(1, timeout)))


    def close(self):
        self.device.close()
