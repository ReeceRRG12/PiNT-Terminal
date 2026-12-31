# Platform acceptance

## 0.8.4 regression checks

On 31 December 2026 the full macOS offscreen suite passed **837 tests and 64 subtests** with two skips for Windows alternate data streams. It passed on macOS 27.3 and on GitHub's macOS 26.7.3 runner. All runs used isolated workspaces and invented recordings.

- **Nothing left behind** · After deleting, none of a recording's encrypted rows were in the recordings file or its log. Other recordings were unchanged.
- **Stopped part way** · Killed the process at 14 different moments and at four exact points while it cleared the log and shrank the file. The workspace opened every time and other recordings were intact. An unfinished recording kept a readable start and could be deleted again.
- **Live sessions** · A session kept saving while 60 MB and 2,000 small recordings were deleted. It never waited more than 13 ms.
- **Speed** · 100 MB took 0.7 seconds and 2,000 small recordings 0.4 seconds on Apple Silicon. Shrinking a file with 313 MB left in it took 1.5 seconds.
- **Low disk space** · On a small disk image, deleting worked with 6 MB free. With 3 MB or less it stopped with a message about disk space and could be repeated later.
- **Older versions** · The 0.7.6 code opened, read and added to a workspace after deletions, and imported exports made with and without recordings.
- **Screens** · The Recordings page and both questions were readable in all four colour schemes at 1100 × 720 on macOS. The new tests also passed in a real Mac window. Nothing was cut off at simulated 125% scaling.
- **Installed app** · After release, the website's download replaced 0.7.6 on the maintainer's Mac, running macOS 27.3. It matched the published app and opened the existing workspace with its devices, logins and recordings. Deleting a recording and **Lock & close** worked, and choosing **No** kept the session running. After unlocking, the saved tabs came back disconnected. Moving a window between displays at 2x and 1x scaling worked. When a display was unplugged, a separate window moved to another one and kept working.
- **Real switches** · That Mac connected over SSH to a Ruckus switch and an HP switch at the same time, using saved logins. PiNT asked before trusting the HP switch's new key. Long output, copy and paste, idle sessions, the split view, pop-out and docking worked. PiNT asked before pasting three lines. **Cancel** sent nothing and **Paste** sent all three. When another login made a switch end a session, **Reconnect** opened it again. The installed PiNT Desktop 2.1.2 also opened a switch in Terminal over SSH, and cancelling its request opened no session.

The hosted Windows x64 suite passed **828 tests and 64 subtests** with 11 skips. Native Windows checks at 125% scaling selected two recordings with Ctrl, kept them after **No** and deleted them after **Yes**. That took 2.3 seconds in the final run, and the recordings file went down by 48 MB. Both questions fitted the screen, and exports with and without recordings held the right files. See the [validation matrix](VALIDATION.md) and [0.8.4 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.4) for package evidence and outstanding field checks.

## 0.8.3 regression checks

On 30 December 2026 the full macOS offscreen suite passed **816 tests and 64 subtests** with two skips for Windows alternate data streams. The session, layout, geometry and terminal checks also passed at simulated 125% scaling. New tests for each fix failed on 0.8.2. All runs used isolated workspaces and synthetic equipment.

- **Changed type of host key** · Local servers changed from RSA to Ed25519, ECDSA and DSA, and from Ed25519 to RSA. SSH and SFTP each asked once, sent no password and connected only after approval. There was no question for a server that still had its saved key, even with other types beside it. A plain key from a server with a trusted authority stayed blocked.
- **SSH and Telnet on loopback** · Repeated the checks against OpenSSH, including servers limited to older algorithms, a paused SSH agent, another SSH library and 300 Telnet logouts.
- **Pasting** · Checked one line, several lines, a refused question, a connection lost while the question was open, control characters and shells that accept pasted text as one block. The question stayed with docked and separate windows and was readable in all four colour schemes.
- **Passphrases** · Refused 16 common patterns. It also refused about 0.3% of 40,000 random 12-character passphrases.
- **Names** · Tooltips and questions showed HTML in device names, group names and addresses as plain text.
- **Interrupted export** · Killing the app part way through left a part-file, which the next launch deleted.
- **Downloads** · Marked on the Mac's own disk and on a FAT32 disk image. A disk that refuses the mark did not stop the download.
- **Real switches** · After release, the Mac app worked over SSH with a Cisco switch and a Ruckus switch.

