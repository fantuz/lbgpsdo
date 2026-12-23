"""Offline checks for promoting CI build artifacts to a release."""

import hashlib
import io
import stat
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging"))
try:
    import ci_reuse
    import promote
    import release
finally:
    sys.path.pop(0)

REPO = "fantuz/lbgpsdo"
SHA = "ab12" * 10
RUN_ID = 123
RUN = {
    "name": "CI",
    "path": ".github/workflows/ci.yml",
    "event": "push",
    "head_branch": "master",
    "status": "completed",
    "conclusion": "success",
    "head_sha": SHA,
    "repository": {"full_name": REPO},
    "head_repository": {"full_name": REPO},
}
ARCHIVE = release.archive_name("linux-x86_64")


@pytest.fixture
def jobs():
    names = [f"Tests (Python {v})" for v in ("3.10", "3.12", "3.13")]
    names.extend(f"Build {target}" for target in release.TARGETS)
    names.append("CI gate")
    return [{"name": name, "status": "completed", "conclusion": "success"} for name in names] + [
        {"name": "Publish release", "status": "completed", "conclusion": "skipped"}
    ]


def test_successful_master_push(jobs):
    assert promote.validate_run(RUN, jobs, REPO) == SHA


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Other"},
        {"path": ".github/workflows/other.yml"},
        {"event": "pull_request"},
        {"head_branch": "feature"},
        {"status": "in_progress"},
        {"conclusion": "failure"},
        {"repository": {"full_name": "other/repo"}},
        {"head_repository": {"full_name": "fork/lbgpsdo"}},
        {"head_sha": SHA[:-1]},
        {"head_sha": SHA.upper()},
        {"head_sha": "z" * 40},
    ],
)
def test_reject_wrong_run(jobs, change):
    with pytest.raises(ValueError):
        promote.validate_run(RUN | change, jobs, REPO)


@pytest.mark.parametrize(
    "name, change",
    [
        ("Tests (Python 3.12)", {"name": "Tests (Python 3.11)"}),
        ("Build windows-arm64", {"conclusion": "skipped"}),
        ("Build linux-x86_64", {"status": "in_progress"}),
        ("CI gate", {"conclusion": "failure"}),
    ],
)
def test_require_all_successful_jobs(jobs, name, change):
    next(job for job in jobs if job["name"] == name).update(change)
    with pytest.raises(ValueError):
        promote.validate_run(RUN, jobs, REPO)


@pytest.fixture
def artifacts():
    return [
        {
            "name": f"build-{target}",
            "id": i,
            "expired": False,
            "size_in_bytes": 2_000_000,
            "digest": f"sha256:{i:064x}",
            "workflow_run": {"id": RUN_ID, "head_sha": SHA},
        }
        for i, target in enumerate(release.TARGETS, 1)
    ]


def test_require_one_artifact_per_target(artifacts):
    promote.validate_artifacts(artifacts, RUN_ID, SHA)
    with pytest.raises(ValueError):
        promote.validate_artifacts(artifacts[:-1], RUN_ID, SHA)
    with pytest.raises(ValueError):
        promote.validate_artifacts(artifacts + [artifacts[0]], RUN_ID, SHA)


@pytest.mark.parametrize(
    "change",
    [
        {"expired": True},
        {"name": "build-other"},
        {"id": None},
        {"size_in_bytes": 0},
        {"digest": "sha256:abc"},
        {"workflow_run": {"id": 999, "head_sha": SHA}},
        {"workflow_run": {"id": RUN_ID, "head_sha": "b" * 40}},
    ],
)
def test_reject_invalid_artifact(artifacts, change):
    artifacts[0].update(change)
    with pytest.raises(ValueError):
        promote.validate_artifacts(artifacts, RUN_ID, SHA)


