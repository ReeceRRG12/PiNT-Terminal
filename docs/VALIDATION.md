# PiNT Terminal validation and reporting

## Validation matrix for 0.8.4

Every row covers version 0.8.4. The hosted runs and the installed app are from the release commit, [faee679](https://github.com/ReeceRRG12/PiNT-Terminal/commit/faee67956c41cbcaf9af6d407e0304ed695436cc). The others ran on the code in commit [23495b2](https://github.com/ReeceRRG12/PiNT-Terminal/commit/23495b20dde33f44bbbe0423a26470cedd7f09e1), which has the same app code, tests and package files. Dates are in UTC. The [release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.4) record the final package checks. Test links describe what was exercised.

| Test date | Platform and device | Protocol or scope | Status | Result and evidence |
| --- | --- | --- | --- | --- |
| 2026-12-31 | macOS 27.3, Apple Silicon | Offscreen Qt and local DMG | synthetic/offline | 837 tests and 64 subtests passed, two Windows skips. The session, layout, geometry, terminal and deletion checks passed at simulated 125%. The copied app opened five demo pages. [Acceptance notes](PLATFORM_ACCEPTANCE.md#084-regression-checks) |
| 2026-12-31 | macOS 27.3, Apple Silicon, on screen | Source run with sample recordings, no connection | synthetic/offline | The new tests for deleting recordings and exporting without them passed in a real Mac window. [Deletion tests](../tests/test_recording_deletion.py) |
| 2026-12-31 | macOS 27.3, Apple Silicon, sample workspaces | Interrupted deletion, low disk space, older version | synthetic/offline | Stopped at 18 points, the workspace always opened with other recordings intact. Deleting worked with 6 MB of disk space free and stopped safely with 3 MB or less. Version 0.7.6 opened the workspace afterwards. |
| 2026-12-31 | macOS 27.3, Apple Silicon, loopback servers | SSH, SFTP and Telnet | synthetic/offline | OpenSSH, including servers limited to older algorithms, a paused SSH agent, another SSH library and 300 Telnet logouts passed. |
| 2026-12-31 | macOS 26.7.3, Apple Silicon, hosted runner | Source suite with test fixtures | synthetic/offline | 837 tests and 64 subtests passed, two Windows skips. [Mac run](https://github.com/ReeceRRG12/PiNT-Terminal/actions/runs/52944739350) |
| 2026-12-31 | Windows Server 2025 x64, hosted runner | Source suite with test fixtures | synthetic/offline | 828 tests and 64 subtests passed, 11 skipped. [Windows run](https://github.com/ReeceRRG12/PiNT-Terminal/actions/runs/52944737899) |
| 2026-12-31 | Windows Server 2025 x64, hosted runner | Standalone EXE and native forms | hosted package test | Five isolated demo pages opened in the EXE. Native forms and the paste, delete and export questions passed at 125% scaling. Deleting 48 MB took 2.3 seconds and the recordings file got smaller. [Package checks](../scripts/verify_windows_release.py) |
| 2026-12-31 | Mac and Windows, simulated peers | SSH, Telnet, serial | synthetic/offline | SSH and Telnet each retained 160 numbered lines in one encrypted recording through split, pop-out, resize and dock. Detached serial reconnect did not replay input. [Session tests](../tests/test_session_moves.py) |
| 2026-12-31 | Mac and Windows, local test servers | SSH, Telnet, FTP, SFTP, TFTP | synthetic/offline | Checked [host keys and negotiation](../tests/test_transport.py), [file round trips](../tests/test_transfers.py) and [read-only TFTP](../tests/test_tftp.py). |
| 2026-12-31 | Mac and Windows, sample workspaces | SSH and Telnet handoff, layouts | synthetic/offline | [Desktop requests](../tests/test_desktop_open.py) required confirmation. [Restored layouts](../tests/test_session_layout.py) opened disconnected. |
| 2026-12-31 | macOS 27.3, Apple Silicon, the maintainer's own Mac | Installed app, downloaded from the website | physical user-confirmed | Replaced 0.7.6 and opened the existing workspace, with its devices, logins and recordings all there. The installed app matches the published one. Deleting a recording, **Lock & close**, a saved layout, moving a window between displays and opening a switch from the installed PiNT Desktop 2.1.2 worked. [Checks 08 to 11, 16, 18 and 19](#field-evidence-needed) |
| 2026-12-31 | macOS 27.3, Apple Silicon, one Ruckus switch and one HP switch | SSH, two sessions in a split view | physical user-confirmed | Approving a new host key, saved logins, long output, copy and paste, the question before pasting several lines, idle sessions, **Reconnect**, the split view, pop-out and docking worked in the installed app. [Checks 01, 04 to 07 and 17](#field-evidence-needed) |
| Pending | Mac and Windows, physical devices | SSH from Windows, Telnet, serial, FTP, SFTP, TFTP | expected/untested | Not tried on real equipment with this version. [Field checklist](FIELD_TEST_CHECKLIST.md), checks 01 to 04, 12 to 14 and 17 |
| Pending | Mac and Windows, user desktops | Keyboard, clipboard, displays, slow disks, packaged Desktop handoff | expected/untested | A large deletion on a slow or network disk remains open, as do physical displays and the installed app pair on Windows. macOS 15.4 is the declared minimum and remains untested. [Field checklist](FIELD_TEST_CHECKLIST.md), checks 05 to 11, 15, 16, 18 and 19. [Manual checks](PLATFORM_ACCEPTANCE.md#manual-acceptance-pending) |
| N/A | Both platforms | SSH MFA prompts, FTPS, TFTP uploads | unsupported | Outside the [current feature set](../README.md#current-limits). |

## Field evidence needed

These **physical user-confirmed** results are for 0.8.4 on the maintainer's Mac, using the installed app on macOS 27.3. Checks that are not listed have not been tried with this version, and nothing has been tried on an ordinary Windows PC.

| Check | Worked | Still open |
| --- | --- | --- |
| 01 SSH | Saved logins and long output on a Ruckus switch and an HP switch. PiNT asked before trusting the HP switch's new key, and used the key already saved for the Ruckus switch | A changed key and a refused login |
| 04 Network reconnect | Leaving sessions idle, and **Reconnect** after another login made a switch end the session | A lost network, and whether **Disconnect** stops retries |
| 05 Split A and B | Both switches side by side | Nothing |
| 06 Keyboard and clipboard | Copy and paste, one line at a time | Shortcuts and **Find** with two sessions |
| 07 Pop out and dock | Popping a session out and docking it again | One continuous recording |
| 08 Physical displays | Moving a window between a display at 2x scaling and one at 1x. When a display was unplugged, a separate window moved to another one and kept working | Nothing |
| 09 Saved layout | Tabs came back disconnected after locking and unlocking | Separate windows, and a missing monitor |
| 10 Quit and lock | **Lock & close**, then unlocking the workspace again. Choosing **No** kept the session running | Nothing |
| 11 PiNT Desktop handoff | With Desktop 2.1.2 and SSH, **Cancel** opened no session and **Connect** opened the switch | Telnet, and a request while Terminal is closed or locked |
| 16 Installed app | Downloaded, installed and opened | Menus |
| 17 Paste several lines | PiNT asked before sending three lines. **Cancel** sent nothing and **Paste** sent all three | Nothing |
| 18 Delete recordings | Deleting one recording | Large recordings, and external or network disks |
| 19 Update | From 0.7.6, keeping devices, logins and recordings | A saved layout, which needs an update from 0.8.0 or later |

SSH from a Mac to a Cisco switch and a Ruckus switch was confirmed in 0.8.3. Keep earlier results against the version actually tested. A failed test is useful evidence too.

Use the [field test checklist](FIELD_TEST_CHECKLIST.md) to identify what you tried. Copy the [results template](FIELD_TEST_CHECKLIST.md#results-template) to record the setup, expected and observed behaviour, and a sanitised source reference. Mark missing details as unknown.

- Which connections, reconnects or transfers were tried? For serial, include the adapter, driver, baud and flow control. Was the port reassigned after unplugging?
- Which keyboard layout, clipboard operation and display scales were used? Did focus and input stay with the intended session after moving it?
- For an installed Desktop handoff, which versions were paired and what happened on confirmation or cancellation?

## Release evidence and gaps

- **Integrity.** Release checks compare both installers with `SHA256SUMS.txt` and GitHub's digests before and after publishing. The [updater](../pint_terminal/releases.py) checks GitHub asset metadata and [verifies the download](../pint_terminal/update_storage.py). These checks establish file integrity. Publisher identity remains unverified. The Mac app is ad hoc signed and unnotarised. The Windows EXE is unsigned.
- **Rebuilding.** Release checks compare 147 Mac and 185 Windows inputs with the commit. Byte-identical rebuilds remain unproven. The [Windows workflow](../.github/workflows/release-windows.yml) retains evidence for 14 days. Some Mac build steps exist only locally. First, document those steps and retain a sanitised receipt per package with commit, platform, toolchain, run reference, input hashes, test skips, signing status and final digest.
- **Dependencies.** [Mac](../requirements-verified-macos.txt) and [Windows](../requirements-verified-windows.txt) versions are pinned without distribution hashes. The [component inventory](../third_party/components.json) and [notices](../third_party/README.md) include upstream material. The [cryptography SBOM](../third_party/sbom/cryptography/) covers one dependency. Next, reconcile a whole-app software bill of materials with each packaged file set.
- **Disclosure.** Private reporting is enabled. The [security policy](../SECURITY.md) and README link to the [private form](https://github.com/ReeceRRG12/PiNT-Terminal/security/advisories/new).

## Diagnostic and export conventions

Use these conventions for a separate, sanitised support summary. Keep existing transcript and workspace formats unchanged.

| Observed in 0.8.4 | Recommended reporting |
| --- | --- |
| [Search and recordings](../pint_terminal/app.py) use Device and Host. Started and Modified display local seconds without a visible offset. [Recording events](../pint_terminal/recordings.py) store UTC milliseconds. | Use Device consistently. Include app version, OS, protocol, source and ISO 8601 time with UTC offset. Distinguish the local event clock from remote file time. Leave unknown times unknown. |
| [Remote listings](../pint_terminal/transfers.py) can turn missing sizes into 0 B. [Queue progress](../pint_terminal/transfer_queue.py) shows completion even without a known total. Length checks need a positive size. | Reserve 0 B for known empty files. Use Unknown otherwise. Give sizes in B, KiB or MiB. Report measured rates only, with direction, interval and B/s or bit/s. Serial baud is a line setting. |
| [TFTP](../pint_terminal/tftp.py) logs filenames and peer addresses without timestamps. Sent follows the final acknowledgement. [Telnet](../pint_terminal/transport.py) can infer session end from timing. | Separate observations, inferences and unknowns. An acknowledgement cannot establish installation. A closed connection alone cannot establish deliberate logout. |
| [Raw transcript export](../README.md#data-and-security-model) is unencrypted UTF-8 text. Echoed secrets and control sequences can survive. It lacks app version and per-chunk times. A recording can miss data at the very end without detecting the loss. | Use a minimal synthetic example. Omit client names, addresses, paths, credentials, keys, workspace files, recordings and raw captures, even in private reports. |

The first proposed UI change is to distinguish unknown sizes from zero in remote listings. Check missing, zero and positive sizes for FTP and SFTP while preserving transfer safeguards and export formats. This needs separate approval.
