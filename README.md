# DeepSeek Harness Desktop

> **A personal note from the author**
>
> I built this project with DeepSeek Harness. My coding knowledge is limited,
> but I wanted an app for myself — a native Linux application that lets me use
> the Harness on my computer without opening a browser. I hope it makes life a
> little less complicated for other Linux users too, and leaves more room to
> enjoy creating things.
>
> — CEsarABC

A native Linux desktop shell for [DeepSeek Harness][dsh]. It puts the real DSH
Web UI in one GTK window rendered by the system **WebKitGTK** engine and runs
or attaches to the DSH Host for you — including an optional background Host
that keeps automation alive after the window closes. No Electron, no bundled
Chromium, no browser tab.

![DeepSeek Harness Desktop running the DSH Plugins page in a native GTK window](docs/screenshot.png)

> **Status:** 0.2.1, Linux only. Tested against DSH `0.3.0-rc.4` on Fedora 45
> with GTK 3.24, WebKitGTK 2.54 and Firefox 162. This is an unofficial shell;
> it is not published or endorsed by DeepSeek.
>
> 0.2.1 fixes an asynchronous native file-chooser lifetime bug that could make
> DSH's **File** button appear to do nothing.

## Why this exists

DSH already ships a complete, local Web UI: sessions, workspaces, plugins,
automation tasks, settings, providers, files, terminals and the Agent UI. A
native application that reimplements all of that would drift from upstream
immediately. Embedding it in a browser engine keeps feature parity.

The catch with a browser is context: many tabs, extensions, a whole second
application stack and Chromium-level memory use. This project keeps the DSH UI
but replaces the browser with a single-purpose desktop window:

- one window, one application, no address bar and no tab strip;
- the app can own a loopback Host, attach to one, or use an optional systemd
  background Host; the launch token is parsed from stdout, never pasted from a
  browser;
- native file pickers, download-to-file dialogs, JavaScript dialogs, menu,
  find bar, zoom and full-screen;
- external links and login pages go to the system browser, while DSH stays in
  the WebView;
- WebKitGTK is the distro's shared engine, not a second bundled browser runtime.
- an optional user systemd service keeps the DSH Host alive without keeping the
  WebKit window in memory.

Measured on this machine with the same DSH Host: **451 MB** of frontend PSS for
the desktop app versus **970 MB** for Firefox with one tab — a 53.5% reduction
before Firefox has opened any additional tabs. See [docs/memory.md](docs/memory.md).

## Requirements

- Linux with a graphical session (X11 or Wayland)
- Python 3.10 or newer
- PyGObject with GTK 3 and WebKitGTK 4.1 introspection data
- `dsh` on `PATH`, or a path given with `--dsh`
- Node.js for the `dsh` command itself
- a working user systemd manager (`systemctl --user`) only for the optional
  background-host mode

On Fedora:

```bash
sudo dnf install python3-gobject gtk3 webkit2gtk4.1
npm install -g @deepseek-ai/dsh        # or use your existing DSH installation
```

