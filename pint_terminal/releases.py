"""Select a newer stable PiNT Terminal package from GitHub Releases."""

from dataclasses import dataclass
import json
import re
import sys

from PySide6.QtCore import QSysInfo

from . import __version__


_REPOSITORY = "ReeceRRG12/PiNT-Terminal"
RELEASES_API = f"https://api.github.com/repos/{_REPOSITORY}/releases/latest"
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    filename: str
    sha256: str
    url: str
    platform_label: str
    size: int


def _target() -> tuple[str, str]:
    # Match the running build, including Windows x64 under ARM emulation.
    cpu = QSysInfo.buildCpuArchitecture()
    if sys.platform == "darwin" and cpu == "arm64":
        return "macOS-arm64.dmg", "macOS · Apple Silicon"
    if sys.platform == "win32" and cpu == "x86_64":
        return "Windows-x64.exe", "Windows · x64"
    raise ValueError("There is no PiNT Terminal download for this operating system and CPU.")


def parse_release(payload: bytes, installed: str = __version__) -> Release | None:
    """Return None for a draft, pre-release or version already covered locally."""
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Could not read the GitHub release details.") from exc
    if (not isinstance(data, dict) or not isinstance(data.get("tag_name"), str)
            or not isinstance(data.get("draft"), bool) or not isinstance(data.get("prerelease"), bool)):
        raise ValueError("GitHub returned incomplete release details.")
    tag = data["tag_name"]
    version = tag.removeprefix("v")
    if data["draft"] or data["prerelease"] or not tag.startswith("v") or not _VERSION.fullmatch(version):
        return None
    if len(version) > 64 or not _VERSION.fullmatch(installed):
        raise ValueError("Could not compare PiNT Terminal versions.")
    if tuple(map(int, version.split("."))) <= tuple(map(int, installed.split("."))):
        return None

    suffix, label = _target()
    filename = f"PiNT-Terminal-{version}-{suffix}"
    url = f"https://github.com/{_REPOSITORY}/releases/download/{tag}/{filename}"
    assets = data.get("assets")
    if not isinstance(assets, list) or not all(isinstance(asset, dict) for asset in assets):
        raise ValueError("GitHub returned an invalid download list.")
    matches = [asset for asset in assets if asset.get("name") == filename]
    if len(matches) != 1 or matches[0].get("state") != "uploaded":
        raise ValueError(f"Could not identify a complete download for {label}.")
    asset = matches[0]
    if asset.get("browser_download_url") != url:
        raise ValueError("The download address does not match the PiNT Terminal release.")
    size = asset.get("size")
    digest = asset.get("digest")
    if type(size) is not int or not 0 < size < 2**31:
        raise ValueError("The release has an invalid download size.")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest):
        raise ValueError("The release has no valid SHA-256 checksum.")
    notes = data.get("body")
    if notes is not None and not isinstance(notes, str):
        raise ValueError("Could not read the release notes.")
    return Release(version, notes or "No release notes provided.", filename, digest[7:].lower(), url, label, size)
