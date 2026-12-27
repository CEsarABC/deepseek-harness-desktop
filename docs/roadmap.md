# Roadmap

Status: v0.3 and v0.4 released (0.3.0 and 0.4.0); 0.4.1–0.4.3 follow-ups
released · current release: v0.4.3 ·
last updated: 2026-12-27

DeepSeek Harness Desktop is a native Linux shell for DeepSeek Harness. This
roadmap covered releases **v0.3** and **v0.4**, both now implemented. Anything
under "Later" remains deliberately out of scope for those releases.

## Principles

- Keep the shell thin: show the real DSH Web UI in GTK/WebKitGTK; do not build a
  second frontend.
- Do not reimplement capabilities DSH already ships. Prefer configuring,
  surfacing, or linking to them.
- Keep the memory and dependency footprint small; no Electron/Chromium and no
  heavy new runtimes.
- Local by default: loopback only, no telemetry, no data collection, no
  privileged operations.
- Every change should be testable without a display where possible, and keep the
  existing test suite green.

## What DSH already provides

These exist upstream and should be used rather than duplicated. Some are
opt-in bundles or experimental plugins.

- Sessions, workspaces, the agent loop, tools, files, terminals and the browser
  sidebar.
- Providers, models, credentials and account menus.
- The plugin market / Discover tab and custom plugin indexes.
- Automations and scheduled reminders.
- Remote connection: one-time links, QR login, device pairing and management.
  (Shipped in the Web bundle; it needs the Host to be reachable at a non-loopback
  address and configured for that address.)
- Experimental voice input, including a local SenseVoice speech-to-text provider.
- Session sharing ("Liveshare") and `dsh headless "task"` one-shot mode.
- `dsh web` options for remote serving: `--host` (one concrete local address,
  never a wildcard), `--public-url`, `--trusted-host`, and `--tls-cert` /
  `--tls-key`.

## v0.3 — Make it easy to start, easy to keep running

Goal: a Linux user can install the app, open it, and keep DSH available without
reading the README or running `install.sh --with-service` by hand.

### 1. First-run setup and `--doctor`

Add a first-run setup flow and a terminal-friendly dependency report.

**Deliverables**

- `dsh-desktop --doctor`: checks prerequisites, prints one check per line with a
  pass/fail result and an actionable fix, and exits 0 when required checks pass,
  nonzero otherwise.
- A first-run setup screen that appears when a required runtime piece is missing
  or the app has never run successfully. It should show the checks, copyable
  distro-specific commands, Retry, and Continue when ready.
- `--doctor --json` (or similar) for support reports, with tokens redacted.

**Checks**

- Python 3.10 or newer.
- PyGObject, GTK 3 and WebKitGTK 4.1 importable.
- `dsh` resolvable (reuse `host.resolve_dsh`) and `dsh --version` succeeds.
- Node.js present (DSH is a Node CLI).
- User systemd manager available (warning only).
- Optional: start the configured profile on an ephemeral port, wait for the
  launch URL, then stop it. This check must never touch the canonical 3088 Host
  and must never print a token.

**UX notes**

- A missing GTK/WebKit install means a GTK setup window cannot be shown.
  `main.py` already prints installation hints; add the same hints as `--doctor`
  output and make the launcher surface a visible error when possible (for
  example via `zenity`, `kdialog` or `xmessage` when present), plus a log
  location. Never fail silently.
- Suggest commands per distro (Fedora, Debian/Ubuntu, Arch, openSUSE when
  verified) based on `/etc/os-release`; otherwise print the generic docs.
- Do not run `sudo` or install system packages from the app. If `dsh`/Node is
  missing, show the command; an explicit "Install with npm" button may be added
  later after review.
- Do not change DSH profiles or credentials. Model/provider login stays in DSH's
  own Settings UI.
- Redact launch URLs and tokens from all doctor and setup output using the
  existing helpers in `host.py`.

**Acceptance**

- Unit tests cover the pure checks, the distro/package hint mapping, exit codes
  and redaction.
- With a missing `dsh`, `--doctor` names it and prints a fix; the first-run
  screen guides the user and updates after Retry.
- With all requirements present, `--doctor` exits 0 and (when the optional Host
  check runs) confirms the Host starts.
