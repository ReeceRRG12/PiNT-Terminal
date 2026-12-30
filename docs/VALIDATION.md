# PiNT Terminal validation and reporting

## Validation matrix for 0.8.1

Every row covers version 0.8.1, commit [6634a67](https://github.com/ReeceRRG12/PiNT-Terminal/commit/6634a67a7875e2f0b15663751893631bf4ba4945). Dates refer to the final release checks in UTC. The [release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.1) record the results. Test links describe what was exercised.

| Test date | Platform and device | Protocol or scope | Status | Result and evidence |
| --- | --- | --- | --- | --- |
| 2026-12-30 | macOS 27.3, Apple Silicon | Offscreen Qt and local DMG | synthetic/offline | 751 tests and 58 subtests passed, two Windows skips. All 28 scaled checks passed at simulated 125%. The copied app opened five demo pages. [Acceptance notes](PLATFORM_ACCEPTANCE.md#081-regression-checks) |
| 2026-12-30 | Windows Server 2025 x64, hosted runner | Source suite with test fixtures | synthetic/offline | 742 tests and 58 subtests passed, 11 skipped. [Windows run](https://github.com/ReeceRRG12/PiNT-Terminal/actions/runs/52696280601) |
| 2026-12-30 | Windows Server 2025 x64, hosted runner | Standalone EXE and native forms | hosted package test | Five isolated demo pages opened in the EXE. Native forms passed at 125% scaling. [Package checks](../scripts/verify_windows_release.py) |
| 2026-12-30 | Mac and Windows, simulated peers | SSH, Telnet, serial | synthetic/offline | SSH and Telnet each retained 160 numbered lines in one encrypted recording through split, pop-out, resize and dock. Detached serial reconnect did not replay input. [Session tests](../tests/test_session_moves.py) |
| 2026-12-30 | Mac and Windows, local test servers | SSH, Telnet, FTP, SFTP, TFTP | synthetic/offline | Checked [host keys and negotiation](../tests/test_transport.py), [file round trips](../tests/test_transfers.py) and [read-only TFTP](../tests/test_tftp.py). |
| 2026-12-30 | Mac and Windows, sample workspaces | SSH and Telnet handoff, layouts | synthetic/offline | [Desktop requests](../tests/test_desktop_open.py) required confirmation. [Restored layouts](../tests/test_session_layout.py) opened disconnected. |
| Pending | Mac and Windows, physical devices | SSH, Telnet, serial, FTP, SFTP, TFTP | expected/untested | No model, firmware or USB adapter confirmed for this version. [Field checklist](FIELD_TEST_CHECKLIST.md) |
| Pending | Mac and Windows, user desktops | Keyboard, clipboard, displays, packaged Desktop handoff | expected/untested | Mixed scaling, unplugging and the installed app pair remain open. macOS 15.4 is the declared minimum and remains untested. [Manual checks](PLATFORM_ACCEPTANCE.md#manual-acceptance-pending) |
| N/A | Both platforms | SSH MFA prompts, FTPS, TFTP uploads | unsupported | Outside the [current feature set](../README.md#current-limits). |

## Field evidence needed

No **physical user-confirmed** result is recorded for 0.8.1. Keep earlier results against the version actually tested. A failed test is useful evidence too.

Use the [field test checklist](FIELD_TEST_CHECKLIST.md) to identify what you tried. Copy the [results template](FIELD_TEST_CHECKLIST.md#results-template) to record the setup, expected and observed behaviour, and a sanitised source reference. Mark missing details as unknown.

- Which connections, reconnects or transfers were tried? For serial, include the adapter, driver, baud and flow control. Was the port reassigned after unplugging?
- Which keyboard layout, clipboard operation and display scales were used? Did focus and input stay with the intended session after moving it?
- For an installed Desktop handoff, which versions were paired and what happened on confirmation or cancellation?

## Release evidence and gaps

- **Integrity.** Both installers matched the release's `SHA256SUMS.txt` and GitHub digests. The [updater](../pint_terminal/releases.py) checks GitHub asset metadata and [verifies the download](../pint_terminal/update_storage.py). These checks establish file integrity. Publisher identity remains unverified. The Mac app is ad hoc signed and unnotarised. The Windows EXE is unsigned.
- **Rebuilding.** Release checks matched 147 Mac and 184 Windows inputs to the commit. Byte-identical rebuilds remain unproven. The [Windows workflow](../.github/workflows/release-windows.yml) retains evidence for 14 days. Some Mac build steps exist only locally. First, document those steps and retain a sanitised receipt per package with commit, platform, toolchain, run reference, input hashes, test skips, signing status and final digest.
- **Dependencies.** [Mac](../requirements-verified-macos.txt) and [Windows](../requirements-verified-windows.txt) versions are pinned without distribution hashes. The [component inventory](../third_party/components.json) and [notices](../third_party/README.md) include upstream material. The [cryptography SBOM](../third_party/sbom/cryptography/) covers one dependency. Next, reconcile a whole-app software bill of materials with each packaged file set.
- **Disclosure.** Private reporting is enabled. The [security policy](../SECURITY.md) and README link to the [private form](https://github.com/ReeceRRG12/PiNT-Terminal/security/advisories/new). These documentation updates followed the release tag.

## Diagnostic and export conventions

Use these conventions for a separate, sanitised support summary. Keep existing transcript and workspace formats unchanged.

| Observed in 0.8.1 | Recommended reporting |
| --- | --- |
| [Search and recordings](../pint_terminal/app.py) use Device and Host. Started and Modified display local seconds without a visible offset. [Recording events](../pint_terminal/recordings.py) store UTC milliseconds. | Use Device consistently. Include app version, OS, protocol, source and ISO 8601 time with UTC offset. Distinguish the local event clock from remote file time. Leave unknown times unknown. |
| [Remote listings](../pint_terminal/transfers.py) can turn missing sizes into 0 B. [Queue progress](../pint_terminal/transfer_queue.py) shows completion even without a known total. Length checks need a positive size. | Reserve 0 B for known empty files. Use Unknown otherwise. Give sizes in B, KiB or MiB. Report measured rates only, with direction, interval and B/s or bit/s. Serial baud is a line setting. |
| [TFTP](../pint_terminal/tftp.py) logs filenames and peer addresses without timestamps. Sent follows the final acknowledgement. [Telnet](../pint_terminal/transport.py) can infer session end from timing. | Separate observations, inferences and unknowns. An acknowledgement cannot establish installation. A closed connection alone cannot establish deliberate logout. |
| [Raw transcript export](../README.md#data-and-security-model) is unencrypted UTF-8 text. Echoed secrets and control sequences can survive. It lacks app version and per-chunk times. A recording can miss data at the very end without detecting the loss. | Use a minimal synthetic example. Omit client names, addresses, paths, credentials, keys, workspace files, recordings and raw captures, even in private reports. |

The first proposed UI change is to distinguish unknown sizes from zero in remote listings. Check missing, zero and positive sizes for FTP and SFTP while preserving transfer safeguards and export formats. This needs separate approval.
