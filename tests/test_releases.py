"""Offline checks against the PiNT GitHub Releases asset convention."""

import json
from pathlib import Path
import tomllib
from types import SimpleNamespace

import pytest

from pint_terminal import __version__, releases


MAC = "PiNT-Terminal-0.10.0-macOS-arm64.dmg"
WINDOWS = "PiNT-Terminal-0.10.0-Windows-x64.exe"
BASE = "https://github.com/ReeceRRG12/PiNT-Terminal/releases/download/v0.10.0/"


def test_source_and_packaged_notices_use_the_application_version():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == __version__
    notices = (root / "third_party/README.md").read_text(encoding="utf-8")
    assert f"PiNT Terminal {__version__} includes" in notices


@pytest.fixture
def details():
    return {
        "draft": False, "prerelease": False, "tag_name": "v0.10.0",
        "body": "## Connections\n\n<em>Changes</em>",
        "assets": [
            {"name": name, "browser_download_url": BASE + name, "state": "uploaded",
             "size": 100 + i, "digest": "sha256:" + f"{i:02X}" * 32}
            for i, name in enumerate((MAC, WINDOWS, "SHA256SUMS.txt"), start=10)
        ],
    }


def simulate(monkeypatch, system, cpu):
    monkeypatch.setattr(releases, "sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(releases, "QSysInfo", SimpleNamespace(buildCpuArchitecture=lambda: cpu))


@pytest.mark.parametrize("system,cpu,name,label,index", [
    ("darwin", "arm64", MAC, "macOS · Apple Silicon", 10),
    ("win32", "x86_64", WINDOWS, "Windows · x64", 11),
])
def test_release_matches_running_build_and_compares_numerically(monkeypatch, details, system, cpu, name, label, index):
    simulate(monkeypatch, system, cpu)
    assert releases.RELEASES_API == "https://api.github.com/repos/ReeceRRG12/PiNT-Terminal/releases/latest"
    result = releases.parse_release(json.dumps(details).encode(), "0.9.99")
    assert result == releases.Release("0.10.0", details["body"], name, f"{index:02x}" * 32,
                                      BASE + name, label, 100 + index)
    details["body"] = None
    assert releases.parse_release(json.dumps(details).encode(), "0.9.99").notes == "No release notes provided."


@pytest.mark.parametrize("system,cpu", [("darwin", "x86_64"), ("win32", "arm64"), ("linux", "x86_64")])
def test_unsupported_targets_never_guess(monkeypatch, details, system, cpu):
    simulate(monkeypatch, system, cpu)
    with pytest.raises(ValueError, match="CPU"):
        releases.parse_release(json.dumps(details).encode(), "0.9.0")


def test_installed_version_and_older_releases_are_skipped(details):
    payload = json.dumps(details).encode()
    for version in ("0.10.0", "0.10.1", "1.0.0"):
        assert releases.parse_release(payload, version) is None
    details["tag_name"] = f"v{__version__}"
    assert releases.parse_release(json.dumps(details).encode()) is None


@pytest.mark.parametrize("change", [
    {"draft": True}, {"prerelease": True}, {"tag_name": "v0.10.0-beta.1"},
    {"tag_name": "v0.10.0rc1"}, {"tag_name": "v0.10.0+build"}, {"tag_name": "v0.10"},
    {"tag_name": "v0.010.0"}, {"tag_name": "0.10.0"}, {"tag_name": "v0.10.0\n"},
])
def test_only_stable_tags_are_eligible(details, change):
    assert releases.parse_release(json.dumps(details | change).encode(), "0.9.0") is None


@pytest.mark.parametrize("payload", [b"not JSON", b"[]", b"{}", b"[" * 2000])
def test_malformed_response(payload):
    with pytest.raises(ValueError, match="GitHub"):
        releases.parse_release(payload)


@pytest.mark.parametrize("change", [
    {"prerelease": 0}, {"draft": "false"}, {"tag_name": None}, {"body": []},
    {"assets": []}, {"assets": None}, {"assets": [None]},
])
def test_incomplete_or_malformed_release(monkeypatch, details, change):
    simulate(monkeypatch, "darwin", "arm64")
    with pytest.raises(ValueError):
        releases.parse_release(json.dumps(details | change).encode(), "0.9.0")


@pytest.mark.parametrize("change", [
    {"name": "../" + MAC}, {"state": "starter"}, {"size": 0}, {"size": True}, {"size": 2**31},
    {"size": 110.5}, {"digest": None}, {"digest": "sha256:" + "g" * 64}, {"digest": "sha256:abc"},
    {"digest": "md5:" + "a" * 64}, {"browser_download_url": BASE + WINDOWS},
    {"browser_download_url": BASE.replace("https:", "http:") + MAC},
    {"browser_download_url": BASE.replace("ReeceRRG12", "other") + MAC},
    {"browser_download_url": BASE.replace("github.com", "github.com.example.org") + MAC},
])
def test_rejects_invalid_asset_even_with_other_downloads_present(monkeypatch, details, change):
    simulate(monkeypatch, "darwin", "arm64")
    details["assets"][0].update(change)
    with pytest.raises(ValueError):
        releases.parse_release(json.dumps(details).encode(), "0.9.0")


def test_rejects_duplicate_assets(monkeypatch, details):
    simulate(monkeypatch, "win32", "x86_64")
    details["assets"].append(details["assets"][1])
    with pytest.raises(ValueError, match="Windows"):
        releases.parse_release(json.dumps(details).encode(), "0.9.0")
