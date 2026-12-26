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

> **Status:** 0.3.0, Linux only. Tested against DSH `0.3.0-rc.4` on Fedora 45
> with GTK 3.24, WebKitGTK 2.54 and Firefox 162. This is an unofficial shell;
> it is not published or endorsed by DeepSeek.
>
> 0.3.0 adds a first-run setup screen and terminal `--doctor` report, manages
> the optional background host from the app, and documents how to use DSH's
> own Remote connection from a phone. The app's managed and background hosts
> still bind loopback only.
>
> Release notes: [0.3.0](docs/releases/v0.3.0.md).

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
  WebKit window in memory; the app can install, enable, restart and disable it
  without a terminal;
- first-run setup and `--doctor` report missing prerequisites with copyable,
  distro-specific commands, without installing anything or changing DSH data.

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

DSH `0.3.0-rc.4` declares Node.js `^24.22.3 || >=26.13.1`. Newer DSH releases
may change that range; `dsh --version` and `dsh-desktop --doctor` are the
quickest way to see whether the installed Node is usable.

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

### First run and diagnostics

On a first launch — or when a required piece is missing — the window opens a
setup page instead of starting the Host. It shows one result per prerequisite,
gives the package command for your distribution when one is missing, and has
**Copy Commands**, **Check Again** and **Continue**. Nothing is installed
automatically and no model/provider sign-in happens there: that stays in DSH's
own Settings UI. Once the app has loaded its first page the setup marker is
saved, so later launches go straight to the Host.

A settings file written by a pre-0.3 release counts as already set up; a fresh
profile, or any launch where a required check fails, still shows the page.

The same checks are available from a terminal, including when GTK cannot start:

```bash
dsh-desktop --doctor                  # one line per check, plus a fix
dsh-desktop --doctor --json           # redacted support report
dsh-desktop --doctor --test-host      # also boot the Host on an ephemeral port
```

`--test-host` starts the configured profile on port `0`, waits for its launch
URL and stops it again. It never touches the normal 3088 background host and
never prints a token. `dsh-desktop` is the installed launcher; in this checkout
use `./run.sh --doctor` instead. The doctor exits `0` only when every required
check passes; an unavailable user systemd manager is a warning because the app
still works in managed mode. If GTK, PyGObject or WebKitGTK is missing, the
launcher prints the same report and writes it to
`$XDG_STATE_HOME/dsh-desktop/launcher.log` (`~/.local/state/...` by default);
when launched from the desktop it also tries `zenity`, `kdialog` or `xmessage`
to show the error.

### Install for the current user

```bash
./install.sh
```

This copies the app to `$XDG_DATA_HOME/deepseek-harness-desktop` (normally
`~/.local/share/deepseek-harness-desktop`), installs a launcher into `~/.local/bin`, adds
`DeepSeek Harness Desktop` to the application menu, and installs its icon.
Nothing requires root and no DSH data is modified.

To also install and start the optional user-systemd background Host at install
time:

```bash
./install.sh --with-service
```

The desktop app then attaches to that Host, and closing the window leaves it
running. You can also enable it later from the running app: **menu → Background
Host…** installs the same user unit, enables it at login and starts it, and can
stop/disable or restart it. See [Background host](docs/background-host.md) for
the two lifetimes, management commands, security details and limitations.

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
| Background (optional) | **menu → Background Host…**; or `./install.sh --with-service`; app finds the running `dsh-desktop-host.service` | host stays up under systemd; app only displays it and can close freely |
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

The in-app **Background Host** dialog shows whether the unit is not installed,
installed but stopped, or active (with its port), and can enable it at login,
restart it, or stop and disable it. Enabling it from a window that currently
owns a local host stops that host and switches the window to the background
host; a Host started elsewhere is never stopped by the dialog.

You can still use an externally managed Host explicitly:

```bash
# terminal 1
dsh web --no-open --port 3080

# terminal 2 (copy the URL printed by the first command, including ?token=…)
./run.sh --url 'http://127.0.0.1:3080/?token=…'
```

## Use DSH from your phone

DSH's Web bundle already includes **Settings → Remote connection**. This app
does not add a second remote server or a separate authentication system. The
managed Host and the shipped background unit deliberately bind loopback only,
so phone access is an explicit opt-in: start a Host that is reachable from the
phone, then sign the phone in with DSH's own Remote connection panel.

> **Security:** plain HTTP sends the login token and session cookie without
> encryption, so use HTTP only on a network you trust. Do not expose the Host
> to the public internet. Prefer a VPN (Tailscale or WireGuard) or an HTTPS
> reverse proxy, approve only the pairing requests you started yourself, and
> share QR codes or login links only with people who should have owner access.
> DSH's Remote browser sessions default to a 30-day cookie; sign devices out
> from the panel when you no longer need them.