On Debian/Ubuntu the package names are typically:

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1
npm install -g @deepseek-ai/dsh
```

The app also looks in common nvm, fnm, Volta, `~/.local/bin` and npm/npx
locations, so a DSH installed through `npx` on a machine with nvm can usually
be found even when started from the desktop menu.

## Run it

From this checkout:

```bash
./run.sh
```

The app starts `dsh --profile web --no-open --port 3088`, reads the launch URL
it prints, and opens the DSH UI. Existing DSH profiles, workspaces, sessions
and credentials are used because the same `DSH_HOME` is inherited.

The stable default port (3088, next to DSH's normal 3080 browser port) keeps
the Web origin — and therefore DSH's localStorage preferences such as panel
widths, keybindings and dismissed notices — consistent across app launches.
It also avoids colliding with a normal `dsh web` Host, so the two can coexist
when needed. Pass `--port 0` for a one-run ephemeral port, or another value
if 3088 is already in use.

If the optional [background host](docs/background-host.md) is running for the
same profile and `DSH_HOME`, the app attaches to it automatically and does not
start a second Host. The window header then says **Background host**.
`--no-background` opts out for that launch.

Useful variations:

```bash
./run.sh --debug                       # host diagnostics + WebKit inspector
./run.sh --dsh /path/to/dsh            # choose the executable
./run.sh --profile web                 # a different DSH Web profile
./run.sh --cwd ~/projects/my-project   # working directory for the managed host
./run.sh --port 0                      # ephemeral loopback port for this run
./run.sh --url 'http://127.0.0.1:3080/?token=…'   # attach, do not spawn
./run.sh --no-background --port 0      # ignore a background host for this launch
```

### Install for the current user

```bash
./install.sh
```

This copies the app to `$XDG_DATA_HOME/deepseek-harness-desktop` (normally
`~/.local/share/deepseek-harness-desktop`), installs a launcher into `~/.local/bin`, adds
`DeepSeek Harness Desktop` to the application menu, and installs its icon.
Nothing requires root and no DSH data is modified.

To also install and start the optional user-systemd background Host:

```bash
./install.sh --with-service
```

The desktop app then attaches to that Host, and closing the window leaves it
running. See [Background host](docs/background-host.md) for management
commands, security details and limitations.

```bash
./uninstall.sh
```

The uninstaller stops and removes the background unit if it was installed, and
removes the installed copy, launcher, icon and desktop entry.
It deliberately leaves `~/.config/dsh-desktop`, WebKit's app profile under
`~/.local/share/dsh-desktop`, and your DSH profiles/data alone.

## What works

Because this is the real DSH Web UI, the whole product is available:

- sessions and workspaces, the full conversation/transcript UI, approvals and
  goals;
- plugins, plugin settings, the plugin manager and the Discover page;
- automation tasks, models and providers, account settings, usage/account
  views, and the credential UI;
- files, file previews and attachments, the terminal, browser sidebar and
  other DSH panels and client plugins;
- every DSH-hosted UI extension including client modules loaded at runtime.

The native layer adds the things a browser would normally do for the page:

| Area | Behaviour |
|---|---|
| Host | starts/stops a loopback DSH Host, attaches to an optional systemd background Host, waits for the launch URL, shows diagnostics on failure |
| Window | single-window, single-instance Gtk application with a header bar and main menu |
| Navigation | back/forward history, reload, full-screen, zoom, find-in-page |
| External links | opened with the desktop's default browser; the DSH surface itself never navigates away to an external site |
| `window.open()` | local DSH windows open in an in-app popup; external URLs go to the browser |
| Account sign-in | the login popup may pre-open blank, but its external authorization page is handed to the browser |
| Files | native attach-file picker, native save-as dialog for downloads, download notifications |
| JS dialogs | native GTK dialogs for `alert`, `confirm` and `prompt` |
| Clipboard/notifications | allowed only for the running DSH origin |
| Microphone/camera | native Allow/Cancel prompt for the DSH origin |
| Persistence | window size, maximized state and zoom, stored with mode 0600 |

### Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+R`, `F5` | reload the interface |
| `Ctrl+F` | find in page (`Enter` next, `Shift+Enter` previous, `Esc` close) |
| `Ctrl++`, `Ctrl+=` | zoom in |
| `Ctrl+-` | zoom out |
| `Ctrl+0` | actual size |
| `F11` | toggle full-screen |
| `Alt+Left`, `Alt+Right` | history back/forward |
| `Ctrl+Q` | quit the desktop app (a systemd background host keeps running) |

## Host modes

| Mode | How | Lifecycle |
|---|---|---|
| Background (optional) | `./install.sh --with-service`; app finds the running `dsh-desktop-host.service` | host stays up under systemd; app only displays it and can close freely |
| Managed | no background host and no `--url` | app spawns `dsh --profile web --no-open --port 3088` (or `--port`) and stops it on exit |
| Attached | `--url URL`, typically the URL `dsh web` printed | app only displays the Host; it does not start or stop it |

This distinction matters for DSH **Automation tasks** and other always-on
sessions. Without the background service, closing the app stops its managed
DSH Host, so a task that was only running in that Host stops too. The
background service solves this:

```bash
./install.sh --with-service
systemctl --user status dsh-desktop-host.service
```

The service runs DSH on the stable port 3088 at login and publishes a
token-protected loopback URL for the app. Closing the window leaves it
running; the next launch reattaches and does not spawn another DSH process. It
is opt-in so that the default desktop session does not keep a Host alive when
you are not using DSH. See [docs/background-host.md](docs/background-host.md).

You can still use an externally managed Host explicitly:

```bash
# terminal 1
dsh web --no-open --port 3080

# terminal 2 (copy the URL printed by the first command, including ?token=…)
./run.sh --url 'http://127.0.0.1:3080/?token=…'
```

## How it works

```
┌──────────────────────────────┐
│ HarnessWindow (GTK 3)        │
│  HeaderBar + native menu     │
│  WebKitGTK WebView           │
│    └─ http://127.0.0.1:port  │
└──────────────┬───────────────┘
               │ HTTP + WebSocket, loopback
        ┌──────▼──────────────────┐
        │ DSH Web Host (Node)     │
        │ dsh --profile web ...   │
        └─────────────────────────┘
```

`src/dsh_desktop/host.py` owns the process boundary and has no GTK imports, so
it can be unit-tested alone. It:

1. finds `dsh` (including GUI-hidden nvm/npx locations);
2. launches it with `--profile`, `--no-open` and the configured loopback port
   (default 3088, or `--port`);
3. parses the tokenized entry URL from stdout, waits for it and redacts the
   token from every stored log line;
4. starts the Host in its own session so the whole process group can be
   stopped cleanly;
5. watches for timeout, early exit and a host that disappears unexpectedly.

The optional background mode reuses the same `HostManager` inside
`host_service.py`. A user systemd unit keeps that supervisor running; it
publishes the tokenized loopback URL in a private runtime file while holding
an exclusive lock. `app.py` looks for a live locked state and attaches instead
of launching a second Host. The lock means a stale file left by a crash is
never mistaken for a running service.

The GTK side (`app.py`) installs a narrow set of browser capabilities that DSH
expects (the same capabilities Electron's desktop app provides): downloads,
file inputs, JS dialogs, popup windows and external-browser handoff. It does
not implement DSH's API or duplicate its UI.

Three WebKitGTK details are easy to get wrong and are worth calling out:

- a WebView returned from the `create` signal **must** be created with the
  requesting view as its `related-view` (the app uses
  `WebKit2.WebView.new_with_related_view`); using an unrelated view can crash
  the UI process on `window.open()`;
- that view must not be shown until its `ready-to-show` signal fires.
- an asynchronous `Gtk.FileChooserNative` does not retain itself; the app
  keeps each shown dialog alive until its response, otherwise Python can
  finalize it before the portal displays it. The native-dialog smoke uses a
  weak reference to catch that regression.

The popup path matters for account sign-in. DSH's login flow pre-opens
`about:blank` and later navigates it to an authorization URL. The app gives it
a real related WebView, then intercepts the external navigation, opens the
system browser and closes the blank popup. The smoke test covers this exact
handoff with a stubbed browser opener.

More detail: [docs/architecture.md](docs/architecture.md).

## Relationship to an earlier desktop assistant project

An earlier, separate desktop assistant project — a PySide6 + Qt Quick app with
its own HTTP backend bridge — informed parts of this design. Its launcher and
packaging patterns were useful as a reference, but its runtime was not the
right framework for this app:

- it has no DSH protocol or UI implementation;
- showing the DSH Web UI requires a WebView, and in Qt that means QtWebEngine —
  Chromium, a larger runtime and a second browser stack, against the memory and
  dependency goals here;
- its Qt Quick bridge is coupled to the assistant's REST/SSE API, so almost
  nothing in it transfers to DSH's Typert RPC/session world.

The parts that did transfer as design patterns are the single-window native
shell, spawn-the-backend-on-a-loopback-port/clean-shutdown lifecycle, the XDG
install layout with desktop-file and icon-cache updates, and a runnable
end-to-end smoke test. Full assessment:
[docs/assistant-reuse.md](docs/assistant-reuse.md).

## Memory

Both frontends were pointed at the same running DSH Host, so the Host process
was not double-counted. Sums are **PSS** (proportional set size), not RSS, so
shared libraries are apportioned correctly. Median of two paired runs:

| Component | Desktop app | Firefox (1 tab) |
|---|---:|---:|
| UI frontend PSS | 451.1 MB | 969.5 MB |
| Shared DSH Host PSS | 201.7 MB | 201.7 MB |
| Total | 652.9 MB | 1171.2 MB |

The frontend alone saves **518.4 MB (53.5%)** against Firefox with just one
tab. The DSH Host is required in both setups; the app's job is to avoid paying
for a second full browser stack on top of it. Methodology, process breakdown
and raw results are in [docs/memory.md](docs/memory.md) and
`docs/memory-results.json`.

Reproduce it with:

```bash
python3 tools/measure_memory.py --runs 2 --json docs/memory-results.json
```

This requires `psutil` and Firefox. It starts Firefox with a throwaway profile
and `--new-instance`, so your normal browser profile is not used. Close any
running DeepSeek Harness Desktop window first; the application is
single-instance by design.

## Security notes

- The managed Host binds loopback by default (`--host` is not passed).
- The launch token is needed to authenticate the WebView but is redacted from
  logs and diagnostics. The "Open Host in Browser" menu item necessarily
  hands the tokenized URL to the browser.
- In background mode the launch URL lives in
  `$XDG_RUNTIME_DIR/dsh-desktop/host.json` (mode 0600, directory 0700) and is
  removed on a clean service stop. An exclusive lock distinguishes a live
  service from a stale file after a crash.
- DSH client plugins are served from the same DSH origin. No external
  top-level site is loaded into the app window; external `http(s)`/`mailto`
  URLs are handed to the desktop.
- Clipboard and notification permissions are granted only for the DSH origin.
  Microphone/camera access shows a native Allow/Cancel prompt, and
  geolocation and the remaining permission types are denied. DSH's voice
  input needs system audio capture support (GStreamer/PipeWire on most
  desktops) in addition to this prompt.
- Downloads always ask where to save. Uploads use the native chooser.
- No telemetry is added and no analytics service is bundled.
- State is stored at `$XDG_CONFIG_HOME/dsh-desktop/state.json` with permissions
  0600. WebKit keeps its cookie/local-storage profile under
  `$XDG_DATA_HOME/dsh-desktop`, which is why the application itself is
  installed under the separate `deepseek-harness-desktop` directory. DSH's own
  data stays in its normal `DSH_HOME`.

## Known limits and next steps

- **Linux only** by construction; the app uses GTK 3 and the GTK 3 face of
  WebKitGTK.
- **Without the background service, a managed Host stops with the window.**
  Automation that must survive closing the window needs
  `./install.sh --with-service` (or an externally managed Host passed with
  `--url`). The user service belongs to your login session; use
  `loginctl enable-linger` if it must run without an interactive login.
- **A managed launch still does not adopt an existing `dsh web`.** It only
  adopts the registered `dsh-desktop-host.service`. If a browser-tab Host is
  running and no background service is active, a managed launch starts its own
  Host on 3088. Stop the old one or use `--url`.
- **Two DSH hosts can coexist on different ports, but use more memory.** Close
  the desktop window before enabling the background service if its local Host
  occupies 3088. The installer reports it if the service does not become ready.
- **System dependencies.** There is no Flatpak/AppImage/RPM yet. Installation
  copies the Python project into the user's data directory; distro packages
  must provide GTK 3, PyGObject and WebKitGTK 4.1.
- **WebKit vs Chromium differences.** DSH targets modern browsers. The pages
  exercised here work in WebKitGTK 2.54, but a DSH feature that depends on a
  Chromium-only API could differ. The menu's "Open Host in Browser" is the
  escape hatch.
- **Voice input depends on the system audio stack.** WebKitGTK exposes
  `getUserMedia` and `MediaRecorder`, and the shell asks for microphone
  permission natively, but audio capture still relies on the distribution's
  WebKit/GStreamer/PipeWire support.
- **Account sign-in is a browser handoff.** That is intentional: the OAuth page
  opens in the user's normal browser. The pre-open popup/authorization handoff
  is covered by automation, but a real end-to-end sign-in still needs a real
  account and browser.
- **Not a complete native UI.** It is a native shell around the real DSH UI.
  That is what keeps every DSH feature available without a second maintained
  frontend.

## Development

```text
src/dsh_desktop/
  app.py       GTK window, WebKit integration, native dialogs, actions
  host.py      dsh discovery, process lifecycle, URL parsing, redaction
  host_service.py  background DSH supervisor (no GTK imports)
  service_state.py secure runtime state and lock for the background host
  state.py     window/zoom preferences
  cli.py       command-line options
  main.py      entry point and dependency diagnostics
tests/         unit and installer tests (hosts, service state, CLI, URI policy)
tools/         end-to-end UI, dialogs, background host and memory tests
assets/        icon, stylesheet, desktop-entry and systemd-unit templates
```

Run the unit tests:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Run the end-to-end tests from a graphical session. These drive a real DSH
Host and the real GTK window; the dialog test replaces only the native file
chooser with a deterministic stub.

```bash
GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/ui_smoke.py
GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/native_dialogs_smoke.py
GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/background_host_smoke.py
```

`ui_smoke.py` checks page loading, native find/zoom, in-app popups, closing a
popup and the external login handoff. `native_dialogs_smoke.py` triggers an
anchor download and a file input click and verifies that the app's native
handlers save the bytes and hand the file to WebKit. `background_host_smoke.py`
starts the real background supervisor, verifies that the app auto-attaches
without spawning a second DSH process, and verifies that the Host survives
closing the desktop window before it shuts it down.

Nothing in the `tools/` tests opens a browser tab: the URIs that would be
handed to the desktop are stubbed in the UI smoke test.

## Roadmap

Planned work for v0.3 and v0.4 is in [docs/roadmap.md](docs/roadmap.md): setup
and always-on improvements, then notifications, a tray indicator, and a curated
plugin index.

## Credits and license

The shell and tests are MIT-licensed; see [LICENSE](LICENSE). The application
icon incorporates the fish mark from the DSH UI. That mark is MIT-licensed by
DeepSeek; see [NOTICE](NOTICE) for attribution. DeepSeek and DeepSeek Harness
are trademarks of their owner.

[dsh]: https://www.npmjs.com/package/@deepseek-ai/dsh
