# PiNT Terminal backlog

The goal is a complete PiNT terminal and network tools application. This list distinguishes the current release from the planned feature set and its acceptance checks.

## Next verified stage

Version 0.7.1 fixes the bugs found in a full code review, covering terminal control sequences, SFTP timeouts, macOS Option characters, recording size, recording navigation, the TFTP listener, linked folders and pasted text. Platform results are in `PLATFORM_ACCEPTANCE.md` and the release notes.

Recordings made before 0.7.1 keep their original size. Compacting them needs a backup step and a tested migration.

`MainWindow` holds most of the interface. Move each page into its own class, one at a time, with no change in behaviour.

Version 0.7.0 adds optional launch checks, manual checks in Settings and verified downloads from GitHub Releases. Keep installation manual until publisher signing is available. Check future releases against both platform filenames, file sizes and SHA-256 values before publication.

Reproduce and isolate the Qt Cocoa accessibility crash when a client first inspects the demo vault on macOS. The same failure was observed in the original 0.6.0 and the local update build. See `PLATFORM_ACCEPTANCE.md`.

Version 0.6.0 adds Serial quick connect, saved serial devices, predefined and custom serial profiles, and manual reconnect. Test a Keyspan adapter and direct USB console cable on approved equipment. Check driver discovery, hot unplug, port reassignment, baud rates, flow control and reopened recordings on both platforms.

Version 0.5.0 includes a refreshed interface, four local colour schemes, reduced motion, local and remote folder history, and explicit opening or revealing of local downloads. Platform verification is recorded in the release notes. The macOS download path now clears the hidden flag from ordinary staged files. If visibility problems recur, check when the flag is applied and whether the destination volume or save dialog affects it.

This version also includes a serial multi-file queue with per-file retry and cross-session output search with device, date, first matching line and navigation to further matches.

Version 0.4.0 adds Select all and Find across terminal history and selected recordings, checked FTP/SFTP upload replacement, and chronological modification-date sorting in both file panes. Platform verification is recorded in `PLATFORM_ACCEPTANCE.md` and the release notes; wider hardware and real-device acceptance remain separate.

Version 0.3.0 adds explicit replacement approval for changed SSH/SFTP host keys, Show/Hide saved passwords in group and custom-device settings, and a generated app icon wired into the runtime and Mac/Windows build specifications. Platform checks and release-specific evidence are recorded in `PLATFORM_ACCEPTANCE.md` and the release notes. Windows release builds use a separate workflow with the verified runtime and matching notices.

Version 0.2.0 includes the group/device vault, shared group credentials and device overrides. Automated Mac/Windows suites, native GUI checks and synthetic workspace migration/portability pass. Conventional x64 hardware, real-device acceptance and signed distribution remain separate checks.

1. Complete extended interactive Windows acceptance: physical keyboard layouts, native clipboard, scaling and extracted-package launch on a conventional x64 PC. Automated suites and synthetic Mac/Windows workspace round trips now pass in the Parallels VM.
2. Validate against representative SSH, Telnet, FTP and SFTP devices. Obtain explicit target details before connecting. Exercise a long command, network loss/recovery and intentional logout.
3. Vim, nano, less and top open without errors in local macOS checks. Run more interactive programs and 24-hour sessions with sustained output. Measure memory/disk growth and terminal correctness. Set a device/application compatibility matrix before expanding the emulator.
4. Exercise TFTP on a chosen LAN interface with a real switch, including its expected UDP port and file size.

## Replacement features

- Filter the archive by device and date, stream clean text exports; retention/delete controls; timed terminal replay. Search within a complete selected recording and copying its readable transcript are implemented in 0.4.0.
- Reusable credential identities across groups and key management; encrypted key passphrases; keyboard-interactive authentication; explicit host-key management. Group defaults and per-device overrides are implemented in the current source.
- SSH jump hosts and tunnels; local/remote/dynamic port forwarding.
- Saved tab arrangements, split panes and snippets.
- Recursive transfers, queue persistence and resume, remote rename/delete and FTPS.
- TFTP uploads, opt-in overwrite policy and negotiated options if needed by target devices.
- Optional vault idle lock, passphrase changes and safe concurrent workspace editing.
- Publisher-signed macOS and Windows packages, supported OS/CPU matrix and versioned migrations. The current source checks for stable updates and verifies downloads. Keep installation manual pending secure publisher signing. Align CI packaging runtimes with the bundled dependency notices before distributing CI-built binaries.

## Deliberately outside this first build

Cloud synchronisation, collaboration and shared accounts. Portable local bundles meet the requested cross-device transfer workflow without operating a new service. Cloud features require a separate scope decision.
