"""Build a Windows release with the pinned runtime and synthetic acceptance checks."""
from pathlib import Path
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import sqlite3
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import tomllib


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "artifacts/windows-release"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_logged(args, name, *, env=None, timeout=900):
    path = EVIDENCE / name
    with path.open("w", encoding="utf-8") as stream:
        result = subprocess.run(args, cwd=ROOT, env=env, stdout=stream,
                                stderr=subprocess.STDOUT, timeout=timeout)
    print(path.read_text(encoding="utf-8", errors="replace")[-8000:], flush=True)
    result.check_returncode()


def check_runtime():
    from PySide6.QtCore import qVersion
    assert sys.platform == "win32" and struct.calcsize("P") == 8
    assert sys.version_info[:3] == (3, 14, 8), sys.version
    installed = {}
    for line in (ROOT / "requirements-verified-windows.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name, expected = line.split("==")
            installed[name] = importlib.metadata.version(name)
            assert installed[name] == expected, (name, installed[name], expected)
    components = json.loads((ROOT / "third_party/components.json").read_text())
    expected_native = {item["name"]: item["version"] for item in components if "Windows" in item["platforms"]}
    assert platform.python_version() == expected_native["CPython"]
    assert qVersion() == expected_native["Qt runtime"]
    assert ssl.OPENSSL_VERSION.split()[1] == expected_native["OpenSSL"], ssl.OPENSSL_VERSION
    assert sqlite3.sqlite_version == expected_native["SQLite"], sqlite3.sqlite_version
    return {"python": platform.python_version(), "openssl": ssl.OPENSSL_VERSION,
            "sqlite": sqlite3.sqlite_version, "qt": qVersion(), "packages": installed}


def source_manifest():
    paths = [ROOT / name for name in ("run.py", "pyproject.toml", "PiNT Terminal Windows.spec",
             "requirements-verified-windows.txt", ".github/workflows/release-windows.yml")]
    paths += [Path(__file__).resolve()]
    paths += list((ROOT / "pint_terminal").glob("*.py"))
    paths += list((ROOT / "pint_terminal/assets").glob("*"))
    paths += [path for path in (ROOT / "third_party").rglob("*") if path.is_file()]
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in sorted(paths) if path.is_file()}


def native_ui():
    import asyncssh
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox
    from pint_terminal.app import MainWindow
    from pint_terminal.dialogs import GroupDialog, HostDialog
    from pint_terminal.models import Group, Host
    from pint_terminal.theme import apply_theme
    from pint_terminal.transport import _HostKeyClient, trust_host_key
    from pint_terminal.vault import Workspace
    app = QApplication([])
    assert app.platformName() == "windows", app.platformName()
    app.setApplicationName("PiNT release validation")
    app.setWindowIcon(QIcon(str(ROOT / "pint_terminal/assets/pint-terminal.png")))
    assert not app.windowIcon().isNull()
    apply_theme(app)
    with tempfile.TemporaryDirectory(prefix="PiNT GUI café ") as folder:
        workspace = Workspace.create(Path(folder) / "Test vault.pint", "synthetic-ui-passphrase")
        group = Group("Windows lab", username="test-operator", password="synthetic-only")
        host = Host(name="Lab switch", address="lab-switch.example", group=group.name, password="custom-test-only")
        workspace.groups, workspace.hosts = [group], [host]
        workspace.save()
        for kind, dialog, password in [("group", GroupDialog(group=group), group.password),
                                       ("device", HostDialog(host=host, groups=[group]), host.password)]:
            dialog.show()
            app.processEvents()
            assert dialog.password.echoMode() == QLineEdit.Password
            assert dialog.grab().save(str(EVIDENCE / f"{kind}-masked.png"))
            dialog.password_toggle.click()
            app.processEvents()
            assert dialog.password.displayText() == password
            assert dialog.grab().save(str(EVIDENCE / f"{kind}-shown.png"))
            dialog.reject()
            assert dialog.password.echoMode() == QLineEdit.Password
        window = MainWindow(workspace, demo=True)
        window.show()
        old, new = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
        trust_host_key(host, window.known_hosts_path, old.export_public_key().decode())
        workspace.settings["known_hosts"] = window.known_hosts_path.read_text()
        workspace.save()
        verifier = _HostKeyClient(window.known_hosts_path)
        verifier.validate_host_public_key(host.address, "192.0.2.10", 22, new)
        change = verifier.problem
        errors, captured = [], []
        def cancel_prompt():
            prompt = app.activeModalWidget()
            try:
                assert isinstance(prompt, QMessageBox)
                assert prompt.defaultButton() == prompt.button(QMessageBox.Cancel)
                assert change.fingerprint in prompt.text()
                assert prompt.grab().save(str(EVIDENCE / "changed-key.png"))
                captured.append(True)
            except Exception as exc:
                errors.append(exc)
            finally:
                if prompt:
                    prompt.reject()
        QTimer.singleShot(300, cancel_prompt)
        previous = window.known_hosts_path.read_bytes()
        assert not window.confirm_changed_key(host, change)
        assert not errors, errors
        assert captured and window.known_hosts_path.read_bytes() == previous
        window.close()
        app.processEvents()
    print("Native Windows password controls and changed-key prompt passed at 125% scaling", flush=True)


