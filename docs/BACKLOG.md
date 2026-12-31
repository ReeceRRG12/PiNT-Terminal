# PiNT Terminal backlog

The goal is a complete PiNT terminal and network tools application. This list distinguishes the current release from the planned feature set and its acceptance checks.

## Next verified stage

Version 0.8.4 adds deleting recordings, from the full list or a search, and a choice to leave recordings out of an export. On Windows, check both questions at 125% scaling, how long a large deletion takes on a slow disk and that the recordings file gets smaller afterwards.

Version 0.8.3 fixes seven findings from a security review of 0.8.2. A device whose SSH host key has changed type now gets the usual old and new key question. PiNT refuses easily guessed new passphrases, asks before pasting several lines, shows names as plain text everywhere, clears an interrupted transcript export at the next launch, marks downloads and keeps passwords out of printed profiles. On Windows, check the paste question at 125% scaling and the mark on a downloaded file. Replace a real switch with one that uses another type of host key.

Version 0.8.2 fixes five faults found by reviewing 0.7.5 to 0.8.1. On macOS and Windows, check that nothing shows past the right edge of a narrowed terminal, a full-screen program still scrolls in the right place after a pane gets narrower or wider and a host key question opens over the separate window that needs it. Try a restored tab after adding a second SSH login for the same device.

Version 0.8.1 addresses the 11 session review findings. Check rapid reconnects, pasting across reconnect, cancelling Quit with several windows, small displays, Dock all and Windows Ctrl+Shift+N on native systems. Try duplicate SSH profiles through packaged Desktop and Terminal. Keep test accounts separate from live devices.

Version 0.8.0 includes split tabs, pop-outs and optional encrypted layout snapshots. Check physical keyboard routing, system clipboard, display unplugging, mixed scaling and window restoration on macOS and Windows. Check light and dark themes with several sessions sharing the same device name. See the [session guide](../README.md#compare-two-sessions-in-080).

Version 0.7.6 accepts SSH and Telnet requests for confirmation. Check both packaged apps together once a compatible PiNT Desktop is available. Verify that the original window comes forward, a locked workspace keeps the latest request and the correct device is offered at sites with overlapping addresses.

This version also protects open workspace files and preserves earlier transcripts and downloads on error. It rechecks import destinations, catches short FTP transfers and corrects cursor replies, character repeats after reset and editing wide text. The source build instructions and packaged notices now match the version.

Version 0.7.5 protects against stale workspace saves, checks for gaps in recording backups and limits how long SSH agent requests can delay a login. Check the Windows build with a real agent. The existing recording format has no final row count, so loss at the very end of a recording can go undetected.

Version 0.7.4 fixes four connection faults left from the second review: saved passwords on devices that accept only one of the two kinds of password login they offer, SSH agents that never answer, devices with only a DSA host key, and Telnet devices that close as you type. It still needs a check on real devices.

Version 0.7.3 moves to AsyncSSH 2.25 and connects to older switches that need SHA-1 key exchanges or CBC ciphers. It still needs a check on a wider range of real switches of that age.

Version 0.7.2 fixes 32 bugs from a second full code review. They cover connections, the terminal, recordings, exports, file transfers and closing when the workspace cannot be saved. Some fixes still need a check on real equipment: exporting from a network share and serial flow control on Windows, how switches end a session when they reload, and the Mac app on macOS 15.4.

Smaller faults from that review are still open:

- **Transfers** · FTP servers without MLSD that answer 550 or 450 for an empty folder, which then cannot be opened or uploaded to. **Save As** asks about replacement again if the queue was busy. Approving a host key from the queue marks that file as failed. Downloads are saved with private permissions, so a replaced script is no longer executable.
- **Navigation** · Local **Back** stays on a folder that has been deleted. A mouse wheel over a form can change its values.
- **Device form** · Switching between SSH and SFTP resets a custom port.
- **Terminal** · Line-drawing characters, and device control strings shown as text. The cursor controls `CSI s`, `CSI u` and `ESC E`, so some scripts repeat a progress line instead of updating it. **Find** and double-click do not follow a line that wrapped.
- **Recordings** · A session interrupted by a crash keeps its last status, such as "Connected". The viewer cannot show the rest of a recording after a damaged part. If the file's index is damaged, the viewer can miss the end of a recording without saying so, although an export includes it. A window title that is cut short by a lost connection, or cancelled part-way, can hide the output that follows it in the readable view. A progress line wider than the window appears there once for each time it was redrawn, as on screen. A long command typed in ksh can be split, because ksh sends an ordinary line break at some window edges.
- **Windows package** · Check the second OpenSSL library that Qt brings, extend the native library check beyond its four files, and add the missing notices.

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

- Filter the archive by device and date, stream clean text exports; delete recordings automatically after a set time; timed terminal replay. Search within a complete selected recording and copying its readable transcript are implemented in 0.4.0, and deleting recordings by hand in 0.8.4.
- Reusable credential identities across groups and key management; encrypted key passphrases; keyboard-interactive authentication; explicit host-key management. Group defaults and per-device overrides are implemented in the current source.
- SSH jump hosts and tunnels; local/remote/dynamic port forwarding.
- Snippets.
- Recursive transfers, queue persistence and resume, remote rename/delete and FTPS.
- TFTP uploads, opt-in overwrite policy and negotiated options if needed by target devices.
- Optional vault idle lock, passphrase changes and safe concurrent workspace editing. A second copy on the same computer is refused in the current source.
- A per-device option for older SSH algorithms, now that `~/.ssh/config` is not read.
- Publisher-signed macOS and Windows packages, supported OS/CPU matrix and versioned migrations. The current source checks for stable updates and verifies downloads. Keep installation manual pending secure publisher signing. Align CI packaging runtimes with the bundled dependency notices before distributing CI-built binaries.

## Deliberately outside this first build

Cloud synchronisation, collaboration and shared accounts. Portable local bundles meet the requested cross-device transfer workflow without operating a new service. Cloud features require a separate scope decision.
