# Background host

The desktop window can either own a DSH Host (the default “managed” mode) or
attach to a DSH Host run by a **systemd user service**. The service is the
optional background-host mode. It keeps DSH alive after the window closes, so
DSH automation tasks keep running, while the memory-heavy WebKit window is
gone.

The same user unit can be installed and controlled from the app: open
**menu → Background Host…**. The dialog shows whether the unit is not
installed, installed but stopped, or active (with its port), and has
**Enable at Login and Start**, **Stop and Disable** and **Restart Now**
controls. No root is involved.

## Install and enable

Close any running DeepSeek Harness Desktop window first. If the window owns a
local host on port 3088, the background service cannot bind the same port until
that host is stopped.

```bash
./install.sh --with-service
```

In addition to the normal install, this:

1. writes `~/.config/systemd/user/dsh-desktop-host.service`;
2. runs `systemctl --user enable dsh-desktop-host.service`;
3. starts or restarts it and waits up to 15 seconds for the host to publish its
   launch URL;
4. reports “enabled and ready” or prints the `systemctl status` command.

The unit is a normal user unit. It starts at login and is managed with:

```bash
systemctl --user status dsh-desktop-host.service
systemctl --user restart dsh-desktop-host.service
systemctl --user stop dsh-desktop-host.service
systemctl --user disable --now dsh-desktop-host.service
journalctl --user -u dsh-desktop-host.service -f
```

The generated unit runs `--profile web --port 3088 --cwd %h`. Edit it if you
need a different profile, port or working directory, then run
`systemctl --user daemon-reload` and restart the service. The app only
auto-attaches when the service profile and `DSH_HOME` match the app's own
settings; use the matching `--profile` when appropriate.

The app's **Background Host** dialog installs the exact same unit with the same
rendering and systemctl sequence as `install.sh --with-service` (both call
`dsh_desktop.service_manage`). Enabling it from a window that currently owns a
local Host stops that window's Host and switches the window to the background
Host once it is ready, so the fixed port does not conflict. A background Host
started outside this unit is never stopped or restarted by the dialog; it
reports the situation instead. If a Host from another terminal or browser tab
is using 3088, stop that one separately and try again.

Install without `--with-service` (or do not enable the unit) if you prefer the
window-owned Host, which stops when the window closes (or, when close-to-tray is
enabled, when the app quits). If a unit was previously enabled, disable it to
return to managed mode:

```bash
systemctl --user disable --now dsh-desktop-host.service
```

You can do the same from the app's **Background Host** dialog.

## What the app does

On launch, the app looks for a live background host. If one is running **and**
its profile and `DSH_HOME` match, the app:

- attaches the WebView to `http://127.0.0.1:3088/?token=…` (or whatever port the
  service published);
- shows **Background host** in the window header;
- does not spawn a second DSH process;
- leaves the service running when the window closes.

If the background host stops while the window is open, the app shows an error
page. When a new service instance publishes a new URL, the monitor reattaches
to it normally; the error page’s **Try Again** button rechecks the service and
attaches when it comes back.

If `--url` is passed, that explicit host wins. If `--no-background` is passed,
the app ignores the service and manages a local host for that window. Since the
background host normally owns port 3088, pair that with `--port 0` (or a free
port) when both should exist at once:

```bash
./run.sh --no-background --port 0
```

When attached to a background host, `--cwd`, `--port`, `--dsh` and similar
host-construction options do not reconfigure that host; they apply only to a
locally managed Host. Use `--no-background` for those options. The background
host's working directory is the one in its unit (`%h`, the user's home by
default).

A background host is only used when the profile and `DSH_HOME` match. If they
do not, the app falls back to managed mode (subject to the port conflict
described above). Stop the service or use the flags above for a custom host.

## Runtime contract

The service process is `bin/dsh-desktop-host`, a GTK-free launcher for
`dsh_desktop.host_service`. It:

1. acquires an exclusive lock at `$XDG_RUNTIME_DIR/dsh-desktop/host.lock`;
2. starts `dsh --profile web --no-open --port 3088 --cwd $HOME` (the unit uses
   `%h` for the user's home);
3. writes the launch URL and metadata to
   `$XDG_RUNTIME_DIR/dsh-desktop/host.json` (mode 0600 inside mode 0700);
4. stays in the foreground under systemd and exits with status 1 if the DSH
   process disappears, so the unit restarts it;
5. on a clean SIGTERM, stops the DSH process group and removes `host.json`.

If the machine crashes or the service is SIGKILLed, the lock is released by the
kernel and the stale state file is ignored. It is never treated as a live host
just because the file exists.

The state carries:

```json
{
  "version": 2,
  "url": "http://127.0.0.1:3088/?token=<launch token>",
  "port": 3088,
  "profile": "web",
  "dsh_home": "/home/user/.dsh",
  "service_pid": 1234,
  "started_at": 1798038000.0
}
```

`DSH_DESKTOP_RUNTIME_DIR` can override the state directory for tests or
special setups. The installer and service read the same override.

## Environment and limitations

- The service inherits the systemd **user manager** environment, not a shell
  profile. `dsh-desktop-host` resolves DSH and common nvm/npm locations itself,
  but commands started by an agent receive that service environment. Tools that
  depend on shell-only environment variables may behave differently from a host
  started in a terminal.
- The service starts with the user manager and stops at logout. Use
  `loginctl enable-linger "$USER"` if it must run without an interactive login
  (subject to the usual user-session caveats).
- A normal Linux desktop with a working `systemctl --user` is required for the
  unit integration. The core app still works without systemd in managed mode.
- The v0.4 tray, close-to-tray and start-minimized-at-login options are opt-in
  and need a StatusNotifier tray host; see the README's **Tray and desktop
  integration** section. Without close-to-tray, closing the window quits the
  desktop shell and only the background Host service survives. Use
  `loginctl enable-linger "$USER"` if the service must run without an
  interactive login.
- The optional **Desktop notifications** DSH plugin can send completed-turn,
  failure and approval notifications from this background Host even while the
  desktop shell is closed. It is a separate DSH bundle and is not installed by
  the app. If the desktop app is running hidden in the tray, the same
  notification also lights the tray attention badge until the window opens;
  if the app is fully closed, only the desktop notification is shown.
- `./uninstall.sh` stops and disables the unit if present, removes the unit and
  app files, and removes the token state file. It does not remove DSH
  profiles, settings, or WebKit's app profile.

## Why a separate process instead of hiding the window?

A hidden window keeps WebKit's renderer and the whole GTK application in
memory. The background mode deliberately keeps only the DSH Host process,
which is the process that owns sessions, agents, automation tasks and model
access. The desktop UI can be closed and started independently.
