# PiNT Terminal validation and reporting

## Validation matrix for 0.8.4

Every row covers version 0.8.4. The checks ran on the code in commit [23495b2](https://github.com/ReeceRRG12/PiNT-Terminal/commit/23495b20dde33f44bbbe0423a26470cedd7f09e1), which has the same app code, tests and package files as the release. Dates are in UTC. The [release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.4) record the final package checks. Test links describe what was exercised.

| Test date | Platform and device | Protocol or scope | Status | Result and evidence |
| --- | --- | --- | --- | --- |
| 2026-12-31 | macOS 27.3, Apple Silicon | Offscreen Qt and local DMG | synthetic/offline | 837 tests and 64 subtests passed, two Windows skips. The session, layout, geometry, terminal and deletion checks passed at simulated 125%. The copied app opened five demo pages. [Acceptance notes](PLATFORM_ACCEPTANCE.md#084-regression-checks) |
| 2026-12-31 | macOS 27.3, Apple Silicon, on screen | Source run with sample recordings, no connection | synthetic/offline | The new tests for deleting recordings and exporting without them passed in a real Mac window. [Deletion tests](../tests/test_recording_deletion.py) |
| 2026-12-31 | macOS 27.3, Apple Silicon, sample workspaces | Interrupted deletion, low disk space, older version | synthetic/offline | Stopped at 18 points, the workspace always opened with other recordings intact. Deleting worked with 6 MB of disk space free and stopped safely with 3 MB or less. Version 0.7.6 opened the workspace afterwards. |
| 2026-12-31 | macOS 27.3, Apple Silicon, loopback servers | SSH, SFTP and Telnet | synthetic/offline | OpenSSH, including servers limited to older algorithms, a paused SSH agent, another SSH library and 300 Telnet logouts passed. |
| 2026-12-31 | Windows Server 2025 x64, hosted runner | Source suite with test fixtures | synthetic/offline | 828 tests and 64 subtests passed, 11 skipped. [Windows run](https://github.com/ReeceRRG12/PiNT-Terminal/actions/runs/52942669501) |
| 2026-12-31 | Windows Server 2025 x64, hosted runner | Standalone EXE and native forms | hosted package test | Five isolated demo pages opened in the EXE. Native forms and the paste, delete and export questions passed at 125% scaling. Deleting 48 MB took 1.4 seconds and the recordings file got smaller. [Package checks](../scripts/verify_windows_release.py) |
| 2026-12-31 | Mac and Windows, simulated peers | SSH, Telnet, serial | synthetic/offline | SSH and Telnet each retained 160 numbered lines in one encrypted recording through split, pop-out, resize and dock. Detached serial reconnect did not replay input. [Session tests](../tests/test_session_moves.py) |
| 2026-12-31 | Mac and Windows, local test servers | SSH, Telnet, FTP, SFTP, TFTP | synthetic/offline | Checked [host keys and negotiation](../tests/test_transport.py), [file round trips](../tests/test_transfers.py) and [read-only TFTP](../tests/test_tftp.py). |
| 2026-12-31 | Mac and Windows, sample workspaces | SSH and Telnet handoff, layouts | synthetic/offline | [Desktop requests](../tests/test_desktop_open.py) required confirmation. [Restored layouts](../tests/test_session_layout.py) opened disconnected. |
| Pending | Mac and Windows, physical devices | SSH, Telnet, serial, FTP, SFTP, TFTP | expected/untested | No real equipment has been tried with this version. [Field checklist](FIELD_TEST_CHECKLIST.md) |
| Pending | Mac and Windows, user desktops | Keyboard, clipboard, displays, slow disks, packaged Desktop handoff | expected/untested | Mixed scaling, unplugging, a large deletion on a slow or network disk and the installed app pair remain open. macOS 15.4 is the declared minimum and remains untested. [Manual checks](PLATFORM_ACCEPTANCE.md#manual-acceptance-pending) |
| N/A | Both platforms | SSH MFA prompts, FTPS, TFTP uploads | unsupported | Outside the [current feature set](../README.md#current-limits). |

## Field evidence needed

No **physical user-confirmed** result is recorded for 0.8.4. SSH from a Mac to a Cisco switch and a Ruckus switch was confirmed in 0.8.3. Keep earlier results against the version actually tested. A failed test is useful evidence too.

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