def verify_executable(exe):
    import _sqlite3
    import _ssl
    import pefile
    from PyInstaller.archive.readers import CArchiveReader
    from PyInstaller.utils.win32.versioninfo import read_version_info_from_executable
    packed = CArchiveReader(str(exe))
    members = {name.replace("\\", "/"): name for name in packed.toc}
    for relative in ("third_party/README.md", "pint_terminal/assets/pint-terminal.png",
                     "pint_terminal/assets/pint-terminal.ico", "pint_terminal/assets/pint-terminal.icns"):
        assert packed.extract(members[relative]) == (ROOT / relative).read_bytes(), relative
    assert f"PiNT Terminal {VERSION} includes" in (ROOT / "third_party/README.md").read_text()
    # The inspected runtime libraries must be the ones actually shipped.
    runtime_files = [Path(_ssl.__file__), Path(_sqlite3.__file__), Path(sys.base_prefix) / "python314.dll"]
    runtime_files += [path for path in (Path(sys.base_prefix) / "DLLs").glob("*.dll")
                     if path.name.lower().startswith(("libssl", "libcrypto", "sqlite3"))]
    assert any(path.name.lower() == "sqlite3.dll" for path in runtime_files)
    assert any(path.name.lower().startswith("libssl") for path in runtime_files)
    for source in runtime_files:
        matches = [name for name in members if Path(name).name.casefold() == source.name.casefold()]
        assert len(matches) == 1, (source.name, matches)
        assert packed.extract(members[matches[0]]) == source.read_bytes(), source.name
    pe = pefile.PE(str(exe))
    try:
        assert pe.FILE_HEADER.Machine == 0x8664
        assert pe.VS_FIXEDFILEINFO[0].FileVersionMS == (int(VERSION.split(".")[0]) << 16) + int(VERSION.split(".")[1])
        assert pe.VS_FIXEDFILEINFO[0].FileVersionLS == int(VERSION.split(".")[2]) << 16
        resources = {entry.id: entry for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
        assert 3 in resources and 14 in resources
        icon = (ROOT / "pint_terminal/assets/pint-terminal.ico").read_bytes()
        count = struct.unpack_from("<H", icon, 4)[0]
        expected_frames = []
        for index in range(count):
            length, offset = struct.unpack_from("<II", icon, 6 + 16 * index + 8)
            expected_frames.append(icon[offset:offset + length])
        frames = []
        for entry in resources[3].directory.entries:
            for language in entry.directory.entries:
                data = language.data.struct
                frames.append(pe.get_data(data.OffsetToData, data.Size))
        assert sorted(frames) == sorted(expected_frames)
    finally:
        pe.close()
    version = str(read_version_info_from_executable(str(exe)))
    assert VERSION in version
    return {"executable_machine": "AMD64", "icon_frames": count,
            "runtime_libraries": {path.name: digest(path) for path in runtime_files}, "version_resource": version}


def isolated_launch(exe):
    isolated = Path(tempfile.mkdtemp(prefix="PiNT standalone ", dir=EVIDENCE))
    try:
        standalone = isolated / exe.name
        shutil.copy2(exe, standalone)
        env = dict(os.environ)
        env.pop("QT_QPA_PLATFORM", None)
        env.pop("PYTHONPATH", None)
        for page in (0, 2):
            assert list(isolated.iterdir()) == [standalone]
            capture = EVIDENCE / f"onefile-page{page}.png"
            subprocess.run([str(standalone), "--demo", "--page", str(page), "--screenshot", str(capture)],
                           cwd=isolated, env=env, check=True, timeout=120)
            assert capture.is_file() and capture.stat().st_size > 1000
            assert list(isolated.iterdir()) == [standalone]
    finally:
        for attempt in range(30):
            try:
                shutil.rmtree(isolated)
                break
            except PermissionError:
                if attempt == 29:
                    raise
                time.sleep(1)


def main():
    os.chdir(ROOT)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ["--ui"]:
        native_ui()
        return
    runtime = check_runtime()
    before = source_manifest()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    (EVIDENCE / "inputs.json").write_text(json.dumps({"commit": commit, "runtime": runtime, "source_sha256": before}, indent=2))
    test_env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    run_logged([sys.executable, "-m", "pytest", "-v", "--durations=10", "-o", "faulthandler_timeout=60",
                "--junitxml=" + str(EVIDENCE / "tests.xml")], "tests.log", env=test_env)
    native_env = dict(os.environ, QT_SCALE_FACTOR="1.25")
    native_env.pop("QT_QPA_PLATFORM", None)
    run_logged([sys.executable, str(Path(__file__)), "--ui"], "native-ui.log", env=native_env, timeout=120)
    release = ROOT / "dist" / VERSION
    run_logged([sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "--workpath", "build/windows-release",
                "--distpath", str(release), "PiNT Terminal Windows.spec"], "build.log")
    exe = release / f"PiNT-Terminal-{VERSION}-Windows-x64.exe"
    checks = verify_executable(exe)
    isolated_launch(exe)
    assert source_manifest() == before, "Release inputs changed during verification"
    checksum = digest(exe)
    (EVIDENCE / "SHA256SUMS.txt").write_text(f"{checksum}  {exe.name}\n", encoding="utf-8")
    receipt = {"passed": True, "version": VERSION, "commit": commit, "os": platform.platform(),
               "machine": platform.machine(), "python": sys.version, "runtime": runtime,
               "bytes": exe.stat().st_size, "sha256": checksum, "source_sha256": before,
               "native_isolated_exe_pages": [0, 2], "native_scaled_forms": True, **checks}
    (EVIDENCE / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({key: receipt[key] for key in ("passed", "version", "commit", "bytes", "sha256")}), flush=True)


if __name__ == "__main__":
    main()
