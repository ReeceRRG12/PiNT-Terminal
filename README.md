# PiNT Terminal

PiNT Terminal is a Python desktop app for macOS and Windows. It brings SSH, Telnet and serial sessions, encrypted recordings, a device vault and file transfers into one workspace.

**0.8.5 is in preparation.** It updates the bundled library notices and adds protected signing and notarization for the Apple Silicon app and disk image. The public downloads below remain at 0.8.4.

**Version 0.8.4** lets you delete recordings for good and leave them out of a workspace export.

- In **Recordings**, select one or several, from the full list or a search, and choose **Delete recording**. PiNT always asks first and keeps the recording of any open session.
- Deleted data is overwritten in the recordings file and cleared from its log. A file with a lot of unused space gets smaller.
- **Export workspace** asks whether to include recordings, so you can share a workspace without everything your devices have shown.
- Workspace and recording formats have not changed.

**Version 0.8.3** asks about a host key that has changed type, checks before pasting several lines and fixes five smaller issues from a security review. PiNT shows the saved and new fingerprints when a replaced switch has a different type of SSH host key, removes control characters from pasted text and refuses easily guessed passphrases for new workspaces. Names always appear as plain text, an interrupted transcript export is cleared at the next launch, FTP and SFTP downloads are marked as coming from another computer, and saved passwords are left out of printed profiles.

**Version 0.8.2** fixes five faults in narrowed panes, separate windows and restored sessions. Long lines stay inside a narrowed pane, a host key question opens over the window showing that session, and a restored tab still connects after you add another login for the same device. Output that arrives while a pane changes width keeps its scroll region, and closing a session frees its memory.

**Version 0.8.1** fixes 11 issues with session handling, window layout and saved logins. Repeated reconnects keep one worker, and a delayed paste or terminal reply cannot pass to a new connection. Each incomplete recording gets its own warning. Cancelling Quit keeps separate windows in place, new windows fit the available display area and **Dock all** keeps tab order. Pending output uses its original width, and restored sessions distinguish matching SSH logins and recheck the account before connecting.

**Version 0.8.0** adds two resizable groups of tabs, pop-out windows and an optional saved layout. A running session keeps its connection, encrypted recording, history, selection and Find when you move it. Tab numbers distinguish identical names, ampersands display correctly and the input marker follows keyboard focus. Saved layouts reopen disconnected.

**Version 0.7.6** accepts SSH and Telnet requests from compatible versions of PiNT Desktop, protects open workspaces and existing transcript exports, rechecks import destinations and handles short or cancelled downloads. It also corrects terminal cursor replies, character repeats and wide text edits.

**Version 0.7.5** protects newer workspace edits from an older window, checks recordings for missing rows during export and import, and applies the 20-second SSH agent timeout to the actual login requests.

**Version 0.7.4** fixes logins to devices that accept only one kind of password login or have only a DSA host key, logins held up by an SSH agent that does not answer, and Telnet sessions that reconnected after you logged out. Version 0.7.3 added older switches that offer only `diffie-hellman-group1-sha1`, `diffie-hellman-group-exchange-sha1` or CBC ciphers.

## Downloads