- CI stays green.

**Non-goals:** installing packages or DSH automatically, provider/model
onboarding, a browser-less diagnostics UI.

### 2. Background host at login, managed from the app

The background Host already exists (`dsh-desktop-host.service`, installed by
`install.sh --with-service`). Make it discoverable and adjustable from the app.

**Deliverables**

- A "Background host" area in the app (menu and/or settings/diagnostics) showing
  not installed, installed but stopped, or active (with port/state).
- Enable / disable / restart controls that install the same user unit, enable it
  and start it, or stop/disable it. No root.
- "Start the background host at login" is the same as enabling the user unit. It
  starts with the user systemd manager at login and keeps the Host alive after
  the window closes. Document `loginctl enable-linger` for running without an
  interactive login.
- Optional: "Open the desktop app at login" (XDG autostart) with a
  minimized/background option. This is only useful once a tray indicator exists;
  v0.4 adds that. In v0.3, keep GUI autostart out, or make it explicit that
  closing the window quits the shell while the Host service keeps running.
- Prefer extracting the unit render/install/start/stop logic from `install.sh`
  into a small Python module used by both `install.sh` and the app, so the
  behavior cannot drift. Keep the current unit template and test both paths.

**UX notes**

- Explain the two lifetimes clearly: the window can close; the Host survives only
  when the background service (or an externally attached Host) is running.
- If the service fails to become ready, show the systemd commands to investigate,
  as `install.sh` does.
- Do not silently stop a Host the user started elsewhere. Restart/stop only the
  managed unit.

**Acceptance**

- Enabling in the app creates/enables/starts the user unit and the Host becomes
  ready; disabling stops and disables it.
- Tests mock `systemctl` and cover enable/disable/restart and unit rendering; the
  installer tests still pass.
- No behavior change unless the user explicitly enables the service.
- The app remains usable on systems without systemd (shows an informative
  message).

### 3. README guide: use DSH from your phone

Document DSH's own Remote connection instead of adding a second remote server.

- Explain the Settings → Remote connection panel: one-time login link, QR login,
  pairing requests and device management.
- Explain the Host requirements: a reachable non-loopback address,
  `dsh web --host <address>` (wildcards are rejected), `--public-url`,
  `--trusted-host`, and TLS via `--tls-cert`/`--tls-key` or a TLS-terminating
  reverse proxy. Give a Tailscale/HTTPS example.
- Warn clearly: plain HTTP sends credentials unencrypted; do not expose the Host
  to the public internet; approve pairing requests; prefer a VPN or reverse
  proxy.
- Keep loopback as the default in the app.

**Acceptance:** the guide is accurate against DSH `0.3.0-rc.4` and the app's
defaults still bind loopback.

## v0.4 — Feel like an always-on desktop assistant

Goal: the app feels present even when the window is closed: notifications, tray
access and a curated way to add useful DSH plugins.

### 1. Optional tray/indicator

- Add an opt-in tray icon with Open, Restart background host, Stop background
  host, Open Host in browser and Quit.
- Support GNOME/KDE/Xfce/Wayland as far as the desktop allows. GNOME requires an
  AppIndicator extension; do not treat the tray as guaranteed. Prefer a
  StatusNotifierItem implementation (for example libayatana-appindicator) with a
  graceful fallback when it is unavailable.
- Consider "close to tray" and a "start minimized at login" option only when the
  tray is available.
- Keep the current window-close behavior when the tray is off: a background Host
  service still survives; a managed Host stops with the app unless the service is
  enabled.

**Acceptance:** the tray works on at least one supported desktop and fails
gracefully on GNOME without the extension; menu actions drive the existing
host/service functions; tests cover the action model and dependency absence.

### 2. Native notifications and approvals

Two layers, because the Python shell is not running when only the systemd
background Host is active:

- **Shell (window open):** handle WebKitGTK's `show-notification` signal (or rely
  on the default and add click handling) so DSH web notifications become native
  desktop notifications. Clicking a notification should focus the app, and the
  app should keep denying notifications for non-DSH origins.
