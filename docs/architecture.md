# Architecture

## Goals and non-goals

**Goals**

- Give the full DeepSeek Harness experience one native Linux window.
- Keep the real DSH Host and Web UI as the source of truth.
- Avoid a second browser runtime and avoid reimplementing DSH.
- Integrate with the desktop: menus, file pickers, downloads, dialogs,
  notifications, internal/external navigation, an application icon and a menu
  entry.
- Keep the DSH Host available for automation without keeping the WebKit window
  alive, using an optional user systemd service.
- Be operable without root and without touching existing DSH data.

**Non-goals**

- Rebuilding the DSH frontend in GTK/QML.
- Bundling Node, DSH, GTK or WebKitGTK into an AppImage/Flatpak.
- Replacing DSH's own sandboxing, approval or plugin security model.

## Why a WebView at all

DSH's product surface is the Web UI plus its Host and plugins. The UI is
assembled dynamically from `@deepseek-ai/dsh-client-*` modules and can gain
pages/cards through plugins. Any independent native UI would:

- have to reimplement a moving Remote API target;
- render or reinvent dozens of DSH-specific panels;
- break DSH's own client modules and plugin UI;
- always lag upstream.

A dedicated WebKitGTK window keeps all of that intact. A browser tab is
already close to this model; the value added here is lifecycle ownership,
desktop integration, a narrower feature surface and lower memory.

## Why WebKitGTK rather than Electron/QtWebEngine

| Option | Runtime | Trade-off |
|---|---|---|
| Browser tab | User's browser | easiest; high memory, tabs/extensions, no host ownership |
| Electron | Bundled Chromium + Node | exactly what the memory/disk concern is about; duplicates Node |
| PySide6 + QtWebEngine | Chromium via Qt | reuses some assistant scaffolding, but adds Chromium and a large wheel dependency |
| GTK 3 + WebKitGTK 4.1 | System WebKitGTK | small Python shell; shared distro engine; native GTK dialogs and menus |

GTK 3 is chosen because this machine's distro ships the GTK 3 WebKitGTK 4.1
API (`WebKit2`). A GTK 4 port would use WebKitGTK 6.0 (`WebKit` namespace).
The app code is mostly isolated from the toolkit in `HostManager`; the GTK
layer would need a port but not a redesign.

## Runtime topology

```
bin/dsh-desktop
 └─ python3 -m dsh_desktop
     └─ HarnessApplication (Gtk.Application, unique application id)
         └─ HarnessWindow
             ├─ Gtk.HeaderBar, menu, find bar
             ├─ Gtk.Stack
             │   ├─ WebKit2.WebView  ── HTTP/WebSocket ── DSH Host
             │   ├─ loading page
             │   ├─ first-run setup page (doctor checks)
             │   └─ error page
             ├─ HostManager (threaded lifecycle)
             ├─ BackgroundHostDialog (status + enable/disable/restart)
             └─ popup windows (rare, local DSH UI only)
```

Optional background path:

```
systemd --user
 └─ dsh-desktop-host.service
     └─ bin/dsh-desktop-host → HostManager → DSH Host
         └─ runtime state + lock → the desktop app attaches
```

The optional unit is written by `service_manage.py`, which `install.sh
--with-service` and the app's Background Host dialog both use.

### Host process management (`host.py`)

`HostManager` is deliberately GTK-free.

1. **Resolve `dsh`.** Explicit `--dsh`, then `DSH_DESKTOP_DSH`, then PATH,
   then common user locations (`~/.local/bin`, npm globals) and finally npx
   caches. The resulting child environment has Node locations prepended to
   PATH, which matters for GUI launches that never sourced a shell profile.
2. **Launch.** `dsh --profile web --no-open --port 3088` by default. A stable
   desktop port is deliberate: DSH keeps layout widths, keybindings, notices
   and similar client state in localStorage, and localStorage origins include
   the port. Using an ephemeral port every run would silently discard those
   preferences. 3088 avoids DSH's normal browser port 3080, so the desktop
   Host and a normal `dsh web` can coexist. The manager preflights the port
   with an IPv4 loopback bind and reports an actionable error if it is busy;
   `--port 0` opts into an ephemeral port, and `--port N` chooses another
   stable port.
