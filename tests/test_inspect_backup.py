"""The offline inspector must never open a clock or repeat untrusted text."""

import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lbgpsdo


SETTINGS = json.loads((Path(__file__).resolve().parents[1] / "examples/25_10.json").read_text())


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(lbgpsdo, "_hid", lambda: pytest.fail("unexpected device access"))


def run(capsys, monkeypatch, data, as_json=True):
    stream = io.StringIO(data if isinstance(data, str) else json.dumps(data))
    monkeypatch.setattr(sys, "stdin", stream)
    rc = lbgpsdo.main(["inspect-backup", "-"] + (["--json"] if as_json else []))
    captured = capsys.readouterr()
    assert not captured.err and not stream.closed
    assert "PRIVATE" not in captured.out
    return rc, json.loads(captured.out) if as_json else captured.out


def test_legacy_file_is_checked_without_modifying_it(capsys):
    path = Path(__file__).resolve().parents[1] / "examples/25_10.json"
    before = path.read_bytes()
    assert lbgpsdo.main(["inspect-backup", str(path), "-j"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['ok'] and result['legacy'] and result['status'] == "complete"
    assert result['binding'] == "unbound" and not result['target_checked']
    assert result['frequencies_hz']['fosc']['value'] == 5400000000
    assert result['frequencies_hz']['fout1']['value'] == 10000000
    assert path.read_bytes() == before


@pytest.mark.parametrize("meta, binding", [
    ({}, "unbound"), ({"serial": "PRIVATE"}, "serial"),
    ({"usb_id": "1dd2:2211"}, "model"),
    ({"serial": "PRIVATE", "usb_id": "1dd2:2210"}, "model+serial"),
])
def test_redacts_identity_and_ignores_stored_warnings(capsys, monkeypatch, meta, binding):
    data = dict(SETTINGS, meta=dict(meta, model="PRIVATE", restore_warning="PRIVATE", fout1="PRIVATE"),
                description="PRIVATE", location="PRIVATE")
    rc, result = run(capsys, monkeypatch, data)
    assert rc == 0 and not result['legacy'] and result['binding'] == binding
    assert not result['target_checked'] and result['errors'] == {}
    assert "1dd2" not in json.dumps(result)
    rc, text = run(capsys, monkeypatch, data, as_json=False)
    assert rc == 0 and binding in text and "1dd2" not in text and "Offline" in text


def test_recomputes_oscillator_even_with_false_metadata(capsys, monkeypatch):
    data = dict(SETTINGS, fin=97600, n3=1, n2_hs=10, n2_ls=6250, n1_hs=5,
                nc1_ls=122, nc2_ls=122, meta={"restore_warning": "PRIVATE", "fosc": 5000000000})
    rc, result = run(capsys, monkeypatch, data)
    assert rc == 2 and not result['ok'] and result['status'] == "invalid"
    assert "6.100 GHz" in result['errors']['fosc']
    assert result['frequencies_hz']['fosc']['value'] == 6100000000


@pytest.mark.parametrize("missing", lbgpsdo.CONFIG_KEYS)
def test_missing_fields_never_take_defaults(capsys, monkeypatch, missing):
    partial = SETTINGS.copy()
    del partial[missing]
    rc, result = run(capsys, monkeypatch, partial)
    assert rc == 2 and result['status'] == "partial" and not result['ok']
    assert result['missing'] == [missing] and "frequencies_hz" not in result
    assert result['errors'] == {}


@pytest.mark.parametrize("changes, error", [
    (dict(fin=97600, n3=1, n2_hs=10, n2_ls=6250, n1_hs=5, nc1_ls=122, nc2_ls=122), "fosc"),
    (dict(skew=99), "skew"),
])
def test_missing_level_does_not_hide_known_limit_failures(capsys, monkeypatch, changes, error):
    data = dict(SETTINGS, **changes)
    del data['level']
    rc, result = run(capsys, monkeypatch, data)
    assert rc == 2 and result['status'] == "invalid" and not result['ok']
    assert result['missing'] == ["level"] and set(result['errors']) == {error}
    assert "frequencies_hz" not in result


def test_phase_detector_warning_matches_enforced_range(capsys, monkeypatch):
    # The validator uses 10 kHz even though the chip's manual lists 2 kHz.
    for fin in (19998, 4000002):
        rc, result = run(capsys, monkeypatch, dict(fin=fin, n3=2))
        assert rc == 2 and result['status'] == "invalid"
        assert "10 kHz to 2 MHz" in result['errors']['f3']
    for fin in (20000, 4000000):
        _, result = run(capsys, monkeypatch, dict(fin=fin, n3=2))
        assert result['status'] == "partial" and result['errors'] == {}


def test_sparse_checks_depend_only_on_fields_present(capsys, monkeypatch):
    data = dict(nc2_ls=24, skew=99, fin=97600, n3=1, n2_hs=10, n2_ls=6250)
    rc, result = run(capsys, monkeypatch, data)
    assert rc == 2 and result['status'] == "invalid"
    assert set(result['errors']) == {"skew", "fosc"}
    assert "frequencies_hz" not in result
    del data['nc2_ls'], data['n3']
    rc, result = run(capsys, monkeypatch, data)
    assert rc == 2 and result['status'] == "partial" and result['errors'] == {}


@pytest.mark.parametrize("data", [
    {}, [], '{"PRIVATE":', '{"level":1,"level":2}', '{"level":2,"PRIVATE":NaN}',
    {"f1": 10000000, "level": 2}, {"level": True}, {"out1": 1},
    dict(SETTINGS, level="PRIVATE"), dict(SETTINGS, n3=0), dict(SETTINGS, skew=99),
    dict(SETTINGS, meta="PRIVATE"), dict(SETTINGS, meta={"serial": "00000000"}),
    dict(SETTINGS, meta={"usb_id": "PRIVATE"}),
])
def test_invalid_inputs_are_redacted(capsys, monkeypatch, data):
    rc, result = run(capsys, monkeypatch, data)
    assert rc == 2 and not result['ok'] and result['status'] == "invalid" and result['errors']


def test_unreadable_path_is_not_exposed(capsys):
    assert lbgpsdo.main(["inspect-backup", "PRIVATE/nonexistent.json", "--json"]) == 1
    captured = capsys.readouterr()
    assert "PRIVATE" not in captured.out and not captured.err
    assert json.loads(captured.out)['status'] == "unreadable"
