"""Offline pilot checks. No Keychain access, Apple calls or real signing."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import plistlib
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import macos_pilot as pilot
from pint_terminal import releases as updater


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(pilot, "run"))
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.conf = dict.fromkeys(pilot.KEYS, "fixture")

    def test_workflow(self):
        workflow = Path(".github/workflows/macos-signing-pilot.yml").read_text()
        self.assertEqual(workflow.split("on:\n", 1)[1].splitlines()[0], "  workflow_dispatch:")
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("inputs.release_sha == github.sha", workflow)
        self.assertNotIn("write", workflow)
        build, sign = workflow.split("\n  sign:")
        self.assertNotIn("secrets.", build)
        self.assertIn("python -B scripts/check_macos_candidate.py\n", build)
        self.assertNotIn("--pilot", build)
        self.assertIn("environment: macos-signing-pilot", sign)
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", sign)), set(pilot.KEYS))
        for action in re.findall(r"uses: (\S+)", workflow):
            self.assertRegex(action, r"^actions/[\w-]+@[a-f0-9]{40}$")

        self.assertIn("needs: build", sign)
        for job in (build, sign):
            self.assertIn("github.run_attempt == '1'", job)
            self.assertIn("name: unsigned-candidate-arm64", job)
            self.assertIn("runs-on: macos-15", job)
        self.assertIn("path: private-pilot.dmg", sign)
        self.assertNotIn("gh release", workflow)

    def test_codesign_diagnostics_never_echo_raw_values(self):
        for message, reason in ((b"unable to build chain to self-signed root", "certificate chain"),
                                (b"errSecInternalComponent", "internal security error"),
                                (b"unrecognized response", "unknown")):
            args = ("codesign", "--sign", "private", "/private/path.so")
            self.assertEqual(pilot.codesign_failure(args, b"private " + message),
                             f"codesign sign failed for extension ({reason})")

    def test_interrupted_import_deletes_keychain_and_export(self):
        def fail(*args):
            if args[1] == "list-keychains":
                return '"/original chain"'
            if args[1] == "create-keychain":
                args[-1].touch()
            elif args[1] == "import":
                raise SystemExit("fixture")

        self.run.side_effect = fail
        self.conf[pilot.KEYS[0]] = "YWJj"
        with self.assertRaises(SystemExit), pilot.identity(self.work, self.conf):
            self.fail()
        changes = [c.args[5:] for c in self.run.call_args_list
                   if c.args[1] == "list-keychains" and "-s" in c.args]
        self.assertEqual(changes, [(self.work / "pilot.keychain-db", "/original chain"),
                                   ("/original chain",)])
        self.assertEqual(self.run.call_args.args[1], "delete-keychain")
        self.assertFalse((self.work / "import.p12").exists())

    def test_notary_must_accept(self):
        for status in ("Invalid", "In Progress", "Rejected", None):
            self.run.return_value = json.dumps(dict(id="example", status=status))
            with self.assertRaises(SystemExit):
                pilot.notarize("a.zip", "a.app", self.conf)
        self.assertTrue(all(c.args[1] == "notarytool" for c in self.run.call_args_list))

    def test_reject_missing_runtime_team_or_timestamp(self):
        lines = ["Authority=Developer ID Application: Fixture", "TeamIdentifier=fixture",
                 "Timestamp=fixture", "flags=0x10000(runtime)"]
        for missing in lines:
            self.run.return_value = "\n".join(x for x in lines if x != missing)
            with self.assertRaises(SystemExit):
                pilot.verify("path", "fixture")

    def test_packaging_order_and_updater(self):
        def respond(*args, **kwargs):
            if args[1:3] == ("notarytool", "submit"):
                return json.dumps(dict(id="fixture", status="Accepted"))
            if args[1] == "isencrypted":
                return plistlib.dumps({"encrypted": True, "passphrase-count": 1}).decode()
            return ""

        self.run.side_effect = respond
        self.enterContext(patch("builtins.print"))
        for name in ("verify", "check_app"):
            self.enterContext(patch.object(pilot, name))
        self.enterContext(patch.object(pilot, "identity", return_value=nullcontext(())))
        self.enterContext(patch.object(os, "readlink", return_value="/Applications"))
        self.enterContext(patch.object(Path, "read_bytes", return_value=b"fixture"))
        self.enterContext(patch.object(Path, "symlink_to"))
        self.enterContext(patch.object(os, "ST_RDONLY", 1, create=True))
        self.enterContext(patch.object(os, "statvfs", create=True)).return_value.f_flag = 1
        version = updater.__version__
        with patch.dict(os.environ, GITHUB_SHA="fixture"):
            pilot.package(self.work, self.conf, version, [pilot.APP])
        calls = [c.args for c in self.run.call_args_list]
        dmg = self.work / "assets" / f"PiNT-Terminal-{version}-macOS-arm64.dmg"
        positions = [next(i for i, c in enumerate(calls) if c[0] == cmd and c[-1] == path)
                     for cmd, path in (("ditto", self.work / "submission.zip"),
                                       ("xcrun", pilot.APP), ("hdiutil", dmg),
                                       ("codesign", dmg), ("xcrun", dmg),
                                       ("hdiutil", Path("private-pilot.dmg")))]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual([c[3] for c in calls if c[1:3] == ("notarytool", "submit")],
                         [self.work / "submission.zip", dmg])
        url = f"https://github.com/ReeceRRG12/PiNT-Terminal/releases/download/v{version}/{dmg.name}"
        asset = dict(name=dmg.name, state="uploaded", size=1048576,
                     digest="sha256:" + "1" * 64, browser_download_url=url)
        payload = json.dumps(dict(draft=False, prerelease=False, tag_name="v" + version,
                                  assets=[asset])).encode()
        self.enterContext(patch.object(updater, "sys")).platform = "darwin"
        self.enterContext(patch.object(updater, "QSysInfo")).buildCpuArchitecture.return_value = "arm64"
        self.assertIsNone(updater.parse_release(payload))
        self.assertEqual(updater.parse_release(payload, "0.0.1").url, url)
