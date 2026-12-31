# PiNT Terminal field test checklist

Start with what you've already tried. There is no need to run new tests. Record each result against the Terminal version you used, even if it's older than the one in the [validation matrix](VALIDATION.md).

Tick the checks you tried in your own copy. A tick means you tried the check. Record whether it passed, failed or was inconclusive in the [results template](#results-template). If you tried only part of a check, say which part. Leave untried checks blank.

## Connections and equipment

- [ ] **01 SSH.** Which login method worked (password, key or agent)? What happened on first host key approval, a changed key or a refused login?
- [ ] **02 Telnet.** Did login, cursor movement, paging, long output and resizing work on the device?
- [ ] **03 Serial.** Was console text readable in both directions? Did the port change after unplugging? Did manual reconnect avoid replaying input? Note the adapter, driver, baud rate, data bits, parity, stop bits and flow control.
- [ ] **04 Network reconnect.** After an interruption, did the right session resume without resending input? Did **Disconnect** stop retries?

## Two sessions and windows

- [ ] **05 Split A and B.** Could you tell the sessions apart, resize the columns, swap sides and reach **Disconnect**? Note whether the names were long or similar.
- [ ] **06 Keyboard and clipboard.** Did typing, paste and shortcuts reach only the focused terminal? Did Find and selection stay with the right session? Did typing in Find leave both terminals alone? Note your keyboard layout.
- [ ] **07 Pop out and dock.** While output was arriving, did both sessions stay connected as you moved and resized B? Did closing the separate window dock B? Could you find earlier text and reopen one continuous recording per session? Report gaps or duplicates only where you could check.
- [ ] **08 Physical displays.** Could you still reach the window and its controls after moving between monitors, changing scaling or disconnecting a display? Note each display's scale and which actions you tried.
- [ ] **09 Saved layout.** On reopening the workspace, did tabs and windows return disconnected and on screen, including with a monitor missing?
- [ ] **10 Quit and lock.** Did cancelling **Quit** or **Lock & close** leave the windows usable? After confirming **Lock & close**, was any private output still visible?

## Other workflows

- [ ] **11 PiNT Desktop handoff.** Record both installed app versions and whether you used SSH or Telnet. Did **Cancel** discard the request? Did **Connect** use the intended device and account? Note whether Terminal was closed, open or locked.
- [ ] **12 SFTP.** Did listings and file transfers work? Record the direction, any size or hash comparison and the result of any cancellation.
- [ ] **13 FTP.** Record the same details separately, including any listing issues.
- [ ] **14 TFTP.** Did the device retrieve the intended binary file from the selected folder? Note any checks of read-only access or stopping the server.
- [ ] **15 Workspace.** Did an encrypted backup open on the other platform? Were profiles and recordings readable? Note the source and destination operating systems. From 0.8.4, note whether you included recordings.
- [ ] **16 Installed app.** Did launch, ordinary user access, menus and clipboard work? A result for macOS 15.4 is useful if you have one.
- [ ] **17 Paste several lines (0.8.3 or later).** Did PiNT ask before sending? Did **Cancel** send nothing and **Paste** send every line once? It doesn't ask if the device takes pasted text as one block, so note if you saw no question.
- [ ] **18 Delete recordings (0.8.4 or later).** Did PiNT ask first and delete only what you selected? Could you still read the others? Note the size, the time taken and whether the disk was local, external or on a network. Deleting can't be undone, so use recordings you don't need.
- [ ] **19 Update.** Which version did you update from? Did your workspace open with its devices, logins, recordings and any saved layout?

## Results template

Copy the setup once per configuration. An approximate date is fine. Write `unknown` for missing details. Use A and B for devices.

```text
Terminal version and build (installed app or source):
Date and time zone:
OS version and architecture:
Device A model and firmware:
Device B model and firmware, if used:
```

Copy this block for each observation. Give separate results where devices or protocols behaved differently.

```text
Check number, device and protocol:
Action and relevant settings:
Expected behaviour:
Observed behaviour:
Outcome (passed / failed / inconclusive):
Evidence (first-hand recollection, dated note or sanitised reference):
If it failed, did it repeat? Was there a workaround?
```

Identify demos, simulated sessions and hosted tests separately. A physical display test using demo data confirms display behaviour only.

**Before sharing**, remove passwords, keys, client names, usernames, addresses, hostnames, serial numbers and private paths. Leave out raw logs, screenshots, recordings, captures and workspace files. Report suspected vulnerabilities [privately](../SECURITY.md).