3. **Read stdout.** DSH prints labelled entry URLs. The parser accepts an
   `http(s)` URL carrying a `token` query parameter, preferring the DSH Web
   entry, and strips ANSI escapes.
4. **Authenticate.** The URL with its launch token is loaded into the WebView.
   DSH exchanges it for its signed session cookie; the WebView then lives at
   the ordinary host root. The URL stays in memory so "Open Host in Browser"
   can hand the same tokenized URL to a browser.
5. **Monitor.** A stdout EOF before a URL is a startup failure; after startup,
   the window's monitor notices when the managed process disappears. A startup
   timeout, missing binary or bad working directory is reported in the native
   error page.
6. **Stop.** The child starts in its own session. `SIGTERM` is sent to its
   process group, then `SIGKILL` after a timeout. The same abort flag prevents a
   race where a worker would spawn a process while the app is exiting.
7. **Redact.** The launch token, secret-like query parameters and common
   credential patterns are redacted from every log line stored for diagnostics.
   No log file is written by default.

Attach mode sets the same URL field without spawning a process. It validates
that the URL is `http(s)` with a host. The desktop app also uses attach mode
when the optional background host matches its profile and `DSH_HOME`.

### Background host mode

`host_service.py` is a GTK-free supervisor that uses the same `HostManager`.
It runs under a user systemd unit, publishes the launch URL and profile/home
metadata in `$XDG_RUNTIME_DIR/dsh-desktop/host.json`, and holds an exclusive
file lock for its lifetime. `service_state.py` validates the file's owner and
0600 permissions, treats an unlocked file as stale, and hands the app a live
URL only while the service is running.

The native window then attaches without spawning a second Host. It leaves the
service running on close, shows **Background host** as its status, periodically
reconciles the live URL (reattaching after a service restart) and shows a
native error state if the service disappears. `--url` and `--no-background`
provide explicit escape hatches. The unit itself uses port 3088, matching the
managed default, and starts with the user's systemd session.

The installer accepts `--with-service` to write and start the unit, first
waiting for a newly published launch URL. Uninstall stops and disables it and
removes both the unit and the runtime state. Full operational details are in
[background-host.md](background-host.md).

### Background host management from the app

`service_manage.py` is GTK-free and owns the user unit path, unit rendering
(escaping systemd specifiers in the executable path), atomic unit writing, and
the `systemctl --user` sequences. Both `install.sh --with-service` and the
app's **Background Host** dialog call it, so they cannot drift.

- `enable_service()` renders/installs the unit, runs `daemon-reload`, enables
  it at login, clears any old runtime state, starts or restarts the unit and
  waits for a freshly published Host URL. If the service is already active the
  app enables it without a restart unless the installer asked for one.
- `disable_service()` runs `systemctl --user disable --now` and waits for the
  unit to stop. It keeps the unit file so the dialog can show "installed,
  stopped".
- `restart_service()` restarts only the user unit and waits for the new URL.
- `service_status()` reports not installed, installed/stopped, active with its
  port, user-systemd-unavailable, or an unmanaged background host.

The dialog never stops a background Host that does not belong to the unit. If
the window currently owns a local Host, enabling the unit stops that local
Host first so the fixed port 3088 is free; after the service is ready the
window reattaches to it. On failure the dialog shows the systemd status and
journal commands. Without a user systemd manager it explains the limitation
and leaves the app in managed mode. Closing the window quits the shell; only
the enabled service survives.

### First-run setup and diagnostics

`doctor.py` contains no GTK/WebKit imports. It provides:

- stable checks for Python 3.10+, PyGObject/GTK 3/WebKitGTK 4.1, a resolvable
  `dsh` whose `--version` works, Node.js and the optional user systemd manager;
- a distro/package hint mapping driven by `/etc/os-release` (Fedora,
  Debian/Ubuntu, Arch, openSUSE, otherwise the generic README requirements);
- text output (one check per line with an inline fix), a token-redacted JSON
  support report, and the optional `--test-host` check that uses port 0;
- a private launcher log `$XDG_STATE_HOME/dsh-desktop/launcher.log`.

