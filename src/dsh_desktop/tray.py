"""Optional StatusNotifierItem tray indicator.

The desktop integration prefers libayatana-appindicator and also accepts the
older AppIndicator3 namespace.  A missing library, a missing session bus or a
desktop without a StatusNotifier watcher (GNOME without the AppIndicator
extension, for example) is reported as unavailable instead of being treated as
a failure.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path

# The action model of the tray menu.  Tests inspect this list; the app
# registers the matching application actions.
TRAY_MENU_ITEMS: tuple[tuple[str, str, int], ...] = (
    ("Open", "app.present", 0),
    ("Restart background host", "app.restart-background-host", 1),
    ("Stop background host", "app.stop-background-host", 1),
    ("Open Host in browser", "app.open-host-browser", 2),
    ("Quit", "app.quit", 3),
)


@dataclass(frozen=True)
class TrayAvailability:
    available: bool
    backend: str | None
    reason: str | None
    watcher: bool


@dataclass
class TrayIndicator:
    """Keep the AppIndicator (and its namespace) alive for the window."""

    indicator: object
    module: object
    backend: str
    menu: object
    icon_path: str | Path
    attention_icon_path: str | Path
    attention: bool = False

    def set_attention(self, attention: bool) -> None:
        """Switch between the normal and attention tray icons."""

        desired = bool(attention)
        if self.attention == desired:
            return
        self.attention = desired
        icon = self.attention_icon_path if desired else self.icon_path
        title = "DeepSeek Harness — new activity" if desired else "DeepSeek Harness"
        try:
            self.indicator.set_icon_full(str(icon), title)
        except Exception:
            pass
        try:
            self.indicator.set_title(title)
        except Exception:
            pass

    def close(self) -> None:
        try:
            self.indicator.set_status(self.module.IndicatorStatus.PASSIVE)
        except Exception:
            pass


def load_indicator_backend():
    """Return (module, namespace) for an available AppIndicator backend."""

    try:
        import gi
    except (ImportError, ValueError):
        return None, None
    for namespace in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(namespace, "0.1")
        except ValueError:
            continue
        try:
            module = importlib.import_module(f"gi.repository.{namespace}")
        except (ImportError, ValueError):
            continue
        return module, namespace
    return None, None


def has_status_notifier_watcher() -> bool:
    """Whether the session desktop currently owns a StatusNotifier watcher."""

    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        if connection is None:
            return False
        for name in (
            "org.kde.StatusNotifierWatcher",
            "org.freedesktop.StatusNotifierWatcher",
        ):
            result = connection.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameHasOwner",
                GLib.Variant("(s)", (name,)),
                GLib.VariantType.new("(b)"),
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
            owned = result.unpack()[0]
            if owned:
                return True
    except Exception:
        return False
    return False


def tray_availability() -> TrayAvailability:
    module, backend = load_indicator_backend()
    if module is None:
        return TrayAvailability(
            False,
            None,
            (
                "The StatusNotifier/AppIndicator library is not installed "
                "(libayatana-appindicator or libappindicator-gtk3)."
            ),
            False,
        )
    watcher = has_status_notifier_watcher()
    if not watcher:
        return TrayAvailability(
            False,
            backend,
            (
                "No StatusNotifier watcher is running. On GNOME install the "
                "AppIndicator extension; some other desktops need a tray extension."
            ),
            False,
        )
    return TrayAvailability(True, backend, None, True)


def build_menu(application) -> object:
    """Build the Gtk.Menu AppIndicator needs, driving the app's actions."""

    from gi.repository import Gtk

    menu = Gtk.Menu()
    current_section = 0

    def activate(_item, action_name: str) -> None:
        name = action_name[4:] if action_name.startswith("app.") else action_name
        try:
            application.activate_action(name, None)
        except Exception:
            pass

    for label, action, section_index in TRAY_MENU_ITEMS:
        if section_index != current_section:
            menu.append(Gtk.SeparatorMenuItem())
            current_section = section_index
        item = Gtk.MenuItem(label=label)
        item.connect("activate", activate, action)
        item.show()
        menu.append(item)
    menu.show_all()
    return menu


def create_tray_indicator(
    icon_path: str | Path,
    application,
    attention_icon_path: str | Path | None = None,
) -> tuple[TrayIndicator | None, str | None]:
    availability = tray_availability()
    if not availability.available:
        return None, availability.reason
    module, backend = load_indicator_backend()
    if module is None or backend is None:
        return None, "The tray backend disappeared while it was being loaded."
    try:
        menu = build_menu(application)
        indicator = module.Indicator.new(
            "dsh-desktop",
            "dsh-desktop",
            module.IndicatorCategory.APPLICATION_STATUS,
        )
        indicator.set_title("DeepSeek Harness")
        try:
            indicator.set_icon_full(str(icon_path), "DeepSeek Harness")
        except Exception:
            pass
        indicator.set_menu(menu)
        indicator.set_status(module.IndicatorStatus.ACTIVE)
    except Exception as exc:
        return None, f"Could not create the tray indicator: {exc}"
    return (
        TrayIndicator(
            indicator=indicator,
            module=module,
            backend=backend,
            menu=menu,
            icon_path=icon_path,
            attention_icon_path=attention_icon_path or icon_path,
        ),
        None,
    )
