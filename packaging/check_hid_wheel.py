"""Check an installed wheel with python -I. Never enumerate or open USB devices."""

import os
import re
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


def main():
    wheel = metadata.distribution("lbgpsdo")
    provider = metadata.distribution("hidapi")
    check_requirements(wheel, provider)
    os.environ.pop("LBGPSDO_SIMULATE", None)
    import lbe142x
    import lbgpsdo
    import lbgpsdo_hid

    check_modules(wheel, lbgpsdo, lbe142x, lbgpsdo_hid)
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