def upload(*names, mode=stat.S_IFREG):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name in names:
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (mode | 0o644) << 16
            archive.writestr(entry, b"desktop build")
    blob = data.getvalue()
    return blob, {
        "name": "build-linux-x86_64",
        "size_in_bytes": len(blob),
        "digest": "sha256:" + hashlib.sha256(blob).hexdigest(),
    }


def test_unpack_preserves_archive(tmp_path):
    blob, artifact = upload(ARCHIVE)
    promote.unpack(blob, artifact, tmp_path)
    assert list(tmp_path.iterdir()) == [tmp_path / ARCHIVE]
    assert (tmp_path / ARCHIVE).read_bytes() == b"desktop build"


@pytest.mark.parametrize("change", [{"digest": "sha256:" + "0" * 64}, {"size_in_bytes": 1}])
def test_reject_mismatched_download(tmp_path, change):
    blob, artifact = upload(ARCHIVE)
    with pytest.raises(ValueError):
        promote.unpack(blob, artifact | change, tmp_path)
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize(
    "names, mode",
    [
        ([ARCHIVE, "extra"], stat.S_IFREG),
        (["../" + ARCHIVE], stat.S_IFREG),
        ([release.archive_name("linux-arm64")], stat.S_IFREG),
        ([release.archive_name("linux-x86_64", version=None)], stat.S_IFREG),
        ([ARCHIVE], stat.S_IFLNK),
    ],
)
def test_reject_unexpected_members(tmp_path, names, mode):
    folder = tmp_path / "release"
    folder.mkdir()
    blob, artifact = upload(*names, mode=mode)
    with pytest.raises(ValueError):
        promote.unpack(blob, artifact, folder)
    assert list(tmp_path.rglob("*")) == [folder]


def draft(**kwargs):
    return {
        "id": 72,
        "draft": True,
        "prerelease": False,
        "tag_name": release.TAG,
        "target_commitish": SHA,
        "body": "Notes\r\n",
        "assets": [],
    } | kwargs


@pytest.mark.parametrize(
    "change",
    [
        {"draft": False},
        {"prerelease": True},
        {"target_commitish": "c" * 40},
        {"tag_name": "v0.0.1"},
        {"body": "Other notes"},
    ],
)
def test_reject_other_release(change):
    with pytest.raises(ValueError):
        promote.check_draft(draft(**change), SHA, "Notes\n")


def test_existing_asset_requires_exact_digest():
    asset = {"name": "archive", "size": 7, "state": "uploaded", "digest": "sha256:" + "1" * 64}
    expected = {"archive": (7, asset["digest"])}
    assert promote.verified_names([asset], expected) == {"archive"}
    for bad in ({"size": 4}, {"name": "unexpected"}, {"state": "new"}, {"digest": "sha256:" + "2" * 64}):
        with pytest.raises(ValueError):
            promote.verified_names([asset | bad], expected)
    with pytest.raises(ValueError):
        promote.verified_names([asset, asset], expected)


def test_resume_only_missing_files_and_publish_after_verification(tmp_path, monkeypatch):
    def asset(name):
        path = tmp_path / name
        path.write_bytes(name.encode())
        return {
            "name": name,
            "state": "uploaded",
            "size": path.stat().st_size,
            "digest": "sha256:" + release.sha256(path),
        }

    first, second = asset("one"), asset("two")
    item = draft(assets=[first])
    calls = []
    monkeypatch.setattr(promote.time, "sleep", lambda _: None)
    monkeypatch.setattr(promote, "check_target", lambda repo, sha: calls.append("target"))
    monkeypatch.setattr(promote, "api", lambda repo, route: [item] if "?" in route else item)

    def cli(*args):
        if args[:2] == ("release", "upload"):
            assert args[2:] == (release.TAG, str(tmp_path / "two"), "--repo", REPO)
            calls.append("upload")
            item["assets"].append(second)
            return b""
        assert args[:4] == ("api", "--method", "PATCH", f"repos/{REPO}/releases/72")
        calls.append("publish")
        return b'{"html_url": "published"}'

    monkeypatch.setattr(promote, "gh", cli)
    promote.promote(REPO, SHA, tmp_path, "Notes\n", False)
    assert calls == []
    promote.promote(REPO, SHA, tmp_path, "Notes\n", True)
    assert calls == ["target", "upload", "target", "publish"]