The app runs the same checks in a worker thread at startup. When the saved
setup marker is missing or a required check fails, the stack shows the setup
page with the check rows, selectable/copyable fixes, **Check Again** and
**Continue**. Continue starts the normal Host; the setup marker is saved only
after the Web UI actually loads. If `--url` is used, the attach path does not
require the managed-host runtime, so the `dsh`/Node checks are omitted from the
setup report. The missing-GTK path cannot show a GTK window, so `main.py`
prints the doctor report, writes the log and tries `zenity`, `kdialog` or
`xmessage` for a visible error.

### Failure states

- **Prerequisite failure:** the setup page lists the checks with failing ones
  highlighted; Continue stays insensitive until all required checks pass.
  The same report is available from `--doctor`, including when GTK itself is
  missing.
- **Host start failure:** title, concise message, diagnostics (mode, profile,
  executable, working directory, command, redacted URL, running state and the
  last host output), Copy Details, Try Again, and Open Host in Browser when a
  URL exists.
- **Navigation failure:** native error page with the redacted URI and host
  logs. WebKit's internal error document is suppressed.
- **Load watchdog:** if the host answered but the page does not finish loading
  within 45 seconds, the error page explains the timeout.
- **Web process crash:** error page with Retry.
- **Host disappears:** the monitor replaces the page with a native error page;
  Retry starts a new managed host.
- **Background host disappears:** the monitor replaces the page with a native
  error page that names the user service; it reattaches automatically when a
  new service instance publishes its launch URL.
- **Background host action fails:** the Background Host dialog shows the
  `systemctl --user status` and `journalctl --user` commands to investigate;
  only the managed unit is ever stopped or restarted.

The GTK thread never blocks on host stdout. Host start runs in a daemon
thread, then hands the result back with `GLib.idle_add`. All WebKit and GTK
operations happen on the GTK main thread. Shutdown does block briefly to stop
the host before the application exits, because leaving an orphan Host would be
worse.

## WebView integration

### Settings and permissions

- JavaScript enabled; developer extras and console forwarding only with
  `--debug`.
- Scripts cannot open windows automatically; real user-gesture popups are
  handled through the create signal.
- Media playback requires a gesture; file URL access and universal file
  access from file URLs are disabled.
- Clipboard and notification permission requests are allowed only while the
  requesting view is on the DSH origin.
- Microphone/camera requests from the DSH origin show a native Allow/Cancel
  prompt before WebKit is given the answer. This keeps DSH's experimental
  voice-input (getUserMedia + MediaRecorder) usable without silently granting
  capture permission to arbitrary content. Geolocation and other permission
  types are denied.

### Internal vs external navigation

`_is_internal_uri()` treats these as inside the Harness:

- the same scheme and authority as the current DSH host;
- `about:blank`, other `about:` URLs, `blob:`, `data:` and `javascript:`;
- `dsh-resource:`, `dsh-app:` and `file:` (DSH resource/preview URLs).

Everything else is external. For both the main window and popups:

- a top-level navigation to an external URI is ignored in the WebView and
  given to the default browser;
- a new-window request (`window.open`, `target="_blank"`) for an external URI
  opens the browser and returns no WebView;
- `mailto:` is supported by the external opener; other schemes show a native
  message instead of being launched.

This also means the DSH surface never turns into an arbitrary browser. A
browser-side account authorization page is exactly the intended exception.

### `window.open` and account sign-in

This is the most delicate WebKitGTK integration.

DSH's browser account flow:

1. on the sign-in click, calls `window.open('about:blank', '_blank')`;
2. starts an authorization attempt on the Host;
3. later sets `popup.location.replace(authorizeUrl)`;
4. updates the main UI from the Host's sign-in state;
5. closes the popup if the attempt succeeded before navigation or on failure.

The app therefore **must** return a real Window/WebView from WebKit's `create`
signal, because the page stores and manipulates it. It also must:

- create the returned WebView with
  `WebKit2.WebView.new_with_related_view(requesting_view)` — WebKitGTK shares
  the web process/network session this way. A plain unrelated WebView can
  abort the UI process under `window.open()`;