### 1. Make the Host reachable

Only `--host` changes the listener. It accepts one concrete local IPv4 or IPv6
address, never a wildcard such as `0.0.0.0`. Also pass `--public-url` with the
root browsers use, and `--trusted-host` with the browser-facing authority,
because DSH's API fence checks Host/Origin (advertising a URL grants no trust).

On the same trusted Wi-Fi network, a plain-HTTP example is:

```bash
dsh --profile web --no-open --host 192.168.1.20 --port 3080
```

Then open `http://192.168.1.20:3080/` on the phone. The phone cannot reach the
desktop's `127.0.0.1`, and this connection is unencrypted.

Tailscale with HTTPS (recommended) keeps DSH on loopback and lets Tailscale
Serve terminate TLS and forward the tailnet host name:

```bash
# Terminal 1 — DSH advertises the tailnet HTTPS name and trusts that authority.
dsh --profile web --no-open --port 3080 \
  --public-url https://my-pc.tailnet-name.ts.net/ \
  --trusted-host my-pc.tailnet-name.ts.net

# Terminal 2 — publish the loopback listener on the tailnet over HTTPS.
tailscale serve --bg 3080
```

The phone must be signed in to the same tailnet, then it opens
`https://my-pc.tailnet-name.ts.net/`. `tailscale serve status` shows what
was published. If you use a different reverse proxy, it must preserve the
browser's Host header, strip any configured mount prefix, forward WebSocket
upgrades and keep its upstream connection private; see DSH's "Publish the Web
UI behind a reverse proxy" guide for the full proxy contract. Instead of a
proxy, DSH can terminate TLS itself with `--tls-cert` and `--tls-key` (the full
PEM chain and an unencrypted PEM key; provide both or neither):

```bash
dsh --profile web --no-open --host <tailscale-ip> --port 8443 \
  --tls-cert /path/to/full-chain.pem --tls-key /path/to/private-key.pem \
  --public-url https://my-pc.tailnet-name.ts.net:8443/ \
  --trusted-host my-pc.tailnet-name.ts.net:8443
```

The certificate must cover the name or IP you open; a certificate from
`tailscale cert` can be used here. DSH never obtains, renews or watches
certificates, and startup fails instead of falling back to HTTP when the pair
is invalid. Keep the public leg on HTTPS if the listener issues `Secure`
cookies.

The desktop app's own Hosts stay loopback-only: neither the managed Host nor
the shipped `dsh-desktop-host.service` passes `--host`. If you want the window
to display a reachable Host, attach it explicitly (the app will not own or
stop it) using the tokenized URL that Host prints, or sign in on the app's
login page:

```bash
./run.sh --url 'https://my-pc.tailnet-name.ts.net/?token=…'
```

The shipped `dsh-desktop-host.service` has no remote or TLS options; it exists
to keep the loopback Host alive. For a Host that should stay reachable after
you close the desktop, run your own `dsh --profile web --host ...` command
under a user systemd unit or another supervisor, with the flags above, and
attach the app to it when needed. The app's managed Host and default background
unit are intentionally not exposed.

### 2. Sign the phone in

Open the Host in a signed-in browser on the computer (or in the desktop app)
and go to **Settings → Remote connection**. The panel is the sign-in surface;
the phone does not need the desktop app. On DSH `0.3.0-rc.4` it offers:

- **QR login** — choose **Create QR code** and scan it with the phone. The QR
  carries the advertised application URL plus a short-lived, single-use
  credential (120 seconds by default). The phone opens the app and receives an
  owner session. Creating another code replaces the previous invitation.
- **Login link** — copy the tokenized link from the access-address card and
  open it on the phone, or paste the token/link into DSH's sign-in page. The
  link carries the Host process token and stays reusable until the Host
  restarts, so treat it like a password. Restarting the Host invalidates it.
- **Pairing** — on the phone's sign-in page, request pairing. The phone shows a
  code and waits; on the computer, approve the matching code under **Pairing
  requests**. Approval gives that browser owner access, so deny requests you
  did not start. Denied, cancelled or expired requests do not sign anyone in.
- **Device management** — the panel lists signed-in devices with their
  connection state and last sign-in time, and lets you sign a device out. A
  signed-out device must sign in again.

If QR login is hidden, the panel explains the unmet address requirement: the
Host is still loopback-only, the browser-facing authority is not trusted, or no
reachable `--public-url` was configured. `--public-url` chooses the advertised
address; `--trusted-host` admits it. Pairing and the token form stay available
on the login page as alternatives.