[Download the latest stable release](https://github.com/ReeceRRG12/PiNT-Terminal/releases/latest) or [view version 0.8.4](https://github.com/ReeceRRG12/PiNT-Terminal/releases/tag/v0.8.4).

- **macOS Apple Silicon** · Needs macOS 15.4 or later. Open [PiNT-Terminal-0.8.4-macOS-arm64.dmg](https://github.com/ReeceRRG12/PiNT-Terminal/releases/download/v0.8.4/PiNT-Terminal-0.8.4-macOS-arm64.dmg), drag `PiNT Terminal.app` to Applications, then open it.
- **Windows x64** · Download and run [PiNT-Terminal-0.8.4-Windows-x64.exe](https://github.com/ReeceRRG12/PiNT-Terminal/releases/download/v0.8.4/PiNT-Terminal-0.8.4-Windows-x64.exe). This standalone executable includes Python and its runtime.

The Windows executable is unsigned. The Mac app uses an ad hoc signature and is not notarised. Finish active sessions and close an earlier version before opening the same workspace in this release. Platform coverage and remaining feature limits are documented below.

Existing devices keep their saved credentials when upgraded. Workspaces containing saved serial devices require 0.6.0 or later. Export a backup before adding a serial device if you need to return to an older app.

## Run

Use Python 3.12 or newer. The declared minimum is Python 3.11; execution is currently verified with Python 3.14.4 on macOS and 3.14.8 on Windows. Python 3.11 has not been verified. Current Qt wheels determine the minimum supported operating system version, which is 15.4 on macOS. Testing so far has been on newer versions.

macOS:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pint_terminal
```

After setup, double-click `Launch PiNT Terminal.command` or run the module command above.

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[test]"
.venv\Scripts\python.exe -m pint_terminal
```

After setup, double-click `Launch PiNT Terminal.bat`.

For a disposable visual preview with example hosts and no automatic network connections:

```sh
python -m pint_terminal --demo
```

## Compare two sessions in 0.8.0

Open two SSH, Telnet or serial sessions. In **Terminal sessions**, choose **Split right** on the tab you want on the right. You can also right-click a tab. Drag the divider to resize the columns. Each side has its own tabs. Drag tabs to reorder them, use **Move left** or **Move right** to send one across, or **Swap sides** to exchange both groups. Moving or closing the last tab on one side collapses that side.

Check the tab number, device address and connection state before typing. Hover over a shortened name or address for the full text. The highlighted **INPUT** badge and terminal border identify the connected keyboard target. **FOCUS** means a control, search field or disconnected view has focus. Click inside a connected terminal to type or paste. If no terminal has clear focus, PiNT sends no keyboard or clipboard input. It never broadcasts to both sessions. Before pasting several lines at an ordinary prompt, PiNT asks first, because each line can run as it arrives. **Show Details** lists them. **Find** and selections stay with their session. In narrow panes, right-click for **Select all**. Widen a pane to see the end of a long earlier row. Find and copy can still reach it until the device rewrites that row.

### Move a session to another display

Choose **Pop out** and move the window to the other screen. **Dock back** or the window's close button returns the same session to its original group, or the remaining group if that side closed. Moving a session does not reconnect, resend commands or start a new recording. To end it, choose **Close session** and confirm disconnection. **Disconnect** leaves the tab and history open.

The **Windows** menu in the main window can show or dock any separate window. Use **Dock all** if all your sessions are elsewhere. PiNT checks the available display area when a monitor disappears or its scale changes. **Lock & close** in the main window covers all sessions. Wait for any active file transfer to finish first. Cancelling the disconnect or workspace save prompt leaves the windows and connections in place. If the final recording update fails after you approve disconnection, cancelling keeps the windows open. Use **Reconnect** on any stopped sessions.

In 0.8.1, **Save a copy** and **Close anyway** in a workspace save prompt apply only to the workspace. Check each separate **Recording not finished** warning before closing. A copy of the workspace does not include recordings.

| Action | macOS | Windows |
| --- | --- | --- |
| Split or move the current tab across | Cmd+Shift+M | Ctrl+Shift+M |
| Focus the other column | Cmd+Shift+J | Ctrl+Shift+J |
| Swap sides | Cmd+Shift+S | Ctrl+Shift+S |
| Move the divider | Cmd+Shift+Left or Right | Ctrl+Shift+Left or Right |
| Previous or next tab in this column | Cmd+Page Up or Page Down | Ctrl+Page Up or Page Down |
| Pop out or dock back | Cmd+Shift+O | Ctrl+Shift+O |
| Close the current session | Cmd+Shift+W | Ctrl+Shift+W |

### Save an arrangement

Choose **Save layout** to take a snapshot in the encrypted workspace. Save again to replace it. **Forget layout** removes the snapshot and leaves the current sessions alone. Without a snapshot, PiNT keeps the usual window size and last page.

On the next unlock, PiNT restores the columns, tab order, selected tabs and window positions as disconnected placeholders. Check the displayed device and choose **Connect** on each one you want to use. PiNT reads the current saved device and uses the usual SSH host key checks. A removed device or one-off quick connection, including a Desktop request, gets an unavailable slot. Open it again from the vault or make another quick connection.

In 0.8.1, if two SSH profiles have the same name, group and address, check the username, credential source and port. If these still look identical, give the devices different names in the vault. The same check applies when you choose a saved login for a PiNT Desktop request. Passwords and key paths stay out of the labels and the layout.

The layout contains device references and positions only. It excludes credentials, terminal output, typed commands and search text. Encrypted workspace backups include the snapshot. To keep imported layouts manageable, a saved layout can contain up to 128 tabs per side and 32 separate windows.

### Try it without hardware

Run `python -m pint_terminal --demo --page 1` from the project environment. The disposable demo opens two tabs and generates 160 numbered lines at each end over about 20 seconds.

1. Choose **Split right** on B and watch the A and B counters advance independently.
2. Choose **Pop out** on B, resize the window, then choose **Dock back**. With just A left, B returns to the same tab strip. Choose **Split right** to see both again.
3. Find `B-0007` in B. Select A and find `A-0007`. Check both transcripts under **Recordings** once the counters reach 0159. The demo has no live input or network connection.

## Open from PiNT Desktop in 0.7.6

This needs a version of PiNT Desktop that can send the request. Open the Windows EXE once so Desktop can find it. If you move the EXE, open it again in its new location. On macOS use the PiNT Terminal app bundle.

An SSH or Telnet request opens a confirmation window in the first running copy of Terminal. If Terminal is closed, it starts with the usual workspace chooser. Only the latest request waits while you unlock. You can still start Terminal normally to open a different workspace in a separate window.

Check the address and port, especially for devices discovered on the network. SSH starts with manual login. To use saved credentials, choose the group and device with the matching address and protocol. A saved device uses its own port. Telnet is unencrypted and login is interactive. **Connect** opens a session without adding a device to the vault. **Cancel** discards the request. Sessions use the usual recording and SSH host key checks.

From source, pass the protocol and one IP address as separate arguments. IPv6 can include an interface scope.

```sh
python -m pint_terminal --connect ssh 192.0.2.10
python -m pint_terminal --connect telnet fe80::10%en0
```

## Application updates

If you are running 0.6.0 or earlier, download the latest release manually using the links above. From 0.7.0 onwards, PiNT can check for and download stable versions.

Open **Settings → Check for updates** to compare the installed version with the latest stable [GitHub release](https://github.com/ReeceRRG12/PiNT-Terminal/releases/latest). If a newer compatible version is available, review its release notes and choose **Download update** or **Not now**.

**Check for updates on launch** is off by default. Enabling it saves a preference on this computer, separate from your encrypted workspace. The check runs in the background while you choose a workspace. A newer release adds **View update** to the welcome screen or the workspace status bar. An offline launch remains quiet. Demo mode skips launch checks. A manual check works even when launch checks are off.

PiNT checks GitHub over HTTPS without sending workspace or credential data. It selects the Apple Silicon DMG or Windows x64 EXE for the running build. Downloads start only when requested. **Cancel** stops the transfer. PiNT verifies the size and SHA-256 of the staged file against GitHub's release metadata and applies macOS quarantine or Windows Mark of the Web before saving it in **Downloads**. Existing files keep their names and contents. A volume without hard links or the required security metadata cannot receive an in-app update.

**Installation is manual.** Use **Show in Finder** or **Show in Explorer** to locate the verified file. Finish sessions, back up your workspace and quit PiNT before installing. Follow the operating system's security prompts. The checksum verifies file integrity against GitHub. Publisher signing is still pending. PiNT never launches the download, replaces the running app or changes your workspace during an update check or download.

## Serial consoles in 0.6.0

For a one-off connection, plug in the USB console cable or USB-to-serial adapter. Open an unlocked workspace and choose **Serial quick connect** at the top of **Vault**. No group or saved device is required.

1. Choose the local **Serial port**. Use **Refresh** if you plugged the adapter in after opening the form. Look for a name such as `/dev/cu.usbserial-…` on macOS or `COM7` on Windows. If the port is missing, check the cable, the operating system's device list and the manufacturer's driver.
2. Select a **Profile** or adjust the baud rate, data bits, parity, stop bits and flow control. You can type a custom baud rate if the adapter supports it.
3. Choose **Connect**. Press Return if the console is waiting for input. Login is interactive. PiNT records console output in the encrypted workspace, including any input echoed by the appliance.

The [Ruckus ICX 7150 USB-C](https://docs.ruckusnetworks.com/prod/ruckus-docs/icx7150-installguide/%24/Establishingafirst-timeconnectiontotheconsoleportGUID-9FB7FB94-16E9-4FB8-8BBB-8B1BDD9B7E797en-US) and [Cisco Catalyst 9300 USB](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/hardware/install/b_c9300_hig/Configuring-a-switch.html) profiles use the documented defaults of 9600 baud, 8 data bits, no parity, 1 stop bit (8N1) and no flow control. The Keyspan profile is a 9600 8N1 starting point. Match the appliance at the far end of the adapter. Generic 38400 and 115200 8N1 profiles are also available.

Use **Save as…** beside **Profile** to name and save the five settings, even with no adapter connected. Profiles move with your encrypted workspace. Select the local port separately each time. To update a custom profile, save under its existing name and confirm replacement. The bin button removes a custom profile. Built-in profiles are read-only.

To remember the port as well, choose **New device** and set **Protocol** to **Serial**. Use a separate device if you want to keep the switch's SSH connection too. Each saved device keeps its own copy of the settings. Changing a profile leaves existing devices and open tabs unchanged.

Reconnect is manual because a port name can be reassigned. Check the adapter before reconnecting. If the name changes, edit the device and open a new tab, or start another quick connection. PiNT opens only ports reported by the operating system, sends no stored credentials and does not replay keystrokes. Serial sessions use UTF-8 text and leave automatic terminal status replies off.

## Appearance and navigation in 0.5.0

Open **Settings** at the foot of the sidebar, or press **Cmd+,** on macOS or **Ctrl+,** on Windows. Pick **PiNT Midnight**, **Iris**, **Ember** or **Daylight** to update the interface and open terminals immediately. **Reduce motion** switches off the moving navigation marker and animated vault expansion. **Ask before pasting several lines** turns that question off or back on. Where Qt provides a system preference, PiNT uses it until you make a choice.

These preferences stay on this computer and apply across workspaces. Demo changes last only until you quit.

In **File transfer**, each pane has its own **Back** button. It revisits folders you successfully opened, including folders reached by typing a path. **Up** goes to the parent of the remote folder. Changing the device clears its browsing history.

On a successful FTP or SFTP download, PiNT goes to the folder you chose in the save dialog and selects the file. Use **Show in Finder** on macOS or **Show in Explorer** on Windows to locate it. **Open file** opens a selected local file with its default application. Nothing opens automatically. PiNT marks each download as coming from another computer, so macOS or Windows can warn you before opening it. Some disks cannot hold the mark. Only open files you trust. A name beginning with a dot can still be hidden in Finder.

### Queue multiple files

In **File transfer**, use Shift for a range or Cmd on macOS and Ctrl on Windows for individual rows. Select files in one pane and choose **Upload** or **Download**. Uploads use the displayed remote folder. Multi-file downloads ask for one local folder. A single download retains Save As. PiNT checks each replacement separately.

Open **Queue** to see per-file progress. Select an entry to cancel it or to retry a failed, skipped or cancelled file from the beginning. **Cancel all** stops the current transfer and cancels waiting items. **Clear finished** removes inactive entries. Work runs one file at a time in this workspace session. Keep the same device and remote folder selected. If the destination or credentials change, review the files and queue them again.

### Search all recordings

In **Recordings**, enter text and choose **Search all**. Search checks the readable recorded output across devices in the current workspace. Commands are searchable when echoed by the device. Each matching recording shows its device, start time and first matching line. Select a result to jump to the match, then use **Next** or **Previous** for further matches in that session. **Stop** ends the scan. Clear the search field to return to the complete list.

Search is literal and case-insensitive. PiNT reads encrypted recordings in batches without creating a plaintext index. Large archives may take time to scan.

### Delete recordings

In **Recordings**, select one recording, or several with Shift for a range or Cmd on macOS and Ctrl on Windows for individual rows. Then choose **Delete recording**. PiNT always asks first, and deleting cannot be undone. The list shows the newest first, so a range is an easy way to clear old recordings.

It works on search results too. If a device printed a password, search for it and delete the recordings that contain it.

A recording is kept while its session is open, so close the tab first. Exports, transcripts and backups you have already made keep their copies.

## Included

- A searchable vault of groups and devices, with SSH, Telnet, Serial, FTP and SFTP profiles and tags. Each group can store a standard username, password and SSH key path for network devices.
- Two groups of terminal tabs and separate windows with ANSI colour, cursor movement, alternate screens, keyboard input, selection, copy and paste.
- Disk-backed terminal scrollback with no fixed historical row limit. Only the active screen and visible historical rows are kept by the renderer. Available disk space is the practical limit.
- Encrypted output recordings which remain readable after disconnecting or restarting the application. Raw transcripts can be exported explicitly.
- Permanent deletion of recordings, one or several at a time, from the full list or search results.
- Select all and Find in terminal sessions and recordings, using Cmd+A/Cmd+F on macOS or Ctrl+A/Ctrl+F on Windows. Search covers terminal scrollback or the complete selected recording, with Previous/Next and wrapping navigation.
- SSH keepalives, cancellable reconnect backoff and manual reconnect. Automatic reconnect stops when the login fails, the device does not open a terminal or it ends the session, so a saved password is not sent again and again. Input is never queued for replay across connections.
- SSH password, unencrypted private-key file and SSH-agent authentication. A key chosen for a device is tried first, then its saved password or, if it has none, the keys in your SSH agent. With no chosen key, a saved password is tried before any keys. If a device refuses that password but accepts a key, PiNT tries keys first for it until you close the app. A refused password is sent only once per connection. If the device offers a second kind of password login, PiNT tries that when you reconnect. PiNT waits up to 20 seconds in total for the SSH agent to bind the session, list its keys and sign the login. If the agent times out, PiNT continues with any remaining login options. PiNT uses only the settings saved for each device and does not read `~/.ssh/config`. For older devices, it also accepts DSA host keys, SHA-1 signatures, `diffie-hellman-group1-sha1`, `diffie-hellman-group-exchange-sha1` and CBC ciphers, but only as a last choice. Unknown keys require fingerprint approval. Changed keys show the saved and new fingerprints and require explicit approval before replacement. Revoked keys remain blocked.
- Show/Hide password controls in group and custom-device settings. Passwords start masked and remain encrypted in the workspace.
- Dual-pane local/remote browsing, queued uploads and downloads, new remote folders, progress and cancellation. Click the Modified column to sort by date in either direction. Downloads use a temporary file and replace the destination only after success. When FTP or SFTP reports a positive size, PiNT refuses to replace the local file with a shorter download. A file that is still growing, such as a live log, is saved over SFTP up to the size it had when the download started.
- A manually started, read-only TFTP host serving a selected folder. Defaults to localhost on UDP 1069. Files outside the root and symbolic links are rejected.
- Portable encrypted workspace export/import, including profiles, trusted host keys, window settings and, if you choose, recordings.

## First use

1. Create an encrypted workspace and choose a passphrase of at least 12 characters. Four or more unrelated words work well. PiNT refuses common choices, such as `password` followed by numbers.
2. For a one-off console use **Serial quick connect**. To save a device, choose **New group** for a site or project, then **Add device to group**. Choose the protocol and enter the network or serial details.
3. New network devices select **Use group credentials**. To override the defaults, edit the device and choose **Custom credentials**. Select a device and connect. For the first SSH/SFTP connection, verify the fingerprint before approving its key. Telnet and serial login remain interactive.
4. Revisit completed output under **Recordings**. It is paginated by received chunks; the readable view interprets backspaces, carriage returns and line-editing controls, and hides formatting/control strings. Export retains the original text stream and control sequences.
5. Use **Export workspace** to create a `.pintbundle`. PiNT asks whether to include recordings. Import it on another device using the same passphrase.

Use **Lock & close** to disconnect, save and close the application. Reopening requires the workspace passphrase. PiNT restores the window size and selected section unless you saved a terminal layout. If the workspace cannot be saved, for example because its drive was removed, you can save a copy of your devices and settings elsewhere or close anyway. Saved profiles move between devices; live network connections and remote shell processes do not migrate.

Use **Find** to search literal text without matching case. Enter finds the next match, Shift+Enter the previous match and Esc closes the search bar. Terminal search matches within rendered rows, including disk-backed history; alternate-screen applications search their current screen. Physical Ctrl+A and Ctrl+F on macOS remain available to the remote shell. Option types the characters on your Mac keyboard layout, such as `#` on a UK keyboard, rather than acting as Meta. **Select all** includes the full terminal buffer or the entire selected recording. A line that wrapped at the window edge is copied as one line. Recording copy produces readable text across every page; **Export raw transcript** preserves the original control sequences. Search and recording copy run incrementally and can be cancelled; copying an entire transcript still requires enough memory for the clipboard text.

Uploads check the current destination before starting. A confirmed file conflict asks **Replace remote file?**, defaulting to **No**; new files do not show an overwrite warning. Failed checks prevent the upload. Directories, SFTP symbolic links and FTP links identified by the server are refused. SFTP uses exclusive creation for new files. FTP has no portable atomic create operation for a specified name, so another client creating a file after the final check can still cause a conflict. Older FTP servers may not identify links or supply modification dates; missing dates display **Unknown** and sort last.

A remote link shows as **Link** when PiNT does not know where it leads. Double-click it to open a linked folder. FTP links are only checked when opened. SFTP links are checked while listing, for as long as the server keeps answering. Remote names that are not UTF-8 are shown as Western European text, and can be opened and transferred.

Group credentials apply as a complete set, including blank fields. Custom credentials also form a complete set: a blank custom password or key never falls back to the group. Changing a group updates the defaults used by new sessions and file operations. Existing terminal tabs keep their connection details through reconnects; open a new tab to use updated credentials. Move a device by changing its group in **Edit device**. Groups can be renamed, and empty groups can be deleted.

To view a saved password, open **Edit group** for shared credentials or **Edit device** for custom credentials, then choose **Show** beside the password. Choose **Hide** to mask it again. Closing the form masks the password; revealing it does not change its value.

When a switch's SSH host key changes, even to a different type of key, PiNT displays the saved and new fingerprints. Verify the new fingerprint before choosing **Replace key**. **Cancel** preserves the saved key and leaves the connection blocked. Approval saves the replacement in the encrypted workspace before reconnecting the terminal. For SFTP, connect again after approval to retry the file operation. The prompt supports PiNT's individual host entries; imported shared patterns or authority trust require separate management and remain blocked.

Older workspaces open with their existing device credentials preserved as **Custom credentials**. Select **Use group credentials** for devices that should share the defaults. On first save, the app keeps an encrypted copy of the original vault before upgrading its format. Upgraded workspaces and their exports require version 0.2.0 or a later compatible release; published 0.1.1 cannot open them. Recordings retain their existing format.

The original vault copy is saved beside the workspace as `name.v1-backup.pint`, with a numbered suffix if that name already exists. To return to an older app, close PiNT and preserve the upgraded files separately, then restore that copy under the original workspace filename beside its unchanged `.sessions.sqlite` file. This restores the pre-upgrade device settings; subsequent group and device edits are only in the upgraded vault.

## Data and security model

A workspace has two adjacent files:

- `name.pint`: AES-256-GCM encrypted groups, device profiles, passwords, trusted host keys and settings. Its key is derived with scrypt using a random salt and fixed bounded parameters.
- `name.sessions.sqlite`: encrypted session metadata, received text, events and rendered historical rows. SQLite exposes opaque identifiers and row ordering, not plaintext host names or output.

Workspace saves use atomic replacement. Recording writes use SQLite WAL and full synchronous commits, batched per received rendering chunk. Raw output is persisted in the transport thread before GUI rendering. Recording failures stop the session. Keep both files in place while the workspace is open. Choose a separate destination for exports and downloads. PiNT refuses to replace the open workspace, its recordings or SQLite working files. If the recordings file is moved, renamed or deleted, sessions stop so that no output goes unrecorded. The recordings file is locked while a workspace is open, so a second copy of PiNT on the same computer cannot open that workspace.

If the vault changes while PiNT waits for the lock, open it again to load the latest changes. PiNT also checks the vault before saving. If a different version has taken its place, **Save a copy** lets you keep the devices and settings from the open window separately. That copy has no recordings.

There is no cloud service or passphrase recovery. Back up exported bundles and keep the passphrase separately. Bundle imports are limited to 8 GiB of recordings and 16 MiB of workspace data. Live history has no corresponding limit. Large archives are exported and imported synchronously. PiNT checks the destination again after verification, before installing the imported files.

PiNT checks each recording for unreadable data and gaps in the sequence of output, events and scrollback rows. Export lists affected recordings and leaves them in the original workspace. Import refuses a bundle with these gaps. A missing final row alone leaves no gap to detect because the format stores no final row count.

Deleting a recording overwrites it in the recordings file and clears it from the SQLite log. If PiNT is stopped just as this finishes, the log is cleared the next time the workspace is opened and closed. If it is stopped earlier, the recording stays in the list as **Partly deleted** and can be deleted again. An SSD can keep old blocks for a while, but recordings are always encrypted. The file gets smaller when at least 16 MB and a tenth of it is unused and no session is open. Until then, new recordings use that space. Deleting needs a few megabytes of free disk space.

Private key files are referenced by path and are not embedded in exports. Re-select them on another device or use its SSH agent. Trusted keys are encrypted in the workspace and are only held in memory while the app is open.

Typed input is not recorded separately. Any text echoed by the remote device, including a password or secret which it prints, is part of the recording. Raw transcript exports are deliberately unencrypted. PiNT writes each transcript in a private temporary folder beside the destination and replaces the destination only when the export succeeds. If PiNT is stopped part way through, the next launch deletes that folder. Telnet, FTP and TFTP do not encrypt network traffic.

## Current limits

- Release validation covers macOS Apple Silicon and Windows x64, using synthetic workspaces and loopback services. The Windows release workflow pins the runtime to match the bundled notices and checks the standalone executable before upload. Native Windows ARM64, Intel macOS and conventional Windows x64 hardware remain unverified. On real equipment, only SSH from a Mac has been checked, with a Cisco switch and a Ruckus switch in 0.8.3 and a Ruckus switch and an HP switch in 0.8.4. See `docs/PLATFORM_ACCEPTANCE.md` and the release notes for version-specific evidence.
- The terminal is based on pyte with additional alternate-screen and history handling. It is not a full xterm implementation, and ignores control sequences it does not support. Mouse reporting, complex IME behaviour, terminal graphics and full Unicode/reflow compatibility are not claimed.
- The recording reader is a paged CLI transcript, not a full-screen or timed replay. Page boundaries may repeat the unfinished line as context. Opening a late search match in a very large recording can take a few seconds while earlier control state is reconstructed. Pages already passed then open quickly. New recordings save the terminal width, so commands that wrapped at the window edge read correctly. Recordings made with 0.7.1 or earlier have no saved width, so long commands in them can look garbled. Preview lines are bounded to 16,384 display columns and 64 code points per cell. Longer lines are split and marked, or cut short and marked in recordings with no saved width. Raw output remains intact. Find and Copy use this readable representation. PiNT never deletes old recordings by itself.
- Reconnect creates a fresh remote session. It cannot restore a lost shell process; use a remote multiplexer when that is required. Telnet cannot reliably distinguish logout from a device closing the connection, so PiNT treats both as the end of the session. It does the same when the connection resets while you are typing and the device is responding. Automatic reconnect covers lost connections and is a per-profile choice.
- Serial profiles depend on the operating system exposing a serial port. Tests use virtual or simulated ports. Physical USB adapters and specific appliances still need hardware checks.
- SSH MFA prompts, encrypted private-key passphrase prompts, a shared identity/keychain UI, jump hosts, forwarding and snippets are pending.
- The queue runs serially and is not saved across launches. If a login is refused, the files still waiting are cancelled. New batch downloads use a hard link to prevent replacing a file created during transfer. On volumes without hard-link support, use single-file Save As. Remote rename/delete UI, recursive transfers, resumable transfers and FTPS are pending. SFTP operations time out after 120 seconds without progress; FTP sockets have a 30-second timeout. Cancelled uploads may leave an incomplete remote file.
- TFTP currently supports octet-mode downloads with 512-byte blocks, retries and concurrent clients. It has no upload mode or negotiated block-size support. Serving a LAN requires selecting its interface address and allowing appropriate UDP traffic. The app does not request elevation for UDP 69.
- Automatic vault locking, passphrase rotation, editing one workspace from two computers at once and signed installers are pending.

## Contributing

PiNT is an actively developed, open-source toolkit for network engineers. Your reports help us improve Terminal’s reliability and check how it works on real equipment.

If you suspect a security vulnerability, **[report it privately on GitHub](https://github.com/ReeceRRG12/PiNT-Terminal/security/advisories/new)**. Keep the details out of public issues.

Use [GitHub Issues](https://github.com/ReeceRRG12/PiNT-Terminal/issues) to report a bug, share sanitised field-test results or offer constructive feedback. Include the Terminal version, operating system, device model and connection type where relevant. For bugs, give the steps to reproduce the problem, what you expected and what happened instead.

The [validation matrix](docs/VALIDATION.md) shows what we’ve tested and where we still need field reports. Use the [field test checklist](docs/FIELD_TEST_CHECKLIST.md) and copy the [results template](docs/FIELD_TEST_CHECKLIST.md#results-template) to record what you observed with the version you used.

Keep credentials, secrets, client and network identifiers, raw transcripts and sensitive captures out of reports.

## Verify and package

```sh
python -m pytest -q
python -m pint_terminal --demo --screenshot artifacts/hosts.png
python -m pip install -e '.[build]'
python -m PyInstaller --noconfirm --clean --distpath dist/0.8.5 "PiNT Terminal.spec"
```

On Windows, use `"PiNT Terminal Windows.spec"` in the packaging command to build the self-contained EXE. The original specification produces a macOS app bundle or a Windows folder build. The manual validation workflow produces validation archives. The separate Windows release workflow uses CPython 3.14.8 x64 and `requirements-verified-windows.txt`, verifies the runtime against the bundled notices, and produces a tested EXE artifact for explicit release publication.

For a future stable update, keep `pyproject.toml` and `pint_terminal.__version__` aligned. For version `X.Y.Z`, use tag `vX.Y.Z`, a release description, `PiNT-Terminal-X.Y.Z-macOS-arm64.dmg`, `PiNT-Terminal-X.Y.Z-Windows-x64.exe` and `SHA256SUMS.txt`. Confirm each uploaded asset's byte count and GitHub `sha256:` digest against the local package and checksums. The app reads [GitHub's latest release API](https://docs.github.com/en/rest/releases/releases#get-the-latest-release) and requires a unique matching asset with complete metadata. Drafts, pre-releases, suffixed tags and versions at or below the installed version do not produce an offer. No separate update feed or token is needed.

Tests use temporary workspaces and local loopback servers, with no production-device access. Qt tests run offscreen. Build on each target operating system; PyInstaller is not a cross-compiler. Build from the saved specification to retain the app identifier and version metadata. The macOS development bundle is not a notarised distribution release. [GitHub verification passed on macOS and Windows with Python 3.12](https://github.com/ReeceRRG12/PiNT-Terminal/actions/runs/40095170700) for the initial beta source.

`requirements-verified-macos.txt` and `requirements-verified-windows.txt` list platform-specific pins, including optional packages. See the platform acceptance record for completed checks. `pyproject.toml` defines the application dependencies. The runtime uses Qt Essentials and does not require a browser engine.

Planned work and platform verification are recorded in [the backlog](docs/BACKLOG.md) and [platform acceptance](docs/PLATFORM_ACCEPTANCE.md).

## Implementation references

The native shell uses [Qt for Python](https://doc.qt.io/qtforpython-6/). Networking uses [AsyncSSH](https://asyncssh.readthedocs.io/en/latest/) and [telnetlib3](https://telnetlib3.readthedocs.io/). Local console access uses [pySerial](https://pyserial.readthedocs.io/en/stable/pyserial_api.html) and its [port discovery tools](https://pyserial.readthedocs.io/en/stable/tools.html). Terminal parsing builds on [pyte](https://pyte.readthedocs.io/en/latest/api.html). PiNT styling was checked against the existing PiNT Desktop theme.

## Licence

PiNT Terminal is available under the [MIT Licence](LICENSE). You can use, modify and redistribute it, including commercially. Keep the copyright and licence notices with any copy or substantial portion of the software.

Third-party components retain their own licences. The source and packaged downloads include the [third-party notices](third_party/README.md).
