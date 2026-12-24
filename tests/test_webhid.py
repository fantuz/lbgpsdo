"""Offline WebHID tests. The browser demos must agree with the Python simulator."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import lbgpsdo  # noqa: E402
import lbgpsdo_sim  # noqa: E402

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node.js is unavailable")


def test_webhid_transport():
    subprocess.run([NODE, "--test", "web/clock.test.mjs"], cwd=ROOT, check=True, timeout=30)


@pytest.mark.parametrize("demo,scenario", [
    ("normal", "normal"), ("warning", "ublox7"), ("mini", "mini"), ("unlocked", "fw105"),
])
def test_webhid_demo(monkeypatch, demo, scenario):
    script = "import {demo} from './web/clock.mjs'; console.log(JSON.stringify(demo(process.argv[1])))"
    view = json.loads(subprocess.check_output(
        [NODE, "--input-type=module", "-e", script, demo], cwd=ROOT, timeout=15))

    hid = lbgpsdo_sim.SimulatedHid([scenario])
    monkeypatch.setattr(lbgpsdo, "hid", hid)
    clock = hid.clocks[0]
    if demo == "warning":
        # Same 6.100 GHz oscillator as the desktop high_oscillator fixture.
        plan = lbgpsdo.GPSDO()
        plan.update(out1=True, out2=True, level=3, fin=97600, n3=1, n2_hs=10,
                    n2_ls=6250, n1_hs=5, nc1_ls=122, nc2_ls=122, skew=0, bw=9)
        clock._load(plan)
    elif demo == "unlocked":
        clock.sat_flag = False
        clock.pll_locked_at = float("inf")

    with lbgpsdo.GPSDODevice.open() as device:
        status = device.read_status()
        config = device.read_config()
        freq, errors, _ = device.freqplan()
        assert view["firmware"] == device.firmware
        assert view["status"] == dict(pll=status["pll_lock"], gps=status["sat_lock"],
                                      loss=status["loss_count"], length=device.report_length)
    mini = clock.pid == 0x2211
    assert view["model"] == ("Mini" if mini else "LBE-1418")
    settings = view["config"]
    assert len(settings.pop("errors")) == sum(bool(error) for error in errors.values())
    assert settings == dict(out1=config["out1"], out2=not mini and config["out2"],
                            levelMa=8 * (config["level"] + 1), fosc=freq["fosc"],
                            f1=freq["fout1"], f2=freq["fout2"])
    assert not clock.commands
