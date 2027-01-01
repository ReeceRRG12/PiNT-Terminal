# PiNT Terminal signing pilot

Adapted from PiNT Desktop 561ac3742f5e364a663b11c12cd4fc9a1a000cd6.
Keep the existing version for private testing only. Never replace published
assets or tags. This workflow has read-only repository permissions and no
release, publishing or website step.

## Before dispatch

After owner approval, protect main and review all workflows that can name the
dedicated **macos-signing-pilot** environment. Restrict deployments to the
branch main only, with no tags. Require ReeceRRG12 as reviewer, permit
self-review for the solo owner and disable administrator bypass. Verify these
settings before adding secrets. Stop if any protection is unavailable.
Environment protection is configured in GitHub separately from this YAML.

Use only environment secrets. Provision MACOS_CERTIFICATE_P12_BASE64
(single-line), MACOS_CERTIFICATE_PASSWORD, APPLE_TEAM_ID, APPLE_ID,
APPLE_APP_SPECIFIC_PASSWORD and PILOT_ARCHIVE_PASSWORD (separate, random,
at least 24 ASCII characters). Keep all values out of logs, chat and source.
Disable debug logging.

## Review and verification

1. ReeceRRG12 selects **Actions → Protected macOS signing → Run workflow** on
   main with its full reviewed commit SHA. Reruns are blocked. Inspect the
   source, runtime versions, build logs and candidate before approving the
   signing job for that same SHA. Logs, artifact metadata and the unsigned
   candidate ZIP are public. Use only public source and resources.
2. The Apple Silicon builder uses CPython 3.14.4, Qt Essentials and the
   Terminal spec. Hosted native libraries can differ from the local release
   runtime. Pilot warnings are a distribution block. Before any public build,
   reconcile the bundled libraries and notices, run
   `python scripts/check_macos_candidate.py` without `--pilot` on the exact build,
   and repeat the release checks with a newly approved version.
3. The fresh signer checks the candidate before importing the identity.
   The CPython and Qt Widgets app uses no JIT or WebEngine. Keep hardened
   runtime and library validation enabled with no exception entitlements.
   Approval permits two Apple submissions, the app in a temporary ZIP and
   its signed HFS+ disk image. Both must be accepted and stapled. Check the
   copied app after keychain cleanup through its five demo pages.
4. Download the encrypted artifact within one day, compare the outer SHA-256
   with the job log and open it locally. Check receipt.json against the
   approved SHA, run `shasum -a 256 -c SHA256SUMS.txt` inside and independently
   verify both tickets, signatures, Gatekeeper and a fresh quarantined install.
   Review any failure and Apple submission history before a new dispatch.

Only `PiNT-Terminal-<version>-macOS-arm64.dmg` is the Mac download. The
inner checksum file covers that DMG alone. A separately approved future
release also needs the normal Windows x64 EXE and combined SHA256SUMS.txt.
Keep the validation tarball and submission ZIP out of releases.