- **DSH plugin (window closed):** write a small DSH plugin that listens for
  relevant session events (completed turn, pending approval, failure) and sends a
  D-Bus desktop notification. It must work with the background Host alone. Read
  the installed DSH plugin APIs, lifecycle/event documentation and the running
  DSH with `cordis_inspect` before choosing events. Keep it opt-in and
  configurable.

**Privacy:** notifications should show the session/workspace name by default and
not the prompt/response content or any token. Provide an opt-out. No telemetry.

**Acceptance**

- With the window open, a WebKit notification becomes a native notification with
  click-to-focus.
- With only the background service running and the window closed, a completed
  turn or approval request produces a native notification (manual smoke on a
  real desktop).
- Unit tests cover event-to-notification mapping and redaction; no message bodies
  in notification text by default.
- The plugin can be installed and removed cleanly and works with the app closed.

**Open decision:** where the plugin lives. Recommendation: a separate npm
package/repository (TypeScript, DSH bundle) so the Python app and the plugin
release independently. Link it from this README.

### 3. Curated desktop plugin index

- Publish a small DSH plugin index (format 1) at a stable HTTPS URL, for example
  on GitHub Pages, listing only desktop-relevant, reviewed bundles. Start with
  the notifications plugin and any community bundles that are genuinely useful
  and safe; do not list untrusted or unmaintained code.
- Use validated engine ranges (`engines.dsh`) and pin Git sources to commits;
  prefer npm releases with provenance where available.
- Document in the README how to enable "Custom plugin indexes" in DSH and add the
  source. The app must not auto-install plugins.
- If there is not enough vetted content, publish the index once the notification
  plugin is ready rather than listing filler.

**Acceptance:** the index validates and can be added in DSH Discover; every entry
installs; entries have licenses checked; docs explain the trust caveats.

## Cross-cutting requirements

- Security: loopback default; no new listening services; no secrets in logs or
  docs; redacted diagnostics; no sudo from the app; the background Host remains a
  user service.
- Privacy: no telemetry/analytics; notification content minimal and opt-out; no
  message bodies in logs.
- Accessibility/localization: use the app's existing label/i18n patterns; setup
  and tray text should be translatable where the app already supports it.
- Dependency policy: new system dependencies should be optional at runtime when
  feasible; document per-distro install commands.
- Releases: bump `src/dsh_desktop/__init__.py`, update README status, add release
  notes, pass CI, create a new tag. Never move a published tag.

## Testing

- Unit tests: `PYTHONPATH=src python3 -m unittest discover -s tests -v`.
- CI: `.github/workflows/tests.yml` on Ubuntu with the GTK/WebKit packages. Add
  tests for new pure logic and mocked `systemctl`/D-Bus/WebKit paths.
- End-to-end: the existing `tools/*.py` smokes require a graphical session.
  Tray/notification/autostart behavior needs manual checks on at least
  Fedora/GNOME and one KDE/Xfce session; record results in the release notes.
- Doctor: add a testable `--doctor` invocation to CI if it can run headlessly
  without a DSH profile; otherwise test the check functions.

## Later (out of scope for v0.3 and v0.4)

- Quick-prompt global hotkey (needs a DSH-side API or plugin endpoint).
- Guided "Use from phone" wizard in the app (the README guide comes first).
- Chat-channel bridges (WhatsApp/Telegram/Discord/Slack): a separate,
  security-heavy plugin project with pairing and allowlists, not part of the
  shell.
- Model routing/failover, memory, skills runtime, multi-agent orchestration: DSH
  plugin territory.
- Native packaging (RPM/DEB/AppImage/Flatpak), auto-update, Windows/macOS ports.

## Decisions taken in v0.3

- `--doctor` and the setup screen only show copyable per-distro commands; they
  never run `sudo` or install `dsh`/Node. The launcher log and all reports are
  redacted.
- The optional Host boot check is the explicit `--doctor --test-host`. It uses
  port 0, waits for the URL and stops the Host; the setup page's Continue
  starts the normal Host instead.
- The app and `install.sh --with-service` share `dsh_desktop.service_manage`
  for the user unit. Enabling from a window that owns a local Host stops that
  owned Host so port 3088 is free, then attaches the window to the background
  Host. A Host started elsewhere is never stopped by the app.
- Attach mode (`--url`) does not require a resolvable `dsh`/Node in the setup
  screen, because the shell does not manage a Host in that mode.