The hosted Windows x64 suite passed **807 tests and 64 subtests** with 11 skips. Native Windows checks at 125% scaling pasted several lines from the Windows clipboard, which were sent only after approval. See the [0.8.3 validation matrix](https://github.com/ReeceRRG12/PiNT-Terminal/blob/23495b20dde33f44bbbe0423a26470cedd7f09e1/docs/VALIDATION.md) and [0.8.3 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.3) for package evidence and outstanding field checks.

## 0.8.2 regression checks

On 30 December 2026 the full macOS offscreen suite passed **762 tests and 64 subtests** with two skips for Windows alternate data streams. The session, layout, geometry and terminal checks also passed at simulated 125% scaling. Each fix has a test that failed on 0.8.1. All runs used isolated workspaces and synthetic equipment.

- **Narrowed panes** · Compared the pixels past the last column for live and scrolled-back rows, including a wide character cut by the edge. Copied rows kept their full text. A real macOS window at 2x scaling was clean too.
- **Late output** · Compared 1,200 random sequences with a scroll region against a terminal that was never resized. On 0.8.1, 103 differed. None do in 0.8.2. A change of height, a 132-column request and a reset still clear the region.
- **Separate windows** · New, changed and revoked host key prompts, a failed save of a key and a restored session that cannot start all opened over the window showing the session. File transfer prompts stayed with the main window. A window with a question open over it could not be docked or closed, and quitting then still locked the workspace. Windows still docked with a dialog open over the main window. A first-connection question, the window's own close button and quitting were also checked on screen on macOS.
- **Restored logins** · A second login with another port or username no longer blocked a waiting tab. A changed account and an indistinguishable login were still refused.
- **Memory** · Sessions listed in the Windows menu were released after closing.

The hosted Windows x64 suite passed **753 tests and 64 subtests** with 11 skips. See the [0.8.2 validation matrix](https://github.com/ReeceRRG12/PiNT-Terminal/blob/v0.8.2/docs/VALIDATION.md) and [0.8.2 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.2) for package evidence and outstanding field checks.

## 0.8.1 regression checks

The initial full macOS offscreen run on 29 December 2026 passed **750 tests and 58 subtests** in 139.08 seconds. Two tests require Windows alternate data streams and were skipped. The focused run passed 107 tests and 58 subtests. Both runs used isolated workspaces and synthetic equipment.

- **Reconnect and recording** · Delayed Qt notifications and repeated reconnects left one worker. Clipboard reads and terminal replies could not cross a connection change. A write failure just before close remained visible. Saving a workspace copy or choosing to close it did not dismiss warnings for incomplete recordings.
- **Resizing** · Checked a progress line queued before a split, style changes while narrow and selection and Find on a shrinking alternate screen. The split and dock check compared both 160-line streams with their reopened encrypted recordings.
- **Separate windows** · Checked cancelled and accepted application Quit, Dock all after restoring a collapsed group, initial placement in a small work area and simulated Windows Ctrl+Shift+N alongside ordinary Ctrl+N.
- **Saved logins** · Restored tabs and Desktop confirmation distinguished duplicate SSH accounts, rejected stale account choices and used updated passwords. Indistinguishable choices required a vault review.

On 30 December the Windows runs exposed a pop-out that stayed 876 pixels wide in an 800-pixel work area. Optional controls now use the space needed for the current font. A second regression case simulates a wide recording label and checks the window frame and Disconnect button.

With the extra case, the final macOS run on 30 December passed **751 tests and 58 subtests** with two skips. The hosted Windows x64 suite passed **742 tests and 58 subtests** with 11 skips. See the [0.8.1 validation matrix](https://github.com/ReeceRRG12/PiNT-Terminal/blob/aa1bef7b0a069c364aa18d121680733ac5cb0ebe/docs/VALIDATION.md) and [0.8.1 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.1) for package evidence and outstanding field checks.

## 0.8.0 session layout checks

On 29 December 2026 the macOS offscreen suite passed **723 tests and 58 subtests** with two Windows-only skips for alternate data streams. The 22 new session, layout and window geometry checks also passed at simulated 125% scaling. Geometry checks covered 100%, 125%, 150% and 200%.

- **Session continuity** · Controlled SSH and Telnet workers streamed 160 numbered rows each. Both transcripts matched after reopening the encrypted database. Split, swap, pop-out, resize, dock and pending output kept the same workers, terminal widgets and session IDs. A simulated serial session reconnected in a separate window without replaying input.
- **Keyboard and displays** · Offscreen Qt events checked tab clicks, shortcuts, keyboard focus, composition, paste, Find and selection. Checked narrow controls across all four colour schemes. Simulated missing screens, changed available space and display scale. The [disposable demo](../README.md#try-it-without-hardware) also ran with real timers, completing both numbered streams.
- **Workspace** · A restored encrypted bundle reopened disconnected, with no new recordings. Checked missing, one-off and edited devices, failed saves, invalid layouts and an encrypted backup round trip through the tagged 0.7.6 storage code. Existing Desktop confirmation and SSH host verification checks passed.
- **Closing** · Checked a simulated active transfer, cancelled close, unsaved changes, recording write and finalisation failures, explicit session closure and locking with several windows. A separate offscreen app run with both sessions detached exited normally on **Lock & close**.

See the [0.8.0 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.0) for platform and package results. Physical displays, hot unplugging, native clipboard and keyboard layouts, live equipment and packaged Desktop integration still need testing for this version. The main window retains its 1100 × 720 minimum. A smaller display may clip the bottom or right edge.

## 0.7.6 quick connect, file handling and terminal checks

On 27 December 2026 the Apple Silicon Mac suite passed **694 tests and 58 subtests** with two Windows-only skips. The focused checks on Windows 11 ARM64 using x64 Python passed **72 tests** with one Unix-only skip.

- **Quick connect** · Checked invalid arguments and local messages, competing launches, independent workspaces, unlock, cancellation, shared IP addresses, scoped IPv6 and explicit device selection. The Mac test launcher used a synthetic unlock and the same compiled Terminal modules as the app. On Windows the original window regained focus after the forwarding process exited. Local SSH and Telnet servers received connections only after confirmation.
- **Files** · Checked transcript failure, short FTP replies, cancellation, replacement consent, protection of open workspace files and new files appearing during an import.
- **Terminal** · Checked the rightmost cursor column, repeated characters after reset and reconnect, and edits to double-width characters.

See the [0.7.6 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.7.6) for package checks. A click from a compatible packaged PiNT Desktop, physical devices and macOS 15.4 were not tested.

## 0.7.5 workspace, recording and SSH checks

On 26 December 2026 the Apple Silicon Mac suite passed **600 tests and 58 subtests** with two Windows-only skips. Tests used synthetic workspaces and local services.

- **Workspace** · In a two-copy handover, the second copy refused a stale vault after waiting for the recordings lock. The new device survived reopening. Tests also covered a reused folder, a replacement during save or export, and recovering a deleted vault beside its own recordings.
- **Recordings** · Missing first and middle rows were detected for output, events and scrollback. Export named the affected sessions, retained the originals and kept healthy sessions readable. Import rejected incomplete bundles.
- **SSH** · A paused local OpenSSH agent gave way to the default key after 20.0 seconds. A simulated agent bound immediately, then delayed its key list for 20.25 seconds. PiNT stopped waiting at 20.0 seconds. Tests also covered a blocked signature, cancellation and concurrent sessions. Local OpenSSH and SFTP checks passed with current and older settings.

See the [0.7.5 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.7.5) for the Windows and package results. Testing on a physical switch, a real Windows SSH agent and macOS 15.4 remains outstanding.

## 0.7.4 connection fixes

On 24 December 2026 the macOS Apple Silicon suite passed **581 tests and 58 subtests** with two Windows-only skips. The new tests cover both kinds of password login, SSH agents that never answer, DSA host keys, and Telnet devices that close while keys are being sent.

- **SSH agents** · A real `ssh-agent` was paused while PiNT logged in to Apple's OpenSSH 10.6 server on loopback. A chosen key was not held up, a default key logged in after the wait, and the agent's own keys worked again once it resumed.
- **Password logins and DSA** · Servers run by a different SSH library offered both kinds of password login and accepted one, the other or neither. PiNT sent a refused password once per connection and reached the device on the next one. A device with only a DSA host key could be approved, and one that also had a newer key did not use DSA.
- **Telnet** · A device in another process was logged out of 300 times while keys were still being sent. Every session ended with its last output kept. In the same test, 0.7.3 reconnected after 268 of them.

These checks were repeated with the code inside the Mac app.

The Windows release workflow runs the suite on x64, repeats the native checks at 125% scaling and verifies the standalone EXE on all five demo pages. Its agent tests use a named pipe that never answers, not a real agent. See the [0.7.4 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.7.4) for the Windows and package results.

No real switches, serial adapters or other network devices were tested. A network drop while typing was only simulated. The Mac app needs macOS 15.4 or later and has only been run on macOS 27.3. The macOS accessibility issue described under 0.7.0 remains.

## 0.7.3 older switches and AsyncSSH 2.25

On 24 December 2026 the macOS Apple Silicon suite passed **551 tests and 58 subtests** with two Windows-only skips. The new tests cover each older key exchange and cipher, RSA signatures, saved host keys and names with capitals.

- **Older switches** · Apple's OpenSSH 10.6 server ran on loopback with temporary keys. Four servers each offered only one SHA-1 key exchange, `diffie-hellman-group1-sha1` or `diffie-hellman-group-exchange-sha1`, and one CBC cipher: AES-128, AES-192, AES-256 or 3DES. A key login, 3 MB of output and an SFTP download worked on each, with the data unchanged.
- **Newer devices** · A server that offered old and new types was given ML-KEM and ChaCha20-Poly1305.
- **RSA keys** · A chosen key, a default key and an agent key each logged in to a server limited to SHA-1 and to one with normal settings. The normal server was given SHA-2 signatures.

The Windows release workflow runs the suite on x64, repeats the native checks at 125% scaling and verifies the standalone EXE on all five demo pages. See the [0.7.3 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.7.3) for the Windows and package results.

No real switches, serial adapters or other network devices were tested. The Mac app needs macOS 15.4 or later and has only been run on macOS 27.3. The macOS accessibility issue described under 0.7.0 remains.

## 0.7.2 bug fix release

On 24 December 2026 the macOS Apple Silicon suite passed **523 tests and 58 subtests** with two Windows-only skips. The new regression tests cover each fix.

- **SSH** · Apple's OpenSSH 10.6 server ran on loopback with temporary keys. Checks covered key order, a saved password that no longer works, servers that open no terminal, a changed host key, resizing, 400,000 lines of output and SFTP. A refused password was sent once in five connections when a key worked.
- **Terminal and recordings** · 1,402 commands were typed and edited at random in real zsh, bash and tcsh sessions, in windows from 27 to 113 columns wide. Every one read and copied in one piece. In ksh, 11 of 98 are split, because it sends ordinary line breaks at some window edges.
- **Large workspaces** · In a synthetic 481 MB workspace, searching every recording took 7 seconds. Exports are now checked before they finish, so that one took 6.2 seconds instead of 4.6.
- **Damage and lost drives** · Recordings with single changed bits, a removed disk image, and moved, renamed or deleted workspace files were tried with synthetic workspaces.
- **Simulated** · Serial flow control used a pseudo-terminal on macOS. Telnet and FTP used loopback or simulated servers. Windows network paths were checked against SQLite's address format, not a real share.

The Windows release workflow runs the suite on x64, repeats the native checks at 125% scaling and verifies the standalone EXE on all five demo pages. See the [0.7.2 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.7.2) for the Windows and package results.

The Mac app needs macOS 15.4 or later. So did 0.7.1, which did not say so. Apple's headers show that nothing PiNT loads needs a newer version, but the app has only been run on macOS 27.3. Physical serial adapters, network devices and Windows network shares were not tested. The macOS accessibility issue described under 0.7.0 remains.

## 0.7.1 bug fix release

On 22 December 2026 the macOS Apple Silicon suite passed **379 tests and 24 subtests** with two Windows-only skips. The new regression tests cover each fix and fail against the 0.7.0 source.

- **Terminal** · Vim 9.1, nano, less and top ran in local pseudo-terminals without errors. A loopback SSH session stayed connected after the Vim query that ended sessions in 0.7.0. Random control sequences are also tested.
- **Transfers** · Loopback SFTP uploads and downloads ran past the time limit while data was moving. Stalled transfers still time out. Linked folders were opened over loopback SFTP. FTP links used a simulated client.
- **Recordings** · 10,000 synthetic lines used 1.7 MB of stored scrollback, down from 123 MB. The 0.7.0 source imported and verified a workspace saved by the new code. Going back one page in a 5 MB recording fell from 3.4 seconds to 0.08 seconds.
- **Simulated input** · Option characters and trackpad scrolling used synthetic Qt events. The Windows TFTP socket errors were simulated on macOS.

The Windows release workflow runs the suite on x64, repeats the native checks at 125% scaling and verifies the standalone EXE on all five demo pages. See the [0.7.1 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.7.1) for the Windows and package results.

Physical keyboards, trackpads, serial adapters and network devices were not tested. The macOS accessibility issue described under 0.7.0 remains.

## 0.7.0 stable release checks

On 18 December 2026 the macOS Apple Silicon release suite passed **360 tests and 7 subtests** with two Windows-only skips. Native checks covered all four colour schemes, Settings, a simulated future release, progress and manual installation guidance. The 0.7.0 app queried GitHub and correctly skipped the older release. The DMG passed image verification, a read-only mount and strict signature validation of a copy. All five demo pages launched. The packaged Python modules matched the source, and the bundle included Qt Network, the native TLS plug-in, the MIT licence and third-party notices.

The Windows suite passed **358 tests and 7 subtests** across five batches. Four tests were skipped for platform or symlink permissions. The 255-character filename case ran separately using an extended-length temporary path. Both platforms covered the same 362 test cases, including 80 applicable updater checks per platform.

The Windows x64 standalone EXE was built with the pinned runtime and tested under emulation on Windows 11 ARM64. Checks covered the executable architecture, embedded update modules, Qt Network, Schannel, licence, icon, version and all five demo pages in an otherwise empty folder. At 125% scaling, the native Windows update prompt correctly selected the x64 package and supported **Not now**. A live check from source reached GitHub using Schannel. The Windows EXE is unsigned. The Mac app has an ad hoc signature and is not notarised.

The updater tests cover numeric version comparison, exclusion of drafts and pre-releases, CPU selection, HTTPS redirects, offline launches, opt-in persistence, progress, cancellation, retries, file size and SHA-256 mismatches, filename collisions, Mac quarantine and Windows security zones. In development checks, three fresh launches with isolated settings confirmed that the default and disabled states made no requests, and that an enabled offline check stayed quiet. With an older version simulated on Mac, a live download was cancelled, restarted and matched the published 0.6.0 DMG. The download was never opened.

**Known issue on macOS** · Automated accessibility inspection on initial load of the Vault demo crashed in Qt's Cocoa plug-in in both the original 0.6.0 app and an early updater build. The first eleven crash frames matched. The packaged update check ran successfully from another demo page.

## 0.6.0 serial consoles, local source

On 18 December 2026 the macOS Python 3.14.4 suite passed **280 tests and 7 subtests** in 61.66 seconds. The 50 serial cases cover discovery, unavailable or busy ports, form behaviour, profile changes and rollback, mixed encrypted workspaces, manual reconnect, partial writes and suppressed input replay. Simulated COM ports exercise Windows naming. A Mac-only pseudo-terminal test uses pySerial for input, output, reconnect and reopened recordings.

The native macOS interface check used a disposable vault, a simulated adapter list and a local pseudo-terminal at 115200 baud. It exercised the 1100 × 720 vault, serial device editor, Quick Connect, applying a custom profile, refreshing the list without switching ports, terminal input and encrypted recording retrieval. Discovery also ran against the Mac OS port list without opening a hardware port.

The Windows release check exercises the serial form at 125% scaling with simulated COM ports and inspects the packaged pySerial modules. The pseudo-terminal test is Mac-only. See the [0.6.0 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.6.0) for native Windows and package results. On each platform, verify the following with authorised physical equipment.

1. Attach a Keyspan adapter and a direct USB console in turn. Check names, driver descriptions, refresh and the choice between two connected ports.
2. Match the appliance's documented settings. Verify the prompt, keyboard, paste, flow control where supported, scrolling and the reopened recording.
3. Test a busy port, unplug during output and reattach with a different port name. Confirm manual reconnect, no automatic selection and no replay. Reopen the workspace on the other platform and select its local port.

## 0.5.0 transfer queue and archive search

On 15 December 2026 the expanded macOS source suite passed **230 tests and 7 subtests in 54.11 seconds**. The preceding full recheck also passed. Coverage includes multi-selection, per-file progress, cancellation and retry, approval on collisions, atomic no-replace downloads over loopback FTP and SFTP, and cancellable search across encrypted recordings with edited text, Unicode and navigation beyond the first page. The native 1100×720 Mac check used simulated queue progress and synthetic encrypted recordings. The stable release notes link the Windows and cross-platform verification runs for the published commit.

## 0.5.0 local source checks

On 15 December 2026 the macOS Apple Silicon suite passed **225 tests and 7 subtests in 50.31 seconds** on macOS 27.2.1 with Python 3.14.4. Native Cocoa checks at 1100×720 covered all five views, four live schemes, reduced motion, saved appearance, terminal selection and the group and device forms. Tests also cover interruption of the sidebar animation, long vault fields, ANSI and explicit terminal colours, local and remote history, cancelled or stale navigation, Save As selection and explicit file opening.

Normal synthetic FTP and SFTP downloads appeared in Finder. A separate affected file had the macOS hidden flag. When a staged file was deliberately given that flag, renaming it preserved the flag. New loopback tests inject this condition for FTP, legacy FTP and SFTP, verifying that PiNT clears only the hidden flag on normal downloads. The initiating cause of the intermittent flag remains unconfirmed. Dot-prefixed names retain their intended behaviour. Long destination names and preservation of previous complete files on failure were checked.

Show in Finder was exercised on macOS. Tests intercepted default-application launches and the Windows Explorer command. The Windows release workflow repeats the native checks at 125% scaling and verifies the standalone EXE on all five pages. See the [0.5.0 release notes](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.5.0) for the platform build results and limitations. The source uses the existing runtime, workspace and recording formats.

## 0.4.0 controls, transfers and release verification

On 2 December 2026, the full macOS source suite passed **208 tests and 7 subtests in 34.87 seconds** using the existing Python 3.14.4 environment. Checks cover whole-buffer terminal selection, keyboard isolation and platform modifier mappings, Unicode search highlights, next/previous wrapping, recording search beyond the visible page, edited control sequences across page boundaries, full readable recording copy and cancellation of superseded operations. This final suite includes the shortcut-hint and position-label changes and the queued-completion guard which keeps the workspace open and blocks another operation until transfer callbacks have been delivered.

Loopback FTP and SFTP checks cover new files, approved replacement, unapproved collisions, directories, SFTP exclusive-create races, permission failures, FTP case aliases, MLSD and legacy MDTM dates. GUI tests verify a default-No replacement prompt, no prompt for an absent target, cancellation during connection/preflight, changed destination/credentials and chronological sorting with row selection retained.

Native Cocoa checks at the 1100×720 minimum window size passed for terminal Find, recording search into the third page and local/remote date columns. Synthetic captures were visually reviewed after Qt layout completion. No production server, real vault, dependency upgrade or installed app replacement was used. Workspace and recording formats are unchanged.

The Mac DMG passed read-only mounting, Applications-link inspection, deep/strict signature verification and native launch of a copied app. All 127 build inputs remained unchanged. The Windows release verifier uses pinned CPython 3.14.8 and dependencies, adds native checks for the 0.4.0 controls and retains executable/runtime/icon checks. Completed Windows run and release-specific package evidence are recorded in the published release notes. Hosted-runner validation does not establish conventional desktop hardware acceptance. FTP has no portable atomic create operation for a specified name, and older FTP servers can omit link identities or modification dates. Full-recording clipboard text uses memory proportional to its readable size, while ordinary browsing and search retain bounded reads.

## 0.3.0 host-key, password and icon verification

On 30 November 2026, the final macOS source suite passed **175 tests and 7 subtests in 29.88 seconds** on macOS 27.2.1 Apple Silicon with Python 3.14.4. Checks cover changed SSH/SFTP host keys, explicit approval and rejection, revocation preservation, stale approvals, save/activation failure, reconnect cancellation and saved-password visibility. Network tests use loopback services and synthetic workspaces.

Native Cocoa form checks at Retina 2× verified group and custom-device Show/Hide controls, masking, inheritance guidance, changed-key Cancel/Replace, encrypted reopen and icon loading. The Mac DMG passed image verification, read-only mounting, Applications shortcut inspection, copied-app deep/strict signature verification and native demo launch. The app's icon resource matches the generated ICNS asset. Captured source/asset/notice hashes remained unchanged during the build. The app retains an ad hoc signature and is not notarised.

Windows releases use the dedicated `release-windows.yml` workflow with exact CPython 3.14.8 x64 and the existing verified dependency pins. The workflow verifies runtime versions against the notices, runs the full suite, builds the standalone EXE and checks its PE architecture, version, icon and embedded runtime/notices before isolated demo launches. It uploads evidence and the executable for explicit publication; it does not publish a GitHub release itself. Completed run results are recorded in the release notes. Hosted-runner execution does not establish conventional desktop hardware or physical keyboard/clipboard acceptance.

The existing Windows VM's guest-command service was unresponsive during this stage; no test success is claimed from that attempt. Its initial running state and idle-pause setting were preserved. No production device, real vault or runtime upgrade was used for release validation. Workspace and recordings formats are unchanged from 0.2.0.

## 0.2.0 group/device vault verification

On 25 October 2026, the 0.2.0 source passed **133 tests and 7 subtests on each platform**, with no failures or skips: macOS 26.5.1 Apple Silicon, Python 3.14.4 (27.32 seconds); Windows 11 ARM64 10.0.22621.4317 using x64 Python 3.14.8 under emulation (126.41 seconds). Evidence is retained in `artifacts/macos-0.2.0-tests.xml` and `artifacts/windows-0.2.0-beta.1-tests.xml`. Removing the Beta UI wording for stable publication subsequently passed 17 focused GUI tests; application behaviour was unchanged.

Native Windows form checks exercised group creation, inherited and custom credentials, device selection/search, saving/reopening, and the minimum vault size at 125% scaling. Mac and Windows screenshots were visually checked. The synthetic macOS → Windows → macOS round trip preserved rotated group defaults, custom blank credentials, empty groups, Unicode settings and recordings. A legacy vault migrated on Windows with an exact encrypted original backup, then reopened with its recording on macOS. No production device or user vault was used.

The stable Mac DMG contains the 0.2.0 app and an Applications shortcut. Image verification, read-only mounting, copying the app out, deep/strict signature verification and native launch passed. The app retains an ad hoc signature and is not notarised. The standalone Windows EXE embeds its runtime and notices, supplies 0.2.0 file/product version metadata, and passed native Vault and Recordings launches from a temporary folder containing only the EXE. Both package source manifests match the release source. The Windows VM was restored to paused with idle pause on.

The initial Windows runner exceeded its four-minute overall timeout after 84 passing tests. The final diagnostic rerun completed without a stuck test or code correction. The earlier folder-package extraction encountered a transient DLL lock during temporary cleanup; bounded retry and repeat extracted-package launch passed. Qt emitted a DPI-awareness warning during source form checks, but the scaled layout and controls were inspected successfully. The Windows build retains system-DLL resolution warnings under ARM emulation, as in 0.1.1; native launch is checked separately.

Stable publication is a release designation, not evidence of every planned feature or platform. Conventional x64 hardware, Intel macOS, native Windows ARM64, extended physical keyboard/clipboard and real-device acceptance remain pending, together with signing/notarisation.

Beta publication verification on 24 October 2026: [GitHub CI passed on macOS and Windows with Python 3.12](https://github.com/ReeceRRG12/PiNT-Terminal/actions/runs/40095170700) for commit `8a8e196`. The historical evidence below describes earlier local checks.

Initial 0.1.0 evidence on 24 October 2026: final local suites pass on both tested environments. macOS 26.5.1 Apple Silicon with Python 3.14.4: **70 passed, 7 subtests passed** in 11.92 seconds. Windows 11 ARM64 (10.0.22621.4317) with x64 Python 3.14.8 under emulation: **69 passed, 1 skipped, 7 subtests passed** in 36.00 seconds. The skip is a symlink fixture requiring unavailable Windows privileges. This does not establish native Windows ARM64 or conventional x64 hardware acceptance. GitHub workflows target Python 3.12 but have not been dispatched.

Protocol evidence: `tests/test_transport.py`, `tests/test_transfers.py` and `tests/test_tftp.py` pass on both platforms, subject to the Windows symlink skip. These cover stalled SFTP timeout/cancellation, preserved download destinations and FTP cancellation using loopback servers. Windows testing found and corrected archive flushing on a read-only handle and SFTP temporary-file cleanup. Qt event tests also cover Windows AltGr text and macOS Ctrl/Option behaviour.

macOS packaging evidence: the Apple Silicon development bundle launched through Launch Services, displayed the native demo window and closed after capturing its own interface. Identifier/version metadata and the local deep/strict code-signature check passed. This verifies basic native launch and rendering; extended physical keyboard, clipboard and real-device acceptance remain pending.

Synthetic portability evidence: macOS exported an encrypted bundle with a profile, password, Unicode settings and a recording. Windows imported it into a path containing spaces and `café`, validated the contents, added a recording and exported again. macOS imported the return bundle and verified both recordings and the saved credentials/settings. Private-key path relocation and large real archives still need manual checks.

Native Windows source launch rendered the Qt interface and captured its own window successfully. Evidence is retained locally in `artifacts/windows-native-source.png`, `artifacts/windows-tests.xml` and `artifacts/macos-tests.xml`. The release tag identifies the published source.

Final package evidence: `dist/PiNT Terminal.app` passed Launch Services launch/capture and deep/strict local signing checks after the scrollable details-panel correction. `dist/PiNT-Terminal-Windows-x64.zip` contains the clean Windows build, whose executable passed native Hosts and Terminal demo launches. The copied ZIP passed CRC verification (225 files, 48,816,879 bytes). Windows build logs contain unresolved system-DLL warnings under ARM emulation; conventional x64 hardware acceptance remains pending. Final previews are `artifacts/macos-packaged-final.png` and `artifacts/windows-packaged-page0.png` / `page1.png`.

The final layout-only change passed two existing Mac GUI tests and constrained 125% layout inspection after the full suites. The VM's temporary idle-pause change was restored and verified. These are development packages, not signed/notarised distribution releases.

## 0.1.1 maintenance verification

- macOS full suite: **94 passed and 7 subtests passed**, 12.72 seconds. Three recording GUI regressions also passed after the final raw-export newline correction.
- Windows full suite: **93 passed, 1 symlink-permission skip and 7 subtests passed**, 49.38 seconds. Same isolated Python/OS environments as the initial alpha.
- Added regressions cover reopened recordings, backspace-space prompt erasure, carriage-return/ANSI line editing, Unicode, fragmented controls across chunks/pages, bounded malformed controls, explicit preview truncation and exact UTF-8 raw exports.
- Real loopback `localhost` SSH and SFTP connections pass after key approval. Tests retain changed-key rejection, duplicate approval, numeric/CIDR matching and port-specific revoked-key rejection, including a fallback trusted key. No production hostname was contacted.
- Synthetic visual fixture: `artifacts/recording-fixed-0.1.1.png`. Test results: `artifacts/macos-0.1.1-tests.xml` and `artifacts/windows-0.1.1-tests.xml`. The first Windows run revealed newline translation in export; the final passing run includes its correction.
- 0.1.1 builds live under `dist/0.1.1`, leaving previous builds intact. Native packaged macOS Recordings and Windows Hosts/Recordings launches passed. Mac 0.1.1 metadata/signature and Windows ZIP CRC checks passed. The VM was returned to paused with idle pause on. Build logs and checksums are retained locally.

## Automated evidence to collect

- Run `verify.yml` on both platforms and retain test results and the demo screenshot.
- Check Python 3.11 separately before claiming support for the declared minimum version. The current workflow covers 3.12 only.
- Run `build.yml`, download each artefact onto its target OS, extract it and launch it. macOS archives must preserve executable permissions and application symlinks.
- Record the OS version, CPU architecture, Python/dependency versions and tested commit. A build on one macOS architecture does not establish compatibility with both Intel and Apple Silicon.

## Manual acceptance, pending

- Launch as an ordinary user, including a workspace path containing spaces and non-ASCII characters. Check native menus, clipboard shortcuts, keyboard input, window resizing and display scaling.
- Connect to representative switches/servers with SSH password, private-key and agent authentication. Verify unknown-key approval, changed-key blocking and no repeated authentication attempts after a rejected password.
- Use SSH and Telnet in multiple tabs. Check ANSI output, cursor movement, terminal resizing, paging and long output. Disconnect, restart the application and inspect the saved recording.
- Interrupt connectivity, restore it and confirm reconnect. Ensure typed input is not replayed after reconnection. Confirm intentional SSH logout stays disconnected and manual Disconnect cancels retry.
- Upload and download binary files through FTP and SFTP, compare hashes, cancel an active transfer and preserve an existing destination after failure. Test the actual FTP server's listing behaviour.
- Start TFTP only on the chosen interface/root, retrieve an octet file from a representative device, then stop it. Verify write requests and paths outside the chosen root fail. Devices fixed to UDP port 69 need an explicitly selected compatible port and host configuration; the app defaults to 1069.
- Transfer an encrypted workspace between macOS and Windows, unlock it and inspect saved profiles and recordings. Check external private-key paths on the destination device and approve host identity where required.
- Quit during a session, reconnect wait and transfer. Verify shutdown leaves no running worker, partial file presented as complete or unreadable recording.

Release evidence should distinguish passing loopback tests, offscreen rendering, interactive OS checks and real-device checks. The Early Access Beta still requires further feature and compatibility testing.

## Early Access Beta publication

The `v0.1.1-beta.1` release is explicitly marked as a GitHub pre-release. The app and README use the Early Access Beta label. Only that label and packaging/public documentation changed after the 0.1.1 functional verification above. Local machine recovery notes, saved vaults, recordings, screenshots and working environments are excluded from source control. Platform build archives are distributed as release assets.