def test_older_run_must_be_pinned_to_its_tag(monkeypatch):
    head = "b" * 40
    monkeypatch.setenv("GITHUB_SHA", head)
    refs = []
    responses = {
        "git/ref/heads/master": {"object": {"sha": head}},
        "git/matching-refs/tags/" + release.TAG: refs,
        "commits/tags/" + release.TAG: {"sha": head},
    }
    monkeypatch.setattr(promote, "api", lambda repo, route: responses[route])
    with pytest.raises(ValueError, match="untagged"):
        promote.check_target(REPO, SHA)
    refs.append({"ref": "refs/tags/" + release.TAG})
    with pytest.raises(ValueError, match="different commit"):
        promote.check_target(REPO, SHA)


@pytest.mark.parametrize(
    "change, allowed",
    [
        ("docs/desktop.md", True),
        ("packaging/promote.py", True),
        ("packaging/build.py", False),
        ("packaging/requirements-build.txt", False),
        ("packaging/release.py", False),
        ("lbgpsdo_gui.py", False),
        ("docs/desktop.md\0lbgpsdo.py", False),
        ("tests/test_promote.py\0tests/other.py", False),
        ("docs/releases/v9.9.9.md", False),
    ],
)
def test_only_delivery_changes_can_reuse_packages(monkeypatch, change, allowed):
    monkeypatch.setattr(ci_reuse, "git", lambda *args: change + "\0")
    monkeypatch.setattr(ci_reuse.subprocess, "run", lambda *a, **kw: ci_reuse.subprocess.CompletedProcess(a, 0))
    assert ci_reuse.eligible(SHA, SHA) == allowed


def test_reuse_compares_native_build_recipe():
    def workflow(**changes):
        build = {"runs-on": "macos-26", "steps": ["build", "smoke-test"], **changes}
        return {"jobs": {"build": build}}

    before = ci_reuse.recipe(workflow())
    assert before == ci_reuse.recipe(workflow(needs="packages", **{"if": "verify"}))
    assert before != ci_reuse.recipe(workflow(**{"runs-on": "macos-26-intel"}))
    assert before != ci_reuse.recipe(workflow(steps=["build"]))
    assert before != ci_reuse.recipe(workflow() | {"env": {"CHANGED": "1"}})


@pytest.mark.parametrize("outcome", ["verified", "wrong_sha", "bad_digest", "missing"])
def test_only_verified_source_enables_ci_reuse(tmp_path, monkeypatch, outcome):
    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    monkeypatch.setattr(ci_reuse, "git", lambda *args: SHA)
    monkeypatch.setattr(ci_reuse, "eligible", lambda *args: True)
    runs = [] if outcome == "missing" else [{"id": RUN_ID}]
    monkeypatch.setattr(promote, "api", lambda *args: {"workflow_runs": runs})
    monkeypatch.setattr(promote, "source_commit", lambda *args: "c" * 40 if outcome == "wrong_sha" else SHA)

    def prepare(repo, run_id, sha, folder):
        assert (repo, run_id, sha) == (REPO, RUN_ID, SHA)
        if outcome == "bad_digest":
            raise ValueError("digest mismatch")

    monkeypatch.setattr(promote, "prepare_archives", prepare)
    if outcome in ("wrong_sha", "bad_digest"):
        with pytest.raises(ValueError):
            ci_reuse.verify(REPO, SHA)
        assert not outputs.exists()
    else:
        ci_reuse.verify(REPO, SHA)
        if outcome == "verified":
            assert outputs.read_text() == "verified=true\n"
        else:
            assert not outputs.exists()