- not show the popup window until that WebView's `ready-to-show` signal fires.

The blank page itself counts as internal, so a popup for it is created. The
next navigation is to an external authorize URL; `PopupWindow._on_decide_policy`
hands it to the system browser and closes the blank popup. The Host finishes
the attempt independently and the main UI updates over its existing stream.
The UI smoke test reproduces the pre-open → external-location handoff shape
with a stubbed external opener.

`window.close()` from a popup triggers the WebView's `close` signal. The popup
window is destroyed, so no blank helper windows linger after sign-in.

### Files and downloads

- `run-file-chooser` opens `Gtk.FileChooserNative`; the selected paths are
  passed back to WebKit's request. Multiple selection is preserved.
- DSH (and many web apps) trigger downloads with an anchor `download`
  attribute. WebKitGTK 4.1 exposes download creation on the **WebContext**,
  not the WebView; the app connects once at application startup. It handles
  `decide-destination` with a native Save As dialog, sets the destination,
  then sends a desktop notification on completion or failure.
- JS `alert`, `confirm`, `beforeunload` and `prompt` use native message dialogs.

### Native state and actions

- `Gtk.Application` with application id `dev.harness.DshDesktop` enforces a
  single instance. A second launch activates the existing window.
- Actions (`win.back`, `win.reload`, `win.find`, zoom, full screen, …) are
  real GAction entries and have accelerators. The header buttons are bound to
  the same actions. Quit is an application action (`app.quit`) so it still
  works while a popup window has focus.
- Find-in-page wraps WebKit's `FindController` and shows match counts.
- The find bar, error/loading pages and diagnostics are native GTK widgets, not
  browser chrome.
- Window size, maximized state and zoom are persisted to the XDG config
  directory with mode 0600.
- SIGINT/SIGTERM are converted to an application quit by a GLib Unix signal
  source.

## Security model

- The managed Host is loopback-only by default. The app does not pass `--host`.
- The shipped background unit is loopback-only too. Phone access requires a
  Host the user starts or configures with `--host`, `--public-url`,
  `--trusted-host` and TLS/VPN; the README documents DSH's own Remote
  connection and its warnings. The app never starts a reachable Host itself.
- The launch token is never written to diagnostics. It is present in the
  WebView URL and in the user-requested "Open Host in Browser" action, as DSH
  requires it for authentication.
- `--doctor` and setup redact URLs/tokens, and `--test-host` uses an ephemeral
  port and never touches the canonical 3088 Host. The launcher log is mode
  0600 inside a 0700 directory.
- Setup and background management never run `sudo`, install packages or DSH,
  or change DSH profiles/credentials. Package commands are display-only.
- The background host's tokenized URL is stored in a per-user runtime file
  with mode 0600 inside a mode 0700 directory. The file is removed on a clean
  service stop; the lock prevents a stale file from being trusted.
- All external links are user-initiated navigations that leave the WebView;
  embedded remote content keeps normal WebKit web security (the app does not
  disable it).
- Permission requests are scoped to the internal origin and a short allow-list.
- The WebView data store is WebKitGTK's regular per-user store, so DSH's own
  session cookie/origin isolation applies.
- The app is not a sandbox for DSH. DSH's model-driven shell tools run under
  DSH's own sandbox/approval configuration, unchanged. Running the official
  `dsh` command is what grants those features; the desktop shell does not
  widen them.
- Downloaded files keep the user-selected path and are not auto-executed.

## UI extension point

Because the real Web UI is loaded, any DSH client plugin UI appears
automatically. No per-feature work is needed in this repository when DSH adds
a settings card, a pane, a plugin page or a command surface. The desktop shell
only has to keep up with browser capabilities used by DSH (file, clipboard,
popup, navigation, downloads) — those are the areas covered by the smoke
tests.

## Future work

- GTK 4 + WebKitGTK 6.0 port, keeping a GTK 3 fallback if desired.
- Native packaging (RPM, Flatpak, AppImage).
- Per-workspace `--cwd` selection from a native launcher/menu.
- A real end-to-end sign-in test using a test account and browser automation.
- Optional native notification bridge for DSH events if DSH exposes a stable
  notification surface.
