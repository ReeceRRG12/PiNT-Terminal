"""Release checks on the credential-free builder only. Run from the checkout."""
import ctypes
import _decimal
import _lzma
import _zstd
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sqlite3
import ssl
import sys
import tomllib

from PyInstaller.archive.readers import CArchiveReader
from PySide6.QtCore import qVersion


def check(app, *, pilot=False):
    if not __debug__:
        raise RuntimeError("Release checks require normal Python")
    release = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    resources = app / "Contents/Resources"
    notices = resources / "third_party"
    assert f"PiNT Terminal {release} includes" in (notices / "README.md").read_text()
    assert platform.machine() == "arm64"
    native = {"OpenSSL": ssl.OPENSSL_VERSION.split()[1], "SQLite": sqlite3.sqlite_version,
              "mpdecimal": _decimal.__libmpdec_version__}
    for name, module, symbol in (("zstd", _zstd, "ZSTD_versionString"),
                                 ("liblzma (XZ Utils)", _lzma, "lzma_version_string")):
        try:
            fn = getattr(ctypes.CDLL(module.__file__), symbol)
            fn.restype = ctypes.c_char_p
            native[name] = fn().decode()
        except AttributeError:
            native[name] = "unverified"
    runtime = {"CPython": platform.python_version(), "Qt runtime": qVersion(),
               "PyInstaller bootloader and runtime hooks": version("PyInstaller")}
    for component in json.loads((notices / "components.json").read_text()):
        if "macOS" not in component["platforms"]:
            continue
        for path in component["notice_files"]:
            assert (notices / path).is_file(), path
        name = component["name"]
        if name in native and pilot and native[name] != component["version"]:
            print(f"::warning::Pilot only. Reconcile {name} ({native[name]}) before distribution.")
            continue
        actual = native.get(name) or runtime.get(name) or version(name)
        assert actual == component["version"], (name, actual, component["version"])

    archive = CArchiveReader(str(app / "Contents/MacOS/PiNT Terminal"))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    assert {"serial.tools.list_ports_osx", "serial.serialposix", "asyncssh"} <= set(pyz.toc)
    assert release in pyz.extract("pint_terminal").co_consts
    sources = {p.with_suffix("").as_posix().replace("/", ".").removesuffix(".__init__"): p
               for p in Path("pint_terminal").glob("*.py") if p.name != "__main__.py"}
    assert {m for m in pyz.toc if m.split(".")[0] == "pint_terminal"} == sources.keys()
    for name, path in sources.items():
        code = pyz.extract(name)
        assert code == compile(path.read_bytes(), code.co_filename, "exec", dont_inherit=True), name
    frameworks = app / "Contents/Frameworks"
    for item in ("QtNetwork.abi3.so", "QtSvg.abi3.so", "Qt/plugins/iconengines/libqsvgicon.dylib",
                 "Qt/plugins/tls/libqsecuretransportbackend.dylib", "Qt/plugins/imageformats/libqsvg.dylib"):
        assert (frameworks / "PySide6" / item).is_file(), item
    for item in ("QtPdf", "QtWebEngine", "QtVirtualKeyboard"):
        assert not list(frameworks.rglob(item + "*")), item


if __name__ == "__main__":
    check(Path("dist/PiNT Terminal.app"), pilot=sys.argv[1:] == ["--pilot"])