The app's default remains loopback: use the guide above only when you
explicitly want another device to reach the Host.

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
- The shipped background unit also runs loopback-only. Phone access is
  opt-in and uses DSH's own Remote connection; see
  [Use DSH from your phone](#use-dsh-from-your-phone) and its warnings.
- The launch token is needed to authenticate the WebView but is redacted from
  logs and diagnostics. The "Open Host in Browser" menu item necessarily
  hands the tokenized URL to the browser.
- `--doctor`, the first-run setup page and the Background Host dialog never
  print a launch token. `--doctor --test-host` starts the Host on an ephemeral
  port and stops it; it never touches the normal 3088 Host.
- First-run setup only runs checks and displays package commands. It does not
  run `sudo`, install packages or DSH, or change DSH profiles/credentials, and
  model/provider sign-in remains in DSH Settings.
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
- A failed GUI launch (for example because GTK isn't installed) writes a
  private, redacted report to `$XDG_STATE_HOME/dsh-desktop/launcher.log` and,
  when launched from the desktop, shows it with `zenity`, `kdialog` or
  `xmessage` if available.

## Known limits and next steps

- **Linux only** by construction; the app uses GTK 3 and the GTK 3 face of
  WebKitGTK.
- **Without the background service, a managed Host stops with the window.**
  Automation that must survive closing the window needs
  **menu → Background Host…** or `./install.sh --with-service` (or an
  externally managed Host passed with `--url`). The user service belongs to
  your login session; use `loginctl enable-linger` if it must run without an
  interactive login. Closing the window still quits the desktop shell; only the
  background Host survives.
- **The background Host dialog needs a working user systemd manager.** Without
  one it explains the limitation and leaves the app usable in managed mode.
  Installing system packages and DSH is always left to you; setup only shows
  the commands.
- **A managed launch still does not adopt an existing `dsh web`.** It only
  adopts the registered `dsh-desktop-host.service`. If a browser-tab Host is
  running and no background service is active, a managed launch starts its own
  Host on 3088. Stop the old one or use `--url`.
- **Two DSH hosts can coexist on different ports, but use more memory.** The app
  stops the Host it manages when you enable the service from the Background
  Host dialog, but a browser-tab Host or another program on 3088 must be
  stopped separately. The installer and dialog show the systemd diagnostics if
  the service does not become ready.
- **Remote access is not configured by the app.** The managed Host and default
  background unit stay on loopback. To use a phone, start (or configure) a
  reachable Host yourself as described under [Use DSH from your phone](#use-dsh-from-your-phone).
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
  service_manage.py  user-unit render/install/enable/disable/restart
  doctor.py    GTK-free prerequisite checks, text/JSON reports and setup probes
  state.py     window/zoom preferences
  cli.py       command-line options
  main.py      entry point and dependency diagnostics
tests/         unit and installer tests (hosts, service management, doctor,
               CLI, URI policy, state)
tools/         end-to-end UI, dialogs, setup, background host/dialog and
               memory tests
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
GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/setup_smoke.py
GDK_BACKEND=x11 DISPLAY=:0 PYTHONPATH=src python3 tools/background_dialog_smoke.py
```

`ui_smoke.py` checks page loading, native find/zoom, in-app popups, closing a
popup and the external login handoff. `native_dialogs_smoke.py` triggers an
anchor download and a file input click and verifies that the app's native
handlers save the bytes and hand the file to WebKit. `background_host_smoke.py`
starts the real background supervisor, verifies that the app auto-attaches
without spawning a second DSH process, and verifies that the Host survives
closing the desktop window before it shuts it down. `setup_smoke.py` starts
with a fresh config and a missing `dsh`, checks that the setup page explains the
problem, then creates a fake `dsh`, triggers Check Again, and verifies that the
check turns green and Continue becomes available. `background_dialog_smoke.py`
uses a fake `systemctl` with a throwaway config/runtime to drive the in-app
Enable and Disable actions without touching the real user systemd setup.

Nothing in the `tools/` tests opens a browser tab: the URIs that would be
handed to the desktop are stubbed in the UI smoke test.

## Roadmap

v0.3 is implemented in 0.3.0. Planned work for v0.4 is in
[docs/roadmap.md](docs/roadmap.md): an optional tray indicator, native
notifications/approvals and a curated plugin index.

## Credits and license

The shell and tests are MIT-licensed; see [LICENSE](LICENSE). The application
icon incorporates the fish mark from the DSH UI. That mark is MIT-licensed by
DeepSeek; see [NOTICE](NOTICE) for attribution. DeepSeek and DeepSeek Harness
are trademarks of their owner.

[dsh]: https://www.npmjs.com/package/@deepseek-ai/dsh
