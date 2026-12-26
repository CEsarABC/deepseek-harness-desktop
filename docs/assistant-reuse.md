# Assessment: can an earlier desktop assistant project be reused?

An earlier, separate desktop application is a working single-window Linux app
(`desktop/main.py`, `desktop/qml/`, `desktop/install.sh`). It is built with
**PySide6 + Qt Quick** and talks to an assistant backend over a local HTTP/SSE
API. It is a useful reference, but it is not a drop-in framework for DeepSeek
Harness.

## What is reusable

| Piece | Useful? | How it was used |
|---|---|---|
| Native single-window shell with a local backend | Yes, as a pattern | The new app follows the same model: one desktop window owns a loopback backend and keeps its lifecycle. |
| Backend process management | Yes, as a pattern | The assistant starts its backend, waits for a health endpoint and stops it with `start_new_session`/signals. The DSH version does the equivalent for `dsh`, but finds the launch URL from stdout because DSH chooses its own port and prints a tokenized URL. |
| XDG install layout | Yes, as a pattern | The new `install.sh` follows the same `$XDG_DATA_HOME/applications` + `hicolor` icon layout and refreshes desktop/icon caches. |
| Headless smoke testing | Yes, as a pattern | The assistant's Qt bridge smoke test inspired the real-window/real-host smoke tests in `tools/`. |
| PySide6/QML bridge classes | No | They are tied to the assistant's HTTP API and QML properties. None of it understands DSH's Typert RPC, session/event protocol, workspaces or plugin model. |
| Assistant backend/service code | No | The assistant's memory, voice, personality and server code solve a different product problem. It is not part of DSH. |

The assistant project does not ship an embedded web engine. Displaying DSH
with its framework would mean adding **QtWebEngine**, which is Chromium. That
would move the app toward a browser-sized runtime and away from the explicit
low-memory / low-dependency goal.

## Why the app is not a PySide6 port

There were three serious options:

1. **Native reimplementation of DSH in QML.**
   DSH's frontend is a large React/TypeScript application assembled from many
   client plugin packages. Its feature set (sessions, plugins, panes, files,
   terminal, settings, client modules) changes with every DSH release. A
   second UI would have to mirror DSH's private Remote API and rendering
   contracts and would lose feature parity almost immediately.

2. **PySide6 window + QtWebEngine.**
   This would reuse the assistant's launcher style and Qt/QML shell. But
   QtWebEngine bundles Chromium and would be a heavier, second browser stack
   than the system GTK/WebKit libraries on a Linux desktop. The assistant also
   has no existing WebView bridge to reuse; that part would still have to be
   written.

3. **GTK 3 + WebKitGTK 4.1 (chosen).**
   The DSH Web UI runs unchanged. WebKitGTK is the distro's shared engine, so
   there is no Chromium/Electron runtime to bundle. GTK gives native menus,
   dialogs, XDG integration and a small Python bridge. It is available in
   Fedora's normal repositories and on this machine.

The cost is that the assistant's PySide6 code was not reused as code. The
benefit is a much smaller dependency footprint and no need to duplicate DSH.

## Why DSH itself cannot be the "native UI" layer

DSH already has a native **Desktop** build on some platforms (Electron), but
this project is a Linux-specific shell. The Node Host, the Web UI and its
client plugins are the stable, feature-complete surface. Trying to consume DSH
from a QML UI would mean running the Host anyway, then reimplementing the
frontend. A webview keeps the Host + frontend contract exactly as upstream
defines it.

## Conclusion

Use that earlier application as a **reference implementation for shell,
packaging and testing patterns**, not as a UI framework. Do not copy its
service code into this project. If a future requirement prioritises a Qt
look-and-feel, the shell could be ported to PySide6 + QtWebEngine, but that
would increase memory and dependencies substantially; it is not recommended
for the stated goal.

No code from that earlier project is included in this checkout.
