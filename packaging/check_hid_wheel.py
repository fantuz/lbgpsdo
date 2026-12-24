"""Check an installed wheel with python -I. Never enumerate or open USB devices."""

import json
import os
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement


def check_requirements(wheel, provider):
    pins = Path(__file__).with_name("requirements-build.txt").read_text(encoding="utf-8")
    versions = re.findall(r"^hidapi\s*==\s*([^\s#]+)", pins, re.MULTILINE | re.IGNORECASE)
    if versions != [provider.version]:
        raise SystemExit(f"Expected one hidapi pin matching the installed {provider.version}, found {versions}")

    active = [req for req in map(Requirement, wheel.requires or [])
              if not req.marker or req.marker.evaluate()]
    requirements = [req for req in active if req.name.lower() == "hidapi"]
    if not requirements or any(provider.version not in req.specifier for req in requirements):
        raise SystemExit(f"Wheel must require hidapi and allow {provider.version}, found {requirements}")
    if any(req.name.lower() == "hid" for req in active):
        raise SystemExit("The wheel requires conflicting providers of the hid module")


def check_modules(dist, *modules):
    # Compare with the installed wheel's RECORD to catch source-tree imports.
    files = {dist.locate_file(path).resolve() for path in dist.files or []}
    for module in modules:
        if Path(module.__file__).resolve() not in files:
            raise SystemExit(f"{module.__name__} did not load from the {dist.name} wheel")


def check_companion_commands(version):
    """Exercise installed console scripts from the SDR box helper's working directory."""
    env = {"PATH": "/bin:/usr/bin", "LC_ALL": "C.UTF-8",
           "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1"}
    scripts = Path(sys.executable).parent

    def run(command, *args):
        return subprocess.check_output([scripts / command, *args], cwd="/",
                                       env=env, timeout=4, text=True)

    for command in ("lbgpsdo", "lbe142x"):
        if run(command, "--version").split()[-1] != version:
            raise SystemExit(f"Unexpected {command} console script version")
    env["LBGPSDO_SIMULATE"] = "normal"
    row, = json.loads(run("lbgpsdo", "detail", "--json"))
    if (row["path"] != "sim:0" or row["usb_id"] != "1dd2:2210"
            or row["config"]["level_ma"] != 8 or row["valid"] is not True):
        raise SystemExit("Unexpected simulated detail from the installed companion")


def main():
    wheel = metadata.distribution("lbgpsdo")
    provider = metadata.distribution("hidapi")
    check_requirements(wheel, provider)
    os.environ.pop("LBGPSDO_SIMULATE", None)
    import lbe142x
    import lbgpsdo
    import lbgpsdo_hid

    check_modules(wheel, lbgpsdo, lbe142x, lbgpsdo_hid)
    if sys.platform.startswith("linux"):
        check_companion_commands(wheel.version)
    expected = "hidraw" if sys.platform.startswith("linux") else "hid"
    for cli in (lbgpsdo, lbe142x):
        backend = cli._hid()
        if not isinstance(backend, lbgpsdo_hid._CythonHidapi):
            raise SystemExit(f"{cli.__name__} did not select hidapi. Check for a conflicting hid package.")
        module = backend.module
        if module.__name__ != expected:
            raise SystemExit(f"{cli.__name__} loaded {module.__name__} instead of {expected}")
        check_modules(provider, module)
        if not callable(getattr(module, "device", None)) or not callable(getattr(module, "enumerate", None)):
            raise SystemExit(f"{expected} lacks the hidapi device or enumeration API")
        print(f"{cli.__name__} {wheel.version} loaded hidapi {provider.version} ({expected})")


if __name__ == "__main__":
    main()