- openSUSE hints use the Tumbleweed package names `python3-gobject`, `gtk3`,
  `libwebkit2gtk-4_1-0`, `typelib-1_0-Gtk-3_0` and
  `typelib-1_0-WebKit2-4_1`.

## Decisions taken in v0.4

- The notification plugin lives in the separate repository
  [CEsarABC/dsh-desktop-notifications](https://github.com/CEsarABC/dsh-desktop-notifications)
  as the package `@cesarabc/dsh-desktop-notifications`. It is a plain-JS DSH
  Host bundle (no build step) using `session/event` `turn/end` and the
  `approval/request` waterfall. The curated index installs it from a
  commit-pinned Git source; npm publishing can follow when publishing access
  is set up.
- Background notifications show a fixed event label and a workspace/session
  name only. The default `nameSource` is `workspace`; session titles are an
  explicit opt-in because DSH can generate them from prompts. Prompts,
  responses, tool arguments, approval reasons, error text and tokens are never
  included.
- The tray uses libayatana-appindicator or the older AppIndicator3 and is
  offered only when a StatusNotifier watcher is present. It adds no mandatory
  runtime dependency, and the window-only app still works without it. GNOME
  needs the AppIndicator extension. Close-to-tray and start-minimized-at-login
  are opt-in; `--minimized` falls back to showing the window when no tray
  exists. The login entry is a per-user XDG autostart file.
- Window-open WebKit notifications map to `Gio.Notification` with
  click-to-focus and a Desktop Integration opt-out. The shell writes its
  private `shell.pid` marker only while its window is mapped; hiding to the
  tray or closing releases the marker so the background plugin takes over.
- The curated format-1 index is published on GitHub Pages from this
  repository's `main` branch `/docs/plugin-index` path and is validated with
  DSH's own `@deepseek-ai/dsh-plugin-market-index` parser in CI. It lists only
  the reviewed notification plugin; the app never installs plugins or adds
  index sources.
- Version bumps remain per release: v0.3.0 and v0.4.0.
- Post-release 0.4.1 adds a sticky tray attention badge: the notification
  plugin writes a content-free attention marker when it notifies while the
  desktop app process is running, and the app clears the badge when its window
  opens. This is a patch follow-up and does not add roadmap scope.
- Post-release 0.4.2 simplifies the tray icon to a borderless monochrome fish:
  white normally, orange while attention is pending. It changes no notification
  or plugin behaviour.
- Post-release 0.4.3 isolates the graphical smoke tools from a concurrently
  running desktop app by giving them a throwaway runtime directory. This
  prevents tests from replacing or deleting the live app's marker files.

## Open questions

1. Where should the notification plugin live (separate repo vs a directory here),
   and which DSH events/API does the first version use? Resolved in 0.4.0:
   separate repository, `session/event` `turn/end` and `approval/request`.
2. Tray backend and optional dependency policy across future packaging. Resolved
   in 0.4.0: optional StatusNotifier/AppIndicator only when a watcher exists;
   no mandatory dependency; close-to-tray and start-minimized opt-in.
3. Should the app ever install `dsh`/Node for the user, or only show copyable
   commands? Resolved in 0.3.0: commands only; the app never installs packages
   or `dsh`/Node.
4. Best way to run the optional Host boot check in `--doctor` without disturbing
   an existing Host: ephemeral port? temporary profile? explicit "Test host"
   button? Resolved in 0.3.0: explicit `--doctor --test-host` using port 0;
   the setup page's Continue starts the normal Host.
5. GUI autostart semantics: start visible, minimized, or Host-service only until
   the tray exists? Resolved in 0.3.0: no GUI autostart; enabling the user unit
   is the only login behavior. v0.4.0 then added opt-in tray, close-to-tray
   and start-minimized-at-login (with `--minimized`).
6. Index hosting (GitHub Pages vs release URL) and who reviews community entries.
   Resolved in 0.4.0: GitHub Pages on this repository; maintainer review; a
   commit-pinned Git source for the first entry.
7. Version bumps: v0.3.0 and v0.4.0 as planned, or one release if timelines merge?
   Resolved: v0.3.0 and v0.4.0 are both released.
