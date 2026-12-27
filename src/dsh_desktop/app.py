"""GTK 3 + WebKitGTK 4.1 shell for the DeepSeek Harness Web UI.

The native layer intentionally does not reimplement the Harness frontend.  It
runs the real DSH Web app in a single GTK window and owns the host process,
navigation policy, dialogs, downloads and lifecycle.  That keeps every DSH
feature available while avoiding a second browser installation.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, WebKit2  # noqa: E402

from . import (  # noqa: E402
    __version__,
    attention,
    autostart,
    doctor,
    notify,
    presence,
    service_manage,
    tray,
)
from .cli import Options  # noqa: E402
from .host import HostManager, HostSpec, redact_text, redact_url  # noqa: E402
from .paths import (  # noqa: E402
    ICON_PATH,
    STYLE_PATH,
    TRAY_ICON_ATTENTION_PATH,
    TRAY_ICON_PATH,
)
from .service_state import active_service, effective_dsh_home  # noqa: E402
from .state import UiState, default_state_path  # noqa: E402

APP_ID = "dev.harness.DshDesktop"
APP_TITLE = "DeepSeek Harness"
APP_NAME = "DeepSeek Harness Desktop"
PLUGIN_INDEX_URL = (
    "https://cesarabc.github.io/deepseek-harness-desktop/plugin-index/index.json"
)
LOAD_TIMEOUT_SECONDS = 45
HOST_MONITOR_SECONDS = 2


# --------------------------------------------------------------------------- helpers
def _load_window_icon() -> GdkPixbuf.Pixbuf | None:
    try:
        return GdkPixbuf.Pixbuf.new_from_file_at_size(str(ICON_PATH), 128, 128)
    except GLib.Error:
        return None


def _make_label(
    text: str = "",
    *,
    style_class: str | None = None,
    wrap: bool = False,
    max_chars: int = 72,
    selectable: bool = False,
    xalign: float = 0.0,
) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_xalign(xalign)
    if wrap:
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(max_chars)
    label.set_selectable(selectable)
    if style_class:
        label.get_style_context().add_class(style_class)
    return label


def _button_label(label: str, style_class: str | None = None) -> Gtk.Button:
    button = Gtk.Button.new_with_label(label)
    if style_class:
        button.get_style_context().add_class(style_class)
    return button


def _save_uri(uri: str, parent: Gtk.Window | None) -> bool:
    """Hand an external http(s)/mailto URI to the desktop's default handler."""

    try:
        scheme = urlsplit(uri).scheme.lower()
    except ValueError:
        scheme = ""
    if scheme not in {"http", "https", "mailto"}:
        _alert(parent, "Link not opened", f"This link uses an unsupported scheme: {uri}")
        return False
    try:
        launched = Gio.AppInfo.launch_default_for_uri(uri, None)
    except GLib.Error as exc:
        _alert(
            parent,
            "Could not open the link",
            f"{uri}\n\n{exc.message}",
        )
        return False
    if launched is False:
        _alert(parent, "Could not open the link", f"No application is registered for {uri}")
        return False
    return True


def _alert(parent: Gtk.Window | None, title: str, message: str) -> None:
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.OK,
        text=title,
    )
    dialog.format_secondary_text(message)
    dialog.run()
    dialog.destroy()


def _is_internal_uri(uri: str | None, base_url: str | None) -> bool:
    """Whether *uri* belongs to the running Harness rather than the outside Web."""

    if not uri:
        return True
    lower = uri.lower()
    if lower == "about:blank" or lower.startswith(("about:", "blob:", "data:", "javascript:")):
        return True
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    scheme = parts.scheme.lower()
    if scheme in {"dsh-resource", "dsh-app", "file"}:
        return True
    if scheme not in {"http", "https"}:
        return False
    try:
        base = urlsplit(base_url or "")
    except ValueError:
        return False
    return (
        scheme == base.scheme.lower()
        and bool(parts.netloc)
        and parts.netloc.lower() == base.netloc.lower()
    )


def _download_notification(app: Gtk.Application, title: str, body: str) -> None:
    notification = Gio.Notification.new(title)
    notification.set_body(body)
    app.send_notification("dsh-download", notification)


def install_webview_settings(webview: WebKit2.WebView, *, debug: bool, zoom: float) -> None:
    settings = webview.get_settings()
    # These are all documented WebKitGTK 4.1 properties.  Keep them explicit so
    # the security-relevant defaults are visible in one place.
    for name, value in (
        ("enable-javascript", True),
        ("enable-developer-extras", debug),
        ("enable-write-console-messages-to-stdout", debug),
        ("javascript-can-open-windows-automatically", False),
        ("javascript-can-access-clipboard", False),
        ("media-playback-requires-user-gesture", True),
        ("allow-file-access-from-file-urls", False),
        ("allow-universal-access-from-file-urls", False),
    ):
        try:
            settings.set_property(name, value)
        except TypeError:
            pass
    webview.set_zoom_level(zoom)
    webview.set_hexpand(True)
    webview.set_vexpand(True)


def _ask_user_media(parent: Gtk.Window | None, request: WebKit2.UserMediaPermissionRequest) -> bool:
    devices = []
    if WebKit2.user_media_permission_is_for_audio_device(request):
        devices.append("microphone")
    if WebKit2.user_media_permission_is_for_video_device(request):
        devices.append("camera")
    if WebKit2.user_media_permission_is_for_display_device(request):
        devices.append("screen")
    if not devices:
        return False
    if len(devices) == 1:
        description = devices[0]
    else:
        description = ", ".join(devices[:-1]) + " and " + devices[-1]
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE,
        text=f"Allow {description} access?",
    )
    dialog.format_secondary_text(
        f"DeepSeek Harness requested your {description} for local DSH features "
        "such as voice input. Only allow this if you started the action. "
        "Other websites cannot ask the desktop shell for this permission."
    )
    dialog.add_button("_Cancel", Gtk.ResponseType.CANCEL)
    allow = dialog.add_button("_Allow", Gtk.ResponseType.OK)
    allow.get_style_context().add_class("suggested-action")
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    response = dialog.run()
    dialog.destroy()
    return response == Gtk.ResponseType.OK


def install_permissions(
    webview: WebKit2.WebView,
    base_url_getter,
    parent_getter,
    *,
    notifications_enabled_getter=lambda: True,
) -> None:
    """Handle browser permissions for the local Harness."""

    def on_permission_request(view: WebKit2.WebView, request, *_args) -> bool:
        if not _is_internal_uri(view.get_uri(), base_url_getter()):
            request.deny()
            return True
        if isinstance(request, WebKit2.ClipboardPermissionRequest):
            request.allow()
        elif isinstance(request, WebKit2.NotificationPermissionRequest):
            try:
                enabled = bool(notifications_enabled_getter())
            except Exception:
                enabled = False
            if enabled:
                request.allow()
            else:
                request.deny()
        elif isinstance(request, WebKit2.UserMediaPermissionRequest):
            if _ask_user_media(parent_getter(), request):
                request.allow()
            else:
                request.deny()
        else:
            request.deny()
        return True

    webview.connect("permission-request", on_permission_request)


def install_web_notifications(
    webview: WebKit2.WebView,
    *,
    app: "HarnessApplication",
    base_url_getter,
    notifications_enabled_getter=lambda: True,
) -> None:
    """Turn DSH-origin WebKit notifications into native desktop notifications."""

    def on_show_notification(view: WebKit2.WebView, notification, *_args) -> bool:
        try:
            enabled = bool(notifications_enabled_getter())
        except Exception:
            enabled = False
        if not enabled or not _is_internal_uri(view.get_uri(), base_url_getter()):
            return True
        try:
            app.show_web_notification(notification)
        except Exception:
            pass
        return True

    webview.connect("show-notification", on_show_notification)


def install_script_dialogs(webview: WebKit2.WebView, parent_getter) -> None:
    """Use native GTK dialogs for alert/confirm/prompt instead of WebKit's defaults."""

    def on_script_dialog(_view, dialog, *_args) -> bool:
        parent = parent_getter()
        kind = dialog.get_dialog_type()
        message = dialog.get_message() or ""

        if kind == WebKit2.ScriptDialogType.ALERT:
            box = Gtk.MessageDialog(
                transient_for=parent,
                modal=True,
                message_type=Gtk.MessageType.INFO,
                buttons=Gtk.ButtonsType.OK,
                text="DeepSeek Harness",
            )
            box.format_secondary_text(message)
            box.run()
            box.destroy()
            return True

        if kind in {
            WebKit2.ScriptDialogType.CONFIRM,
            WebKit2.ScriptDialogType.BEFORE_UNLOAD_CONFIRM,
        }:
            box = Gtk.MessageDialog(
                transient_for=parent,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text="DeepSeek Harness",
            )
            box.format_secondary_text(message)
            response = box.run()
            box.destroy()
            dialog.confirm_set_confirmed(response == Gtk.ResponseType.YES)
            return True

        if kind == WebKit2.ScriptDialogType.PROMPT:
            box = Gtk.MessageDialog(
                transient_for=parent,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.OK_CANCEL,
                text="DeepSeek Harness",
            )
            box.format_secondary_text(message)
            entry = Gtk.Entry()
            entry.set_text(dialog.prompt_get_default_text() or "")
            entry.set_activates_default(True)
            box.get_content_area().pack_start(entry, False, False, 0)
            box.set_default_response(Gtk.ResponseType.OK)
            box.show_all()
            response = box.run()
            value = entry.get_text()
            box.destroy()
            if response == Gtk.ResponseType.OK:
                dialog.confirm_set_confirmed(True)
                dialog.prompt_set_text(value)
            else:
                dialog.confirm_set_confirmed(False)
            return True

        return False

    webview.connect("script-dialog", on_script_dialog)


def _sanitize_filename(name: str | None) -> str:
    candidate = Path(name or "").name.strip()
    if candidate in {"", ".", ".."}:
        return "download"
    return candidate


def install_file_dialogs(
    webview: WebKit2.WebView, parent_getter, *, debug: bool = False
) -> None:
    """Native attach-file dialog for the WebView."""

    # GtkNativeDialog does not take a reference to itself while it is visible.
    # The pending request and the dialog must stay alive until the response
    # arrives, otherwise Python frees the dialog before it has been shown.
    active_dialogs = set()

    def on_file_chooser(_view, request, *_args) -> bool:
        parent = parent_getter()
        if debug:
            print("dsh-desktop: file chooser requested", file=sys.stderr, flush=True)
        chooser = Gtk.FileChooserNative.new(
            "Attach Files",
            parent,
            Gtk.FileChooserAction.OPEN,
            "_Attach",
            "_Cancel",
        )
        chooser.set_select_multiple(request.get_select_multiple())
        chooser.set_modal(True)
        try:
            mime_filter = request.get_mime_types_filter()
            if mime_filter is not None:
                chooser.add_filter(mime_filter)
        except (AttributeError, TypeError):
            pass

        def on_response(dialog, response):
            try:
                if debug:
                    accepted = response == Gtk.ResponseType.ACCEPT
                    print(
                        f"dsh-desktop: file chooser closed ({'accepted' if accepted else 'cancelled'})",
                        file=sys.stderr,
                        flush=True,
                    )
                if response == Gtk.ResponseType.ACCEPT:
                    request.select_files(dialog.get_filenames())
                else:
                    request.cancel()
            finally:
                active_dialogs.discard(dialog)
                dialog.destroy()

        # The signal connection alone does not keep the GObject alive. Keep a
        # strong reference until the response (or cancellation) removes it.
        active_dialogs.add(chooser)
        chooser.connect("response", on_response)
        chooser.show()
        return True

    webview.connect("run-file-chooser", on_file_chooser)


def install_download_handler(app: Gtk.Application, parent_getter) -> None:
    """Save-download dialog for downloads started by any WebView in this process."""

    def choose_destination(parent: Gtk.Window | None, suggested: str | None) -> str | None:
        chooser = Gtk.FileChooserNative.new(
            "Save File",
            parent,
            Gtk.FileChooserAction.SAVE,
            "_Save",
            "_Cancel",
        )
        chooser.set_do_overwrite_confirmation(True)
        chooser.set_current_name(_sanitize_filename(suggested))
        downloads = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if downloads and Path(downloads).is_dir():
            chooser.set_current_folder(downloads)
        response = chooser.run()
        destination = chooser.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        chooser.destroy()
        return destination

    def on_download_started(_context, download, *_args):
        def on_decide_destination(dl, suggested_filename, *_decide_args):
            parent = parent_getter()
            destination = choose_destination(parent, suggested_filename)
            if not destination:
                dl.cancel()
                return True
            try:
                dl.set_allow_overwrite(True)
                dl.set_destination(destination)
            except (AttributeError, GLib.Error):
                dl.cancel()
            return True

        def on_finished(dl, *_finished_args):
            destination = dl.get_destination() or ""
            _download_notification(app, "Download complete", Path(destination).name or "File saved")

        def on_failed(dl, error, *_failed_args):
            try:
                if error.matches(WebKit2.download_error_quark(), WebKit2.DownloadError.CANCELLED_BY_USER):
                    return
            except (AttributeError, TypeError):
                pass
            _download_notification(app, "Download failed", getattr(error, "message", "Could not save the file"))

        download.connect("decide-destination", on_decide_destination)
        download.connect("finished", on_finished)
        download.connect("failed", on_failed)

    WebKit2.WebContext.get_default().connect("download-started", on_download_started)


def install_webview_common(
    webview: WebKit2.WebView,
    *,
    debug: bool,
    zoom: float,
    parent_getter,
    base_url_getter,
    app: "HarnessApplication",
    notifications_enabled_getter=lambda: True,
) -> None:
    install_webview_settings(webview, debug=debug, zoom=zoom)
    install_permissions(
        webview,
        base_url_getter,
        parent_getter,
        notifications_enabled_getter=notifications_enabled_getter,
    )
    install_web_notifications(
        webview,
        app=app,
        base_url_getter=base_url_getter,
        notifications_enabled_getter=notifications_enabled_getter,
    )
    install_script_dialogs(webview, parent_getter)
    install_file_dialogs(webview, parent_getter, debug=debug)


def install_css() -> None:
    provider = Gtk.CssProvider()
    try:
        provider.load_from_path(str(STYLE_PATH))
    except GLib.Error as exc:
        print(f"dsh-desktop: could not load stylesheet: {exc.message}", file=sys.stderr)
        return
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


# --------------------------------------------------------------------- popup window
class PopupWindow(Gtk.ApplicationWindow):
    """A narrow popup used only for local DSH windows and account sign-in handoff."""

    def __init__(
        self,
        app: "HarnessApplication",
        owner: "HarnessWindow",
        *,
        related_view: WebKit2.WebView,
        base_url: str,
        debug: bool,
        zoom: float,
    ):
        super().__init__(application=app)
        self.app = app
        self.owner = owner
        self.base_url = base_url
        self._closing = False
        self.set_title(APP_TITLE)
        self.set_default_size(1100, 760)
        self.set_transient_for(owner)
        self.set_destroy_with_parent(True)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_TITLE)
        self.set_titlebar(header)
        self.header = header

        # WebKitGTK requires views returned from ::create to share the opener's
        # web process and network session.  This is not optional: using a plain
        # WebView here can crash the UI process when JavaScript calls
        # window.open().
        self.webview = WebKit2.WebView.new_with_related_view(related_view)
        install_webview_common(
            self.webview,
            debug=debug,
            zoom=zoom,
            parent_getter=lambda: self if not self._closing else self.owner,
            base_url_getter=lambda: self.base_url,
            app=self.app,
            notifications_enabled_getter=lambda: self.owner._state.notifications_enabled,
        )
        self.webview.connect("notify::title", self._on_title)
        self.webview.connect("decide-policy", self._on_decide_policy)
        self.webview.connect("create", self._on_create)
        self.webview.connect("web-process-crashed", self._on_crashed)
        self.webview.connect("ready-to-show", self._on_ready_to_show)
        try:
            self.webview.connect("close", self._on_webview_close)
        except TypeError:
            pass
        self.add(self.webview)

        self.connect("destroy", self._on_destroy)
        self.connect("delete-event", self._on_delete)
        icon = _load_window_icon()
        if icon is not None:
            self.set_icon(icon)

    # --------------------------------------------------------------- behavior
    def _on_ready_to_show(self, *_args):
        # WebKitGTK explicitly requires the new view not to be shown before
        # ::ready-to-show, especially for views returned from ::create.
        self.show_all()
        self.present()

    def _on_title(self, view, *_args):
        title = (view.get_title() or "").strip()
        self.header.set_title(title or APP_TITLE)
        self.set_title(title or APP_TITLE)

    def _on_decide_policy(self, _view, decision, decision_type):
        if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri() if action is not None else None
        if uri and not _is_internal_uri(uri, self.base_url):
            decision.ignore()
            _save_uri(uri, self.owner if not self._closing else None)
            GLib.idle_add(self._close_after_external)
            return True
        return False

    def _on_create(self, view, navigation_action):
        return self.owner._on_create(view, navigation_action)

    def _on_webview_close(self, *_args):
        self.destroy()
        return True

    def _on_crashed(self, _view, *_args):
        # A crashed popup is not useful; let the user retry from the main UI.
        GLib.idle_add(self._close_after_external)
        return True

    def _close_after_external(self):
        if not self._closing:
            self.destroy()
        return False

    def _on_delete(self, *_args):
        self._closing = True
        return False

    def _on_destroy(self, *_args):
        self._closing = True
        self.owner._popup_destroyed(self)

    def set_webview_zoom(self, zoom: float) -> None:
        self.webview.set_zoom_level(zoom)


# ------------------------------------------------------------ background host
class BackgroundHostDialog(Gtk.Dialog):
    """Native status and controls for the optional systemd background host."""

    def __init__(self, window: "HarnessWindow"):
        super().__init__(title="Background Host", transient_for=window, modal=False)
        self._window = window
        self.closed = False
        self._busy = False
        self._status: service_manage.ServiceStatus | None = None
        self._generation = 0
        self.set_default_size(660, -1)
        self.add_button("_Close", Gtk.ResponseType.CLOSE)

        area = self.get_content_area()
        area.set_spacing(12)
        area.set_border_width(18)

        intro = _make_label(
            "The background host keeps DSH available after this window closes. It runs "
            "as a user systemd service and starts at login when enabled. Enabling it "
            "stops the host that this window started and switches the window to the "
            "background host once it is ready.",
            wrap=True,
            max_chars=88,
        )
        area.pack_start(intro, False, False, 0)

        self.status_label = _make_label(
            "Checking background host…",
            style_class="error-title",
            wrap=True,
            max_chars=74,
        )
        area.pack_start(self.status_label, False, False, 0)
        self.detail_label = _make_label(
            "", style_class="dim-label", wrap=True, max_chars=88, selectable=True
        )
        area.pack_start(self.detail_label, False, False, 0)
        self.enabled_label = _make_label(
            "", style_class="dim-label", wrap=True, max_chars=88
        )
        area.pack_start(self.enabled_label, False, False, 0)

        self.lifetime_label = _make_label(
            "Closing the window stops a Host that this window started. The background "
            "Host is a user systemd service: it survives the window and starts at login "
            "when enabled. It stops when you disable it or log out. To keep it running "
            "without an interactive login, run:",
            style_class="dim-label",
            wrap=True,
            max_chars=88,
        )
        area.pack_start(self.lifetime_label, False, False, 0)
        linger = _make_label(
            "loginctl enable-linger $USER",
            style_class="setup-command",
            selectable=True,
        )
        area.pack_start(linger, False, False, 0)

        self.result_label = _make_label("", wrap=True, max_chars=88, selectable=True)
        area.pack_start(self.result_label, False, False, 0)
        self.hint_label = _make_label(
            "",
            style_class="diagnostics",
            wrap=True,
            max_chars=92,
            selectable=True,
        )
        area.pack_start(self.hint_label, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self.disable_button = _button_label("Stop and Disable")
        self.disable_button.connect("clicked", lambda *_: self._start("disable"))
        buttons.pack_start(self.disable_button, False, False, 0)
        self.restart_button = _button_label("Restart Now")
        self.restart_button.connect("clicked", lambda *_: self._start("restart"))
        buttons.pack_start(self.restart_button, False, False, 0)
        self.enable_button = _button_label("Enable at Login and Start", "suggested-action")
        self.enable_button.connect("clicked", lambda *_: self._start("enable"))
        buttons.pack_start(self.enable_button, False, False, 0)
        area.pack_start(buttons, False, False, 4)

        self.spinner = Gtk.Spinner()
        self.spinner.set_halign(Gtk.Align.CENTER)
        area.pack_start(self.spinner, False, False, 0)

        self.connect("response", self._on_response)
        self.connect("destroy", self._on_destroy)
        self.connect("delete-event", self._on_delete_event)
        self.show_all()
        self.result_label.hide()
        self.hint_label.hide()
        self.spinner.hide()
        self._refresh_status()

    # --------------------------------------------------------------- behavior
    def _on_response(self, _dialog, response: int) -> None:
        if response in {Gtk.ResponseType.CLOSE, Gtk.ResponseType.DELETE_EVENT}:
            self.destroy()

    def _on_delete_event(self, *_args) -> bool:
        self.destroy()
        return True

    def _on_destroy(self, *_args) -> None:
        self.closed = True
        self._window._background_host_dialog_destroyed(self)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self.spinner.show()
            self.spinner.start()
        else:
            self.spinner.stop()
            self.spinner.hide()
        self._update_buttons()

    def _update_buttons(self) -> None:
        status = self._status
        available = bool(status is not None and status.systemd_available)
        installed = bool(status is not None and status.installed)
        active = bool(status is not None and status.active)
        enabled = bool(status is not None and status.enabled)
        busy = self._busy
        if busy or not available:
            self.enable_button.set_sensitive(False)
            self.disable_button.set_sensitive(False)
            self.restart_button.set_sensitive(False)
        else:
            self.enable_button.set_sensitive(not (active and enabled))
            self.disable_button.set_sensitive(installed and (active or enabled))
            self.restart_button.set_sensitive(installed and active)
        if status is None or not status.systemd_available:
            self.enable_button.set_label("Enable at Login and Start")
        elif active and enabled:
            self.enable_button.set_label("Enabled at Login")
        elif active:
            self.enable_button.set_label("Enable at Login")
        elif installed and enabled:
            self.enable_button.set_label("Start Now")
        else:
            self.enable_button.set_label("Enable at Login and Start")

    def _refresh_status(self) -> None:
        self._generation += 1
        generation = self._generation
        self._set_busy(True)
        self.status_label.set_text("Checking background host…")
        self.detail_label.set_text("")
        self.enabled_label.set_text("")

        def worker() -> None:
            status = None
            error = None
            try:
                status = service_manage.service_status()
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self._status_loaded, generation, status, error)

        threading.Thread(
            target=worker, name="dsh-background-status", daemon=True
        ).start()

    def _status_loaded(self, generation, status, error):
        if self.closed or generation != self._generation:
            return False
        self._status = status
        self._apply_status(status, error)
        self._set_busy(False)
        return False

    def _apply_status(self, status, error) -> None:
        if status is None:
            self.status_label.set_text("Could not read the background host status")
            self.detail_label.set_text(redact_text(error or "Unknown error"))
            self.enabled_label.set_text("")
            return
        self.status_label.set_text(status.label)
        details = {
            "not-installed": (
                "The optional background host is not installed. Enable it to keep DSH "
                "running after this window closes."
            ),
            "unavailable": (
                "The app still works with a host managed for this window, but the "
                "background host cannot be configured until a user systemd manager is available."
            ),
            "external": (
                "A background host not owned by dsh-desktop-host.service is running. "
                "This dialog will not stop it; stop that host yourself before enabling this service."
            ),
            "starting": (
                "The user service is active. Waiting for the Host to publish its launch URL."
            ),
            "stopped": "The user unit is installed but not running.",
            "active": "The background Host is running and the desktop app attaches to it automatically.",
        }
        self.detail_label.set_text(
            details.get(status.state, "The background Host is running.")
        )
        if status.installed:
            self.enabled_label.set_text(
                f"Start at login: {'yes' if status.enabled else 'no'}"
            )
        elif status.external_host:
            self.enabled_label.set_text(
                "A background host is running outside the managed user service."
            )
        else:
            self.enabled_label.set_text("")

    def _start(self, action: str) -> None:
        if self._busy:
            return
        if self._status is None or not self._status.systemd_available:
            return
        self._set_busy(True)
        self.result_label.set_text("Working…")
        self.result_label.show()
        self.hint_label.hide()
        self._window.run_background_action(self, action)

    def operation_finished(self, result, error) -> None:
        if self.closed:
            return
        if result is not None:
            message = result.message
            hints = result.hints
        elif error:
            message = f"Operation failed: {error}"
            hints = ()
        else:
            message = "The operation did not complete."
            hints = ()
        self.result_label.set_text(redact_text(message))
        self.result_label.show()
        if hints:
            self.hint_label.set_text(redact_text("\n".join(hints)))
            self.hint_label.show()
        else:
            self.hint_label.hide()
        self._refresh_status()


# --------------------------------------------------- desktop integration dialog
class DesktopIntegrationDialog(Gtk.Dialog):
    """Opt-in tray, tray-close, login and window-notification preferences."""

    def __init__(self, window: "HarnessWindow"):
        super().__init__(
            title="Desktop Integration",
            transient_for=window,
            modal=True,
        )
        self._window = window
        self._updating = False
        self._availability = tray.tray_availability()
        self.set_default_size(680, -1)
        self.add_button("_Close", Gtk.ResponseType.CLOSE)

        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(18)

        intro = _make_label(
            "These preferences apply to your user account. The app never installs "
            "system packages or DSH plugins; the background notification plugin is "
            "optional and installed separately from DSH's Discover tab.",
            wrap=True,
            max_chars=90,
        )
        area.pack_start(intro, False, False, 0)

        self.tray_status_label = _make_label(
            "", style_class="dim-label", wrap=True, max_chars=90, selectable=True
        )
        area.pack_start(self.tray_status_label, False, False, 0)

        self.tray_check = Gtk.CheckButton(label="Show a tray icon")
        self.tray_check.connect("toggled", self._on_tray_toggled)
        area.pack_start(self.tray_check, False, False, 0)
        tray_desc = _make_label(
            "Adds Open, Restart background host, Stop background host, Open Host in "
            "browser and Quit. KDE Plasma, Xfce with a StatusNotifier tray, and GNOME "
            "with the AppIndicator extension can show it. The app keeps working without it.",
            style_class="dim-label",
            wrap=True,
            max_chars=90,
        )
        tray_desc.set_margin_start(24)
        area.pack_start(tray_desc, False, False, 0)

        self.close_check = Gtk.CheckButton(
            label="Close the window to the tray instead of quitting"
        )
        self.close_check.connect("toggled", self._on_close_toggled)
        area.pack_start(self.close_check, False, False, 0)
        close_desc = _make_label(
            "Available only while the tray icon is active. Closing to the tray keeps "
            "the Host this window started running until you choose Quit; an enabled "
            "background Host service survives either way.",
            style_class="dim-label",
            wrap=True,
            max_chars=90,
        )
        close_desc.set_margin_start(24)
        area.pack_start(close_desc, False, False, 0)

        self.start_check = Gtk.CheckButton(
            label="Start DeepSeek Harness Desktop at login, minimized to the tray"
        )
        self.start_check.connect("toggled", self._on_start_toggled)
        area.pack_start(self.start_check, False, False, 0)
        start_desc = _make_label(
            "Writes a per-user XDG autostart entry. Requires the tray; the background "
            "Host service has its own separate at-login switch under Background Host.",
            style_class="dim-label",
            wrap=True,
            max_chars=90,
        )
        start_desc.set_margin_start(24)
        area.pack_start(start_desc, False, False, 0)

        self.notify_check = Gtk.CheckButton(
            label="Show desktop notifications while the window is open"
        )
        self.notify_check.connect("toggled", self._on_notify_toggled)
        area.pack_start(self.notify_check, False, False, 0)
        notify_desc = _make_label(
            "DSH-origin WebKit notifications become native notifications; clicking one "
            "focuses the app. Non-DSH origins are denied. When the window is hidden, "
            "notifications come from the optional DSH notification plugin and turn "
            "the tray icon orange until you open the window.",
            style_class="dim-label",
            wrap=True,
            max_chars=90,
        )
        notify_desc.set_margin_start(24)
        area.pack_start(notify_desc, False, False, 0)

        plugin_note = _make_label(
            "For completed turns, failures and approvals with only the background Host "
            "running, install the Desktop notifications plugin from the curated index:\n"
            + PLUGIN_INDEX_URL,
            style_class="dim-label",
            wrap=True,
            max_chars=90,
            selectable=True,
        )
        area.pack_start(plugin_note, False, False, 4)

        self.message_label = _make_label(
            "", style_class="dim-label", wrap=True, max_chars=90, selectable=True
        )
        area.pack_start(self.message_label, False, False, 0)

        self.connect("response", self._on_response)
        self.show_all()
        self._update()

    def _on_response(self, _dialog, response: int) -> None:
        if response == Gtk.ResponseType.CLOSE:
            self.destroy()

    def _set_message(self, text: str) -> None:
        self.message_label.set_text(text)

    def _update(self) -> None:
        window = self._window
        state = window._state
        tray_active = window._tray is not None
        backend_ready = tray_active or self._availability.available
        self._updating = True
        try:
            self.tray_check.set_active(bool(state.tray_enabled))
            self.tray_check.set_sensitive(backend_ready or state.tray_enabled)
            self.close_check.set_active(bool(state.close_to_tray))
            self.close_check.set_sensitive(tray_active)
            self.start_check.set_active(bool(state.start_at_login))
            self.start_check.set_sensitive(tray_active or state.start_at_login)
            self.notify_check.set_active(bool(state.notifications_enabled))
        finally:
            self._updating = False
        if tray_active:
            text = f"Tray active ({window._tray.backend})."
        elif state.tray_enabled:
            reason = window._tray_reason or self._availability.reason or "unknown reason"
            text = f"Tray unavailable: {reason}"
        elif self._availability.available:
            text = f"Tray available ({self._availability.backend})."
        else:
            text = f"Tray unavailable: {self._availability.reason}"
        self.tray_status_label.set_text(text)

    def _on_tray_toggled(self, _button) -> None:
        if self._updating:
            return
        window = self._window
        state = window._state
        desired = self.tray_check.get_active()
        state.tray_enabled = desired
        if not desired:
            state.close_to_tray = False
            state.start_at_login = False
            window._close_tray()
            window._sync_autostart()
            window._save_state()
            self._set_message("Tray icon disabled.")
            self._update()
            return
        ok, reason = window._sync_tray()
        if not ok:
            state.tray_enabled = False
            state.close_to_tray = False
            state.start_at_login = False
            window._sync_autostart()
            window._save_state()
            self._set_message(f"Could not enable the tray: {reason}")
        else:
            window._save_state()
            self._set_message("Tray icon enabled.")
        self._update()

    def _on_close_toggled(self, _button) -> None:
        if self._updating:
            return
        self._window._state.close_to_tray = self.close_check.get_active()
        self._window._save_state()

    def _on_start_toggled(self, _button) -> None:
        if self._updating:
            return
        window = self._window
        state = window._state
        desired = self.start_check.get_active()
        if desired and window._tray is None:
            self.start_check.set_active(False)
            return
        state.start_at_login = desired
        ok, reason = window._sync_autostart()
        if not ok:
            state.start_at_login = not desired
            window._sync_autostart()
            self._set_message(f"Could not update the login entry: {reason}")
        else:
            self._set_message(
                "The app will start minimized in the tray at login."
                if desired
                else "The app will not start at login."
            )
        window._save_state()
        self._update()

    def _on_notify_toggled(self, _button) -> None:
        if self._updating:
            return
        enabled = self.notify_check.get_active()
        self._window._state.notifications_enabled = enabled
        self._window._save_state()
        self._set_message(
            "Desktop notifications while the window is open are enabled."
            if enabled
            else "Desktop notifications while the window is open are disabled."
        )


# --------------------------------------------------------------------- main window
class HarnessWindow(Gtk.ApplicationWindow):
    def __init__(self, app: "HarnessApplication", options: Options):
        super().__init__(application=app)
        self.app = app
        self.options = options
        self._state_path = default_state_path()
        self._state = UiState.load(self._state_path)
        self._closing = False
        self._cleaned = False
        self._destroyed = False
        self._generation = 0
        self._host: HostManager | None = None
        self._host_url: str | None = None
        self._background_service = False
        self._starting = False
        self._zoom = self._state.zoom
        self._popups: set[PopupWindow] = set()
        self._monitor_id = 0
        self._load_watchdog_id = 0
        self._find_timeout_id = 0
        self._last_find_text = ""
        self._setup_report: doctor.DoctorReport | None = None
        self._setup_generation = 0
        self._setup_checking = False
        self._background_dialog: BackgroundHostDialog | None = None
        self._background_busy = False
        self._switching_background = False
        self._tray: tray.TrayIndicator | None = None
        self._tray_reason: str | None = None
        self._shown = False
        self.started_minimized = False

        # The autostart .desktop file is the durable source of truth for the
        # login preference; state records it so the dialog stays in sync.
        autostart_installed = autostart.is_autostart_installed()
        if autostart_installed:
            self._state.start_at_login = True
            self._state.tray_enabled = True
        elif self._state.start_at_login:
            self._state.start_at_login = False

        self.set_title(APP_NAME)
        self.set_default_size(self._state.width, self._state.height)
        self.set_size_request(820, 520)
        icon = _load_window_icon()
        if icon is not None:
            self.set_icon(icon)

        self._build_actions()
        self._build_header()
        self._build_content()

        self.connect("delete-event", self._on_delete_event)
        self.connect("destroy", self._on_destroy)
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)
        presence.write_app_presence()
        self._sync_tray()
        self.started_minimized = bool(self.options.minimized and self._tray is not None)
        if not self.started_minimized:
            self.show_all()
            self._shown = True
        self._close_find(focus=False)
        self._show_loading("Checking prerequisites…")

        if self._shown and self._state.maximized:
            self.maximize()

        self._monitor_id = GLib.timeout_add_seconds(HOST_MONITOR_SECONDS, self._monitor_host)
        self._start_launch_checks()

    # ------------------------------------------------------------------ actions
    def _add_action(self, name: str, callback) -> Gio.SimpleAction:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", lambda *_args: callback())
        self.add_action(action)
        return action

    def _build_actions(self) -> None:
        self._back_action = self._add_action("back", self._action_back)
        self._forward_action = self._add_action("forward", self._action_forward)
        self._reload_action = self._add_action("reload", self._action_reload)
        self._find_action = self._add_action("find", self._action_find)
        self._zoom_in_action = self._add_action("zoom-in", lambda: self._set_zoom(self._zoom + 0.1))
        self._zoom_out_action = self._add_action("zoom-out", lambda: self._set_zoom(self._zoom - 0.1))
        self._zoom_reset_action = self._add_action("zoom-reset", lambda: self._set_zoom(1.0))
        self._add_action("fullscreen", self._action_fullscreen)
        self._open_browser_action = self._add_action("open-browser", self._action_open_browser)
        self._add_action("background-host", self._show_background_host)
        self._add_action("desktop-integration", self._show_desktop_integration)
        self._add_action("host-details", self._show_host_details)
        self._add_action("about", self._show_about)

        zoom_menu = Gio.Menu()
        zoom_menu.append("Zoom _In", "win.zoom-in")
        zoom_menu.append("Zoom _Out", "win.zoom-out")
        zoom_menu.append("_Actual Size", "win.zoom-reset")

        menu = Gio.Menu()
        menu.append("_Reload", "win.reload")
        menu.append("_Find in Page…", "win.find")
        menu.append_submenu("_Zoom", zoom_menu)
        menu.append("_Full Screen", "win.fullscreen")
        section = Gio.Menu()
        section.append("Open Host in _Browser", "win.open-browser")
        section.append("_Background Host…", "win.background-host")
        section.append("_Desktop Integration…", "win.desktop-integration")
        section.append("Host _Details…", "win.host-details")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("_About DeepSeek Harness Desktop", "win.about")
        section.append("_Quit", "app.quit")
        menu.append_section(None, section)
        self._menu = menu

    def _build_header(self) -> None:
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_TITLE)
        header.set_subtitle("Starting local host…")
        self.header = header

        self.back_button = Gtk.Button.new_from_icon_name("go-previous-symbolic", Gtk.IconSize.MENU)
        self.back_button.set_action_name("win.back")
        self.back_button.set_tooltip_text("Back (Alt+Left)")
        header.pack_start(self.back_button)

        self.forward_button = Gtk.Button.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU)
        self.forward_button.set_action_name("win.forward")
        self.forward_button.set_tooltip_text("Forward (Alt+Right)")
        header.pack_start(self.forward_button)

        self.reload_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.MENU)
        self.reload_button.set_action_name("win.reload")
        self.reload_button.set_tooltip_text("Reload (Ctrl+R)")
        header.pack_start(self.reload_button)

        self.menu_button = Gtk.MenuButton()
        self.menu_button.set_image(
            Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.MENU)
        )
        self.menu_button.set_always_show_image(True)
        self.menu_button.set_menu_model(self._menu)
        self.menu_button.set_tooltip_text("Main menu")
        header.pack_end(self.menu_button)

        self.set_titlebar(header)

    def _build_content(self) -> None:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Find bar ---------------------------------------------------------
        self.find_revealer = Gtk.Revealer()
        self.find_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.find_revealer.set_transition_duration(140)
        self.find_revealer.set_reveal_child(False)
        find_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        find_bar.set_border_width(6)
        find_bar.get_style_context().add_class("find-bar")
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Find in page")
        self.search_entry.set_width_chars(30)
        self.search_entry.connect("search-changed", self._on_find_changed)
        self.search_entry.connect("activate", self._on_find_next)
        self.search_entry.connect("next-match", self._on_find_next)
        self.search_entry.connect("previous-match", self._on_find_previous)
        self.search_entry.connect("stop-search", self._on_find_stop)
        find_bar.pack_start(self.search_entry, True, True, 0)
        self.find_count = Gtk.Label(label="")
        self.find_count.set_width_chars(10)
        self.find_count.set_xalign(0.5)
        self.find_count.get_style_context().add_class("find-count")
        find_bar.pack_start(self.find_count, False, False, 0)
        prev_button = Gtk.Button.new_from_icon_name("go-up-symbolic", Gtk.IconSize.MENU)
        prev_button.set_tooltip_text("Previous match (Shift+Enter)")
        prev_button.connect("clicked", lambda *_: self._on_find_previous())
        find_bar.pack_start(prev_button, False, False, 0)
        next_button = Gtk.Button.new_from_icon_name("go-down-symbolic", Gtk.IconSize.MENU)
        next_button.set_tooltip_text("Next match (Enter)")
        next_button.connect("clicked", lambda *_: self._on_find_next())
        find_bar.pack_start(next_button, False, False, 0)
        close_button = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
        close_button.set_tooltip_text("Close find bar (Esc)")
        close_button.connect("clicked", lambda *_: self._on_find_stop())
        find_bar.pack_start(close_button, False, False, 0)
        self.find_revealer.add(find_bar)
        outer.pack_start(self.find_revealer, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)

        # Web view ---------------------------------------------------------
        self.webview = WebKit2.WebView()
        install_webview_common(
            self.webview,
            debug=self.options.debug,
            zoom=self._zoom,
            parent_getter=lambda: self,
            base_url_getter=lambda: self._host_url,
            app=self.app,
            notifications_enabled_getter=lambda: self._state.notifications_enabled,
        )
        self.webview.connect("load-changed", self._on_load_changed)
        self.webview.connect("load-failed", self._on_load_failed)
        self.webview.connect("notify::title", self._on_title_changed)
        self.webview.connect("notify::uri", lambda *_: self._update_navigation())
        self.webview.connect("decide-policy", self._on_decide_policy)
        self.webview.connect("create", self._on_create)
        self.webview.connect("web-process-crashed", self._on_web_process_crashed)
        self.find_controller = self.webview.get_find_controller()
        try:
            self.find_controller.connect("found-text", self._on_find_found)
            self.find_controller.connect("failed-to-find-text", self._on_find_failed)
        except TypeError:
            pass
        self.stack.add_named(self.webview, "web")

        # Loading page -----------------------------------------------------
        loading_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        loading_page.set_halign(Gtk.Align.CENTER)
        loading_page.set_valign(Gtk.Align.CENTER)
        loading_page.set_hexpand(True)
        loading_page.set_vexpand(True)
        loading_page.get_style_context().add_class("splash")
        try:
            icon = Gtk.Image.new_from_file(str(ICON_PATH))
            icon.set_pixel_size(96)
            loading_page.pack_start(icon, False, False, 8)
        except GLib.Error:
            pass
        title = _make_label(APP_TITLE, style_class="splash-title", xalign=0.5)
        title.set_halign(Gtk.Align.CENTER)
        loading_page.pack_start(title, False, False, 0)
        self.loading_label = _make_label("", style_class="splash-caption", xalign=0.5)
        self.loading_label.set_halign(Gtk.Align.CENTER)
        loading_page.pack_start(self.loading_label, False, False, 0)
        self.loading_spinner = Gtk.Spinner()
        self.loading_spinner.set_size_request(32, 32)
        loading_page.pack_start(self.loading_spinner, False, False, 12)
        self.stack.add_named(loading_page, "loading")

        # Error page -------------------------------------------------------
        self.error_page = self._build_error_page()
        self.stack.add_named(self.error_page, "error")

        # First-run setup --------------------------------------------------
        self.setup_page = self._build_setup_page()
        self.stack.add_named(self.setup_page, "setup")

        # Start on the branded loading page, not on an empty WebView.
        self.stack.set_visible_child_name("loading")
        outer.pack_start(self.stack, True, True, 0)
        self.add(outer)

    def _build_error_page(self) -> Gtk.Widget:
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.get_style_context().add_class("error-page")
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)

        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        center.set_halign(Gtk.Align.CENTER)
        center.set_valign(Gtk.Align.CENTER)
        center.set_hexpand(True)
        center.set_vexpand(True)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.set_border_width(28)
        card.set_size_request(680, -1)
        card.get_style_context().add_class("error-card")

        self.error_title = _make_label("", style_class="error-title", wrap=True)
        card.pack_start(self.error_title, False, False, 0)
        self.error_message = _make_label("", style_class="error-message", wrap=True, max_chars=70)
        self.error_message.set_line_wrap_mode(Pango.WrapMode.WORD)
        card.pack_start(self.error_message, False, False, 0)

        self.error_details_scroller = Gtk.ScrolledWindow()
        self.error_details_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.error_details_scroller.set_size_request(-1, 155)
        self.error_details = Gtk.TextView()
        self.error_details.set_editable(False)
        self.error_details.set_cursor_visible(False)
        self.error_details.set_monospace(True)
        self.error_details.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.error_details.set_left_margin(10)
        self.error_details.set_right_margin(10)
        self.error_details.set_top_margin(8)
        self.error_details.set_bottom_margin(8)
        self.error_details.get_style_context().add_class("diagnostics")
        self.error_details_scroller.add(self.error_details)
        card.pack_start(self.error_details_scroller, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self.error_browser_button = _button_label("Open Host in Browser")
        self.error_browser_button.connect("clicked", lambda *_: self._action_open_browser())
        buttons.pack_start(self.error_browser_button, False, False, 0)
        copy_button = _button_label("Copy Details")
        copy_button.connect("clicked", lambda *_: self._copy_error_details())
        buttons.pack_start(copy_button, False, False, 0)
        retry_button = _button_label("Try Again", "suggested-action")
        retry_button.connect("clicked", lambda *_: self._action_retry())
        buttons.pack_start(retry_button, False, False, 0)
        card.pack_start(buttons, False, False, 4)

        center.pack_start(card, False, False, 24)
        scroller.add(center)
        return scroller

    def _build_setup_page(self) -> Gtk.Widget:
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.get_style_context().add_class("error-page")

        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        center.set_halign(Gtk.Align.CENTER)
        center.set_valign(Gtk.Align.CENTER)
        center.set_hexpand(True)
        center.set_vexpand(True)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.set_border_width(28)
        card.set_size_request(760, -1)
        card.get_style_context().add_class("error-card")

        try:
            icon = Gtk.Image.new_from_file(str(ICON_PATH))
            icon.set_pixel_size(64)
            card.pack_start(icon, False, False, 0)
        except GLib.Error:
            pass

        title = _make_label("Set up DeepSeek Harness Desktop", style_class="error-title", wrap=True)
        card.pack_start(title, False, False, 0)
        intro = _make_label(
            "This checks the pieces the app needs to run. It does not sign you in, and it "
            "does not change DSH profiles or credentials — model and provider login stays "
            "in DSH Settings.",
            style_class="dim-label",
            wrap=True,
            max_chars=88,
        )
        card.pack_start(intro, False, False, 0)
        self.setup_distro_label = _make_label(
            "", style_class="dim-label", wrap=True, max_chars=88
        )
        card.pack_start(self.setup_distro_label, False, False, 0)

        self.setup_checks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.pack_start(self.setup_checks_box, False, False, 4)

        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.setup_spinner = Gtk.Spinner()
        self.setup_spinner.set_size_request(20, 20)
        status_row.pack_start(self.setup_spinner, False, False, 0)
        self.setup_status_label = _make_label(
            "", style_class="dim-label", wrap=True, max_chars=86
        )
        status_row.pack_start(self.setup_status_label, True, True, 0)
        card.pack_start(status_row, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self.setup_copy_button = _button_label("Copy Commands")
        self.setup_copy_button.connect("clicked", lambda *_: self._setup_copy_commands())
        buttons.pack_start(self.setup_copy_button, False, False, 0)
        self.setup_retry_button = _button_label("Check Again")
        self.setup_retry_button.connect("clicked", lambda *_: self._run_setup_checks())
        buttons.pack_start(self.setup_retry_button, False, False, 0)
        self.setup_continue_button = _button_label("Continue", "suggested-action")
        self.setup_continue_button.connect("clicked", lambda *_: self._setup_continue())
        buttons.pack_start(self.setup_continue_button, False, False, 0)
        card.pack_start(buttons, False, False, 4)

        hint = _make_label(
            "Nothing is installed automatically: the commands above are suggestions for "
            "your distribution. Support report: dsh-desktop --doctor --json",
            style_class="dim-label",
            wrap=True,
            max_chars=88,
        )
        card.pack_start(hint, False, False, 0)

        center.pack_start(card, False, False, 24)
        scroller.add(center)
        return scroller

    # ------------------------------------------------------------- setup checks
    def _start_launch_checks(self) -> None:
        self._setup_generation += 1
        generation = self._setup_generation
        self._setup_checking = True
        self._show_loading("Checking prerequisites…")

        def worker() -> None:
            report = None
            error = None
            try:
                report = doctor.run_checks(
                    profile=self.options.profile,
                    dsh=self.options.dsh,
                    cwd=self.options.cwd,
                    startup_timeout=self.options.startup_timeout,
                    include_host_runtime=self.options.url is None,
                )
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self._launch_checks_done, generation, report, error)

        threading.Thread(target=worker, name="dsh-doctor", daemon=True).start()

    def _launch_checks_done(self, generation, report, error):
        if self._closing or generation != self._setup_generation:
            return False
        self._setup_checking = False
        if report is None:
            report = doctor.failure_report(error or "The prerequisite check failed.")
        if not self._state.setup_complete or not report.ok:
            self._show_setup(report)
        else:
            self._begin_host_start(self._new_host())
        return False

    def _show_setup(self, report: doctor.DoctorReport) -> None:
        self._apply_setup_report(report)
        self.loading_spinner.stop()
        self._close_find(focus=False)
        self.header.set_subtitle("Setup required")
        self.stack.set_visible_child_name("setup")
        self._update_actions()

    def _apply_setup_report(self, report: doctor.DoctorReport) -> None:
        self._setup_report = report
        self._setup_checking = False
        if report.distro.family:
            self.setup_distro_label.set_text(
                f"Detected: {report.distro.label}. Package commands use "
                f"{doctor.family_name(report.distro.family)} names."
            )
        else:
            self.setup_distro_label.set_text(
                f"Detected: {report.distro.label}. No distribution-specific command "
                "mapping is available, so generic hints are shown."
            )
        self._render_setup_checks(report)
        fixes = [
            check.fix
            for check in report.checks
            if check.fix and check.status != doctor.OK
        ]
        self.setup_copy_button.set_sensitive(bool(fixes))
        self.setup_retry_button.set_sensitive(True)
        self.setup_continue_button.set_sensitive(report.ok)
        self.setup_spinner.stop()
        self.setup_spinner.hide()
        if report.ok:
            self.setup_status_label.set_text(
                "All required checks passed. Press Continue to start the local harness."
            )
        else:
            self.setup_status_label.set_text(
                "Some required checks failed. Install the missing pieces, then press Check Again."
            )

    def _render_setup_checks(self, report: doctor.DoctorReport) -> None:
        for child in self.setup_checks_box.get_children():
            child.destroy()
        tags = {doctor.OK: "PASS", doctor.FAIL: "FAIL", doctor.WARN: "WARN"}
        classes = {
            doctor.OK: "check-ok",
            doctor.FAIL: "check-fail",
            doctor.WARN: "check-warn",
        }
        for check in report.checks:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row.get_style_context().add_class("setup-check")
            head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            tag = _make_label(
                tags.get(check.status, check.status.upper()),
                style_class=classes.get(check.status, "check-warn"),
            )
            tag.set_size_request(48, -1)
            head.pack_start(tag, False, False, 0)
            title = _make_label(
                check.title, style_class="setup-check-title", wrap=True, max_chars=88
            )
            head.pack_start(title, True, True, 0)
            row.pack_start(head, False, False, 0)
            if check.message:
                message = _make_label(
                    check.message,
                    style_class="dim-label",
                    wrap=True,
                    max_chars=92,
                    selectable=True,
                )
                message.set_margin_start(56)
                row.pack_start(message, False, False, 0)
            if check.fix and check.status != doctor.OK:
                fix = _make_label(
                    check.fix,
                    style_class="setup-command",
                    wrap=True,
                    max_chars=92,
                    selectable=True,
                )
                fix.set_margin_start(56)
                row.pack_start(fix, False, False, 0)
            self.setup_checks_box.pack_start(row, False, False, 0)
        self.setup_checks_box.show_all()

    def _run_setup_checks(self) -> None:
        if self._setup_checking or self._closing:
            return
        self._setup_generation += 1
        generation = self._setup_generation
        self._setup_checking = True
        self._setup_report = None
        for child in self.setup_checks_box.get_children():
            child.destroy()
        self.setup_status_label.set_text("Checking prerequisites…")
        self.setup_spinner.show()
        self.setup_spinner.start()
        self.setup_retry_button.set_sensitive(False)
        self.setup_continue_button.set_sensitive(False)
        self.setup_copy_button.set_sensitive(False)

        def worker() -> None:
            report = None
            error = None
            try:
                report = doctor.run_checks(
                    profile=self.options.profile,
                    dsh=self.options.dsh,
                    cwd=self.options.cwd,
                    startup_timeout=self.options.startup_timeout,
                    include_host_runtime=self.options.url is None,
                )
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self._setup_checks_done, generation, report, error)

        threading.Thread(target=worker, name="dsh-doctor-retry", daemon=True).start()

    def _setup_checks_done(self, generation, report, error):
        if self._closing or generation != self._setup_generation:
            return False
        self._setup_checking = False
        if report is None:
            report = doctor.failure_report(error or "The prerequisite check failed.")
        self._apply_setup_report(report)
        return False

    def _setup_continue(self) -> None:
        if self._closing or self._setup_checking or self._setup_report is None:
            return
        if not self._setup_report.ok:
            return
        self._show_loading("Starting the local harness…")
        self._begin_host_start(self._new_host())

    def _setup_copy_commands(self) -> None:
        if self._setup_report is None:
            return
        fixes = [
            check.fix
            for check in self._setup_report.checks
            if check.fix and check.status != doctor.OK
        ]
        if not fixes:
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text("\n".join(fixes), -1)
        clipboard.store()

    # -------------------------------------------------------------- host start
    def _new_host(self) -> HostManager:
        self._background_service = False
        if self.options.url is None and not self.options.no_background:
            try:
                background = active_service()
            except Exception:
                background = None
            if (
                background is not None
                and background.profile == self.options.profile
                and background.dsh_home == str(effective_dsh_home())
            ):
                self._background_service = True
                return HostManager(
                    HostSpec(
                        url=background.url,
                        profile=self.options.profile,
                        port=self.options.port,
                        dsh=self.options.dsh,
                        cwd=self.options.cwd,
                        startup_timeout=self.options.startup_timeout,
                    )
                )
        return HostManager(
            HostSpec(
                url=self.options.url,
                profile=self.options.profile,
                port=self.options.port,
                dsh=self.options.dsh,
                cwd=self.options.cwd,
                startup_timeout=self.options.startup_timeout,
            )
        )

    def _begin_host_start(self, manager: HostManager) -> None:
        if self._host is not None and self._host is not manager and self._host.is_running():
            self._host.stop()
        self._generation += 1
        generation = self._generation
        self._host = manager
        self._host_url = None
        self._starting = True
        self._update_actions()
        self._show_loading(
            "Connecting to the host…" if not manager.managed else "Starting the local harness…"
        )
        if self._background_service:
            subtitle = "Connecting to background host"
        elif manager.managed:
            subtitle = "Starting local host"
        else:
            subtitle = "Attached host"
        self.header.set_subtitle(subtitle)
        thread = threading.Thread(
            target=self._start_host_worker,
            args=(manager, generation),
            name="dsh-host-start",
            daemon=True,
        )
        thread.start()

    def _start_host_worker(self, manager: HostManager, generation: int) -> None:
        try:
            url = manager.start()
        except Exception as exc:  # HostManager reports expected failures as HostError.
            GLib.idle_add(self._host_started, generation, manager, None, str(exc))
            return
        GLib.idle_add(self._host_started, generation, manager, url, None)

    def _host_started(
        self,
        generation: int,
        manager: HostManager,
        url: str | None,
        error: str | None,
    ):
        if self._closing or generation != self._generation:
            return False
        self._starting = False
        if error or not url:
            message = error or "The host did not report a Web address."
            if self.options.debug:
                print(f"dsh-desktop: host start failed: {message}", file=sys.stderr)
                if manager.logs:
                    print(manager.logs, file=sys.stderr)
            self._show_error(
                "The harness host didn't start",
                message,
                self._diagnostics(manager),
                subtitle="Host unavailable",
            )
            self._update_actions()
            return False

        self._host_url = url
        if self.options.debug:
            print(f"dsh-desktop: host ready at {redact_url(url)}", file=sys.stderr)
        self.header.set_subtitle(self._host_subtitle())
        self._show_loading("Opening the interface…")
        self._update_actions()
        self._arm_load_watchdog()
        self.webview.load_uri(url)
        return False

    # ------------------------------------------------------------- host events
    def _monitor_host(self):
        if self._closing:
            return False
        self._update_tray_attention()
        if self._switching_background:
            return True
        if self._background_service and not self._starting:
            try:
                background = active_service()
            except Exception:
                background = None
            if background is not None:
                if self._host_url and background.url != self._host_url:
                    self._begin_host_start(self._new_host())
                return True
            if self._host_url and self.stack.get_visible_child_name() != "error":
                self._show_error(
                    "The background host stopped",
                    "The dsh-desktop-host user service is not running. Start it with "
                    "`systemctl --user start dsh-desktop-host.service`, then press "
                    "Try Again.",
                    self._diagnostics(),
                    subtitle="Background host stopped",
                )
                self._update_actions()
            return True
        if (
            self._host is not None
            and self._host.managed
            and self._host_url is not None
            and not self._starting
            and not self._host.is_running()
            and self.stack.get_visible_child_name() != "error"
        ):
            self._show_error(
                "The harness host stopped",
                "The local DeepSeek Harness process exited unexpectedly. Try starting it again.",
                self._diagnostics(),
                subtitle="Host stopped",
            )
            self._update_actions()
        return True

    def _action_retry(self) -> None:
        if self._closing:
            return
        if self._background_service:
            try:
                background = active_service()
            except Exception:
                background = None
            if background is None:
                self._show_error(
                    "The background host isn't running",
                    "Start the background host with `systemctl --user start "
                    "dsh-desktop-host.service`, then press Try Again.",
                    self._diagnostics(),
                    subtitle="Background host stopped",
                )
            else:
                self._begin_host_start(self._new_host())
            return
        if self._host is not None and self._host.managed and not self._host.is_running():
            self._begin_host_start(self._new_host())
            return
        if self._host_url:
            self._show_loading("Reloading the interface…")
            self._arm_load_watchdog()
            self.webview.reload()
        else:
            self._begin_host_start(self._new_host())

    # --------------------------------------------------------------- page events
    def _on_load_changed(self, _view, event) -> None:
        self._update_navigation()
        if event == WebKit2.LoadEvent.FINISHED:
            self._disarm_load_watchdog()
            if self._closing:
                return
            self._show_web()

    def _on_load_failed(self, _view, _event, uri, error, *_args):
        try:
            if error.matches(WebKit2.network_error_quark(), WebKit2.NetworkError.CANCELLED):
                return False
        except (AttributeError, TypeError):
            pass
        if self._closing:
            return True
        self._disarm_load_watchdog()
        self._show_error(
            "Couldn't open the harness interface",
            f"{redact_url(uri or 'The page')} could not be loaded.\n\n{getattr(error, 'message', str(error))}",
            self._diagnostics(),
            subtitle="Connection issue",
        )
        return True

    def _on_title_changed(self, view, *_args) -> None:
        title = (view.get_title() or "").strip()
        if not title:
            self.set_title(APP_NAME)
        elif APP_TITLE.casefold() in title.casefold():
            self.set_title(title)
        else:
            self.set_title(f"{title} — {APP_TITLE}")

    def _on_web_process_crashed(self, _view, *_args):
        if self._closing:
            return True
        self._disarm_load_watchdog()
        self._show_error(
            "The Web process stopped",
            "The page renderer exited unexpectedly. Try loading the interface again.",
            self._diagnostics(),
            subtitle="Web process stopped",
        )
        return True

    def _on_decide_policy(self, _view, decision, decision_type):
        if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri() if action is not None else None
        if uri and not _is_internal_uri(uri, self._host_url):
            decision.ignore()
            _save_uri(uri, self)
            return True
        return False

    def _on_create(self, _view, navigation_action):
        """Handle window.open(): local DSH windows stay here, external links leave."""

        uri = navigation_action.get_request().get_uri()
        if uri and not _is_internal_uri(uri, self._host_url):
            _save_uri(uri, self)
            return None
        popup = self._open_popup(_view)
        return popup.webview

    def _open_popup(self, related_view: WebKit2.WebView) -> PopupWindow:
        popup = PopupWindow(
            self.app,
            self,
            related_view=related_view,
            base_url=self._host_url or "",
            debug=self.options.debug,
            zoom=self._zoom,
        )
        self._popups.add(popup)
        return popup

    def _popup_destroyed(self, popup: PopupWindow) -> None:
        self._popups.discard(popup)

    def _close_popups(self) -> None:
        for popup in list(self._popups):
            try:
                popup.destroy()
            except Exception:
                pass
        self._popups.clear()

    def _close_background_dialog(self) -> None:
        dialog = self._background_dialog
        if dialog is None:
            return
        try:
            dialog.destroy()
        except Exception:
            pass
        self._background_dialog = None

    # --------------------------------------------------------------- view helpers
    def _show_loading(self, message: str) -> None:
        self._disarm_load_watchdog()
        self._close_find(focus=False)
        self.loading_label.set_text(message)
        self.loading_spinner.start()
        self.loading_spinner.show()
        self.stack.set_visible_child_name("loading")
        self._update_actions()

    def _show_web(self) -> None:
        self.loading_spinner.stop()
        self.stack.set_visible_child_name("web")
        if self._host is not None:
            self.header.set_subtitle(self._host_subtitle())
        if not self._state.setup_complete:
            self._state.setup_complete = True
            self._save_state()
        self._update_actions()
        self.webview.grab_focus()

    def _show_error(
        self,
        title: str,
        message: str,
        details: str | None = None,
        *,
        subtitle: str = "Host unavailable",
    ) -> None:
        self.loading_spinner.stop()
        self._close_find(focus=False)
        self.error_title.set_text(title)
        self.error_message.set_text(message)
        self.header.set_subtitle(subtitle)
        if details:
            self.error_details.get_buffer().set_text(details)
            # The scroller has no-show-all set so the initial show_all() does
            # not expose an empty diagnostics box.  Show the whole subtree.
            self.error_details_scroller.show_all()
        else:
            self.error_details_scroller.hide()
        if self._host_url or (self._host is not None and self._host.url):
            self.error_browser_button.show()
        else:
            self.error_browser_button.hide()
        self.stack.set_visible_child_name("error")
        self._update_actions()

    def _diagnostics(self, manager: HostManager | None = None) -> str:
        current = manager if manager is not None else self._host
        if current is None:
            return "No host has been created."
        if self._background_service and not current.managed:
            mode = "background host (systemd user service)"
        else:
            mode = "managed local host" if current.managed else "attached host"
        lines = [f"Mode: {mode}"]
        if current.managed:
            lines.extend(
                [
                    f"Profile: {self.options.profile}",
                    f"Executable: {current.dsh_path or self.options.dsh or 'not resolved'}",
                    f"Working directory: {self.options.cwd}",
                ]
            )
            command = current.command
            if command:
                lines.append("Command: " + " ".join(command))
        url = self._host_url or current.url
        if url:
            lines.append("Host URL: " + redact_url(url))
        if self._background_service and not current.managed:
            try:
                background_running = active_service() is not None
            except Exception:
                background_running = False
            lines.append("Background host active: " + ("yes" if background_running else "no"))
        else:
            lines.append("Host running: " + ("yes" if current.is_running() else "no"))
        logs = current.logs.splitlines()
        if logs:
            lines.append("")
            lines.append("Recent host output:")
            lines.extend(logs[-60:])
        return "\n".join(lines)

    def _host_subtitle(self) -> str:
        if self._background_service:
            return "Background host"
        if self._host is not None and not self._host.managed:
            return "Attached host"
        return "Managed local host"

    def _copy_error_details(self) -> None:
        buffer = self.error_details.get_buffer()
        start, end = buffer.get_bounds()
        text = (
            f"{self.error_title.get_text()}\n\n"
            f"{self.error_message.get_text()}\n\n"
            f"{buffer.get_text(start, end, True)}"
        )
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()

    # -------------------------------------------------------------------- navigation
    def _update_navigation(self) -> None:
        web = self.stack.get_visible_child_name() == "web"
        can_back = bool(web and self.webview.can_go_back())
        can_forward = bool(web and self.webview.can_go_forward())
        self._back_action.set_enabled(can_back)
        self._forward_action.set_enabled(can_forward)
        if hasattr(self, "_find_action"):
            self._find_action.set_enabled(web)

    def _update_actions(self) -> None:
        web = self.stack.get_visible_child_name() == "web"
        if hasattr(self, "_back_action"):
            self._back_action.set_enabled(bool(web and self.webview.can_go_back()))
            self._forward_action.set_enabled(bool(web and self.webview.can_go_forward()))
            self._find_action.set_enabled(web)
            self._open_browser_action.set_enabled(self._host_url is not None)
            self._zoom_in_action.set_enabled(web or self._host_url is not None)
            self._zoom_out_action.set_enabled(web or self._host_url is not None)
            self._zoom_reset_action.set_enabled(web or self._host_url is not None)

    def _action_back(self) -> None:
        if self.webview.can_go_back():
            self.webview.go_back()

    def _action_forward(self) -> None:
        if self.webview.can_go_forward():
            self.webview.go_forward()

    def _action_reload(self) -> None:
        if self._host_url and self.stack.get_visible_child_name() == "web":
            self._show_loading("Reloading the interface…")
            self._arm_load_watchdog()
            self.webview.reload()
        elif self.stack.get_visible_child_name() == "error":
            self._action_retry()

    def _action_find(self) -> None:
        if self.stack.get_visible_child_name() != "web":
            return
        self.find_revealer.set_reveal_child(True)
        self.search_entry.grab_focus()
        text = self.search_entry.get_text()
        self.search_entry.select_region(0, len(text))
        if text:
            self._find_now()

    def _action_fullscreen(self) -> None:
        window = self.get_window()
        if window is not None and window.get_state() & Gdk.WindowState.FULLSCREEN:
            self.unfullscreen()
        else:
            self.fullscreen()

    def _action_open_browser(self) -> None:
        if self._host_url:
            _save_uri(self._host_url, self)
        else:
            _alert(self, "Host is not available", "The DeepSeek Harness host has not published a Web address yet.")

    # ------------------------------------------------------------------ zoom
    def _set_zoom(self, zoom: float) -> None:
        zoom = max(0.5, min(2.0, round(zoom, 2)))
        self._zoom = zoom
        self.webview.set_zoom_level(zoom)
        for popup in list(self._popups):
            popup.set_webview_zoom(zoom)

    # ------------------------------------------------------------------ find
    def _arm_find_timer(self) -> None:
        if self._find_timeout_id:
            GLib.source_remove(self._find_timeout_id)
        self._find_timeout_id = GLib.timeout_add(160, self._find_after_delay)

    def _find_after_delay(self):
        self._find_timeout_id = 0
        self._find_now()
        return False

    def _find_now(self) -> None:
        if self.stack.get_visible_child_name() != "web":
            return
        text = self.search_entry.get_text()
        self.find_count.set_text("")
        if not text:
            self._last_find_text = ""
            try:
                self.find_controller.search("", WebKit2.FindOptions.NONE, 0)
            except (TypeError, AttributeError):
                pass
            return
        self._last_find_text = text
        self.find_controller.search(
            text,
            WebKit2.FindOptions.CASE_INSENSITIVE | WebKit2.FindOptions.WRAP_AROUND,
            1000,
        )

    def _on_find_changed(self, _entry) -> None:
        if not self.find_revealer.get_reveal_child():
            return
        if self._find_timeout_id:
            GLib.source_remove(self._find_timeout_id)
            self._find_timeout_id = 0
        self._arm_find_timer()

    def _on_find_next(self, *_args) -> None:
        if self._find_timeout_id:
            GLib.source_remove(self._find_timeout_id)
            self._find_timeout_id = 0
        text = self.search_entry.get_text()
        if not text:
            return
        if text != self._last_find_text:
            self._find_now()
        else:
            self.find_controller.search_next()

    def _on_find_previous(self, *_args) -> None:
        if self._find_timeout_id:
            GLib.source_remove(self._find_timeout_id)
            self._find_timeout_id = 0
        text = self.search_entry.get_text()
        if not text:
            return
        if text != self._last_find_text:
            self._find_now()
        else:
            self.find_controller.search_previous()

    def _on_find_found(self, _controller, count, *_args) -> None:
        self.find_count.set_text("1 match" if count == 1 else f"{count} matches")

    def _on_find_failed(self, *_args) -> None:
        self.find_count.set_text("No matches")

    def _on_find_stop(self, *_args) -> None:
        self._close_find(focus=True)

    def _close_find(self, *, focus: bool) -> None:
        if self._find_timeout_id:
            GLib.source_remove(self._find_timeout_id)
            self._find_timeout_id = 0
        self.find_revealer.set_reveal_child(False)
        self.search_entry.set_text("")
        self.find_count.set_text("")
        try:
            self.find_controller.search("", WebKit2.FindOptions.NONE, 0)
        except (TypeError, AttributeError):
            pass
        if focus and self.stack.get_visible_child_name() == "web":
            self.webview.grab_focus()

    # ---------------------------------------------------------- desktop integration
    def _sync_tray(self) -> tuple[bool, str | None]:
        if not self._state.tray_enabled:
            self._close_tray()
            return True, None
        if self._tray is not None:
            return True, None
        indicator, reason = tray.create_tray_indicator(
            TRAY_ICON_PATH, self.app, TRAY_ICON_ATTENTION_PATH
        )
        if indicator is None:
            self._tray_reason = reason
            return False, reason
        self._tray = indicator
        self._tray_reason = None
        return True, None

    def _close_tray(self) -> None:
        if self._tray is not None:
            self._tray.close()
            self._tray = None

    def _update_tray_attention(self) -> None:
        indicator = self._tray
        if indicator is None:
            return
        if self.get_visible():
            attention.clear_attention()
            indicator.set_attention(False)
            return
        indicator.set_attention(attention.has_attention())

    def _sync_autostart(self) -> tuple[bool, str | None]:
        try:
            if self._state.start_at_login:
                autostart.install_autostart()
            else:
                autostart.remove_autostart()
        except (OSError, ValueError) as exc:
            return False, str(exc)
        return True, None

    def _refresh_background_dialog(self) -> None:
        dialog = self._background_dialog
        if dialog is not None and not dialog.closed:
            try:
                dialog._refresh_status()
            except Exception:
                pass

    def present_window(self) -> None:
        if self._closing:
            return
        if not self._shown:
            self.show_all()
            self._shown = True
            if self._state.maximized:
                self.maximize()
        self.present()

    def _on_map(self, *_args) -> None:
        presence.write_shell_presence()
        attention.clear_attention()
        if self._tray is not None:
            self._tray.set_attention(False)

    def _on_unmap(self, *_args) -> None:
        presence.clear_shell_presence()

    # ------------------------------------------------------------------- dialogs
    def _show_background_host(self) -> None:
        if self._background_dialog is not None:
            self._background_dialog.present()
            return
        self._background_dialog = BackgroundHostDialog(self)

    def _show_desktop_integration(self) -> None:
        dialog = DesktopIntegrationDialog(self)
        try:
            dialog.run()
        finally:
            dialog.destroy()

    def _background_host_dialog_destroyed(self, dialog) -> None:
        if self._background_dialog is dialog:
            self._background_dialog = None

    def run_background_action(self, dialog, action: str) -> None:
        if self._background_busy:
            return
        self._background_busy = True
        should_release = (
            action == "enable"
            and self.options.url is None
            and self._host is not None
            and self._host.managed
            and not self._background_service
        )
        local_host = self._host if should_release else None
        if should_release:
            self._switching_background = True

        def worker() -> None:
            result = None
            error = None
            try:
                if local_host is not None:
                    local_host.stop()
                if action == "enable":
                    result = service_manage.enable_service(
                        str(service_manage.host_executable()),
                        restart_if_active=False,
                    )
                elif action == "disable":
                    result = service_manage.disable_service()
                else:
                    result = service_manage.restart_service()
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(
                self._background_action_done,
                dialog,
                action,
                result,
                error,
                should_release,
            )

        threading.Thread(
            target=worker, name="dsh-background-action", daemon=True
        ).start()

    def _background_action_done(self, dialog, action, result, error, should_release):
        if self._closing:
            return False
        self._background_busy = False
        if not getattr(dialog, "closed", False):
            dialog.operation_finished(result, error)
        ok = bool(result is not None and result.ok)
        reattach = False
        if action == "enable":
            if self.options.url is None:
                if ok:
                    reattach = True
                elif should_release:
                    reattach = True
        elif action in {"disable", "restart"}:
            if ok and self.options.url is None and self._background_service:
                reattach = True
        if reattach:
            self._begin_host_start(self._new_host())
        self._switching_background = False
        return False

    def _show_host_details(self) -> None:
        dialog = Gtk.Dialog(title="Host Details", transient_for=self, modal=True)
        dialog.add_button("_Close", Gtk.ResponseType.CLOSE)
        dialog.set_default_size(760, 560)
        area = dialog.get_content_area()
        area.set_spacing(10)
        area.set_border_width(16)

        summary = _make_label(
            "The DeepSeek Harness Web UI runs in this window.  The host process "
            "below owns the sessions, agents, plugins and credentials; this shell "
            "only renders the UI.",
            style_class="dim-label",
            wrap=True,
            max_chars=92,
        )
        area.pack_start(summary, False, False, 0)
        text = Gtk.TextView()
        text.set_editable(False)
        text.set_cursor_visible(False)
        text.set_monospace(True)
        text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text.set_left_margin(10)
        text.set_right_margin(10)
        text.set_top_margin(8)
        text.set_bottom_margin(8)
        text.get_style_context().add_class("diagnostics")
        text.get_buffer().set_text(self._diagnostics())
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.add(text)
        area.pack_start(scroller, True, True, 0)

        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def _show_about(self) -> None:
        about = Gtk.AboutDialog(transient_for=self, modal=True)
        about.set_program_name(APP_NAME)
        about.set_version(__version__)
        about.set_comments(
            "A native Linux desktop shell for DeepSeek Harness. It runs the real "
            "DSH Web UI in a WebKitGTK window instead of a browser tab."
        )
        about.set_license_type(Gtk.License.MIT_X11)
        about.set_authors(["DeepSeek Harness Desktop contributors"])
        about.set_copyright("Uses the DeepSeek Harness UI under its MIT license.")
        logo = _load_window_icon()
        if logo is not None:
            about.set_logo(logo)
        about.run()
        about.destroy()

    # ------------------------------------------------------------------ lifecycle
    def _arm_load_watchdog(self) -> None:
        self._disarm_load_watchdog()
        self._load_watchdog_id = GLib.timeout_add_seconds(
            LOAD_TIMEOUT_SECONDS, self._on_load_watchdog
        )

    def _disarm_load_watchdog(self) -> None:
        if self._load_watchdog_id:
            GLib.source_remove(self._load_watchdog_id)
            self._load_watchdog_id = 0

    def _on_load_watchdog(self):
        self._load_watchdog_id = 0
        if self._closing:
            return False
        if self.stack.get_visible_child_name() != "loading":
            return False
        if not self._host_url:
            return False
        self._show_error(
            "The interface is taking too long",
            f"The host answered, but the Web UI did not finish loading within "
            f"{LOAD_TIMEOUT_SECONDS} seconds.",
            self._diagnostics(),
            subtitle="Interface timeout",
        )
        self._update_actions()
        return False

    def _save_state(self) -> None:
        width, height = self._state.width, self._state.height
        maximized = self._state.maximized
        if self._shown and not self._destroyed:
            maximized = self.is_maximized()
            gdk_window = self.get_window()
            fullscreen = bool(
                gdk_window is not None
                and gdk_window.get_state() & Gdk.WindowState.FULLSCREEN
            )
            if not maximized and not fullscreen:
                current_width, current_height = self.get_size()
                if current_width > 0 and current_height > 0:
                    width, height = current_width, current_height
        try:
            UiState(
                width=width,
                height=height,
                maximized=maximized,
                zoom=self._zoom,
                setup_complete=self._state.setup_complete,
                tray_enabled=self._state.tray_enabled,
                close_to_tray=self._state.close_to_tray,
                start_at_login=self._state.start_at_login,
                notifications_enabled=self._state.notifications_enabled,
            ).save(self._state_path)
        except OSError:
            pass

    def _on_delete_event(self, *_args):
        if self._tray is not None and self._state.close_to_tray:
            self._save_state()
            self._close_popups()
            self._close_background_dialog()
            self.hide()
            return True
        self._closing = True
        self._save_state()
        self._close_popups()
        self._close_background_dialog()
        return False

    def _on_destroy(self, *_args):
        self._closing = True
        self._destroyed = True
        self._close_popups()
        self._close_background_dialog()
        self._close_tray()
        presence.clear_shell_presence()
        presence.clear_app_presence()
        attention.clear_attention()

    def cleanup(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        self._closing = True
        try:
            self._save_state()
        finally:
            if self._monitor_id:
                GLib.source_remove(self._monitor_id)
                self._monitor_id = 0
            self._disarm_load_watchdog()
            if self._find_timeout_id:
                GLib.source_remove(self._find_timeout_id)
                self._find_timeout_id = 0
            self._close_popups()
            self._close_background_dialog()
            self._close_tray()
            presence.clear_shell_presence()
            presence.clear_app_presence()
            attention.clear_attention()
            if self._host is not None:
                self._host.stop()
                if self.options.debug:
                    print("dsh-desktop: host stopped", file=sys.stderr)


# ------------------------------------------------------------------ application
class HarnessApplication(Gtk.Application):
    def __init__(self, options: Options):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.options = options
        self.window: HarnessWindow | None = None
        self._window_destroyed = False
        self._signal_sources: list[int] = []
        self._web_notifications: dict[str, object] = {}
        self._web_notification_sequence = 0

    # --------------------------------------------------------------- lifecycle
    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        install_css()
        install_download_handler(self, lambda: self.window)
        try:
            Gtk.Window.set_default_icon_from_file(str(ICON_PATH))
        except GLib.Error:
            pass

        for action, accels in {
            "win.back": ["<Alt>Left"],
            "win.forward": ["<Alt>Right"],
            "win.reload": ["<Primary>r", "F5"],
            "win.find": ["<Primary>f"],
            "win.zoom-in": ["<Primary>plus", "<Primary>equal"],
            "win.zoom-out": ["<Primary>minus"],
            "win.zoom-reset": ["<Primary>0"],
            "win.fullscreen": ["F11"],
            "app.quit": ["<Primary>q"],
        }.items():
            self.set_accels_for_action(action, accels)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_args: self.quit())
        self.add_action(quit_action)

        present_action = Gio.SimpleAction.new("present", None)
        present_action.connect("activate", lambda *_args: self._present_window())
        self.add_action(present_action)

        open_browser_action = Gio.SimpleAction.new("open-host-browser", None)
        open_browser_action.connect(
            "activate", lambda *_args: self._on_open_host_browser_action()
        )
        self.add_action(open_browser_action)

        restart_action = Gio.SimpleAction.new("restart-background-host", None)
        restart_action.connect(
            "activate", lambda *_args: self._start_tray_host_action("restart")
        )
        self.add_action(restart_action)

        stop_action = Gio.SimpleAction.new("stop-background-host", None)
        stop_action.connect(
            "activate", lambda *_args: self._start_tray_host_action("stop")
        )
        self.add_action(stop_action)

        click_action = Gio.SimpleAction.new(
            "notification-click", GLib.VariantType.new("s")
        )
        click_action.connect("activate", self._on_notification_click)
        self.add_action(click_action)

        for signum in (2, 15):  # SIGINT, SIGTERM
            try:
                source_id = GLib.unix_signal_add(GLib.PRIORITY_HIGH, signum, self._on_unix_signal)
                if source_id:
                    self._signal_sources.append(source_id)
            except (AttributeError, TypeError):
                pass

    def _on_unix_signal(self) -> bool:
        self.quit()
        return True

    # --------------------------------------------------------- tray/notification actions
    def _present_window(self) -> None:
        if self.window is not None and not self._window_destroyed:
            self.window.present_window()
        else:
            self.activate()

    def _on_open_host_browser_action(self) -> None:
        window = self.window
        if window is None or self._window_destroyed or not window._host_url:
            self._notify_desktop(
                "dsh-open-host",
                "Host is not available",
                "The desktop app has not published a Web address yet.",
            )
            return
        window._action_open_browser()

    def _start_tray_host_action(self, action: str) -> None:
        def worker() -> None:
            result = None
            error = None
            try:
                if action == "restart":
                    result = service_manage.restart_service()
                else:
                    result = service_manage.stop_service()
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self._tray_host_action_done, action, result, error)

        threading.Thread(
            target=worker, name=f"dsh-tray-{action}", daemon=True
        ).start()

    def _tray_host_action_done(self, action, result, error):
        if self.window is not None and not self._window_destroyed:
            self.window._refresh_background_dialog()
        if result is not None:
            title = "Background host" if result.ok else "Background host action failed"
            body = result.message
        else:
            title = "Background host action failed"
            body = error or "The operation did not complete."
        self._notify_desktop("dsh-background-action", title, body)
        return False

    def _notification_icon(self):
        try:
            return Gio.FileIcon.new(Gio.File.new_for_path(str(ICON_PATH)))
        except Exception:
            return None

    def _notify_desktop(
        self,
        identifier: str,
        title: str,
        body: str,
        *,
        focus: bool = True,
    ) -> None:
        clean_title, clean_body = notify.notification_payload(title, body)
        notification = Gio.Notification.new(clean_title)
        if clean_body:
            notification.set_body(clean_body)
        icon = self._notification_icon()
        if icon is not None:
            try:
                notification.set_icon(icon)
            except Exception:
                pass
        if focus:
            try:
                notification.set_default_action("app.present")
            except Exception:
                pass
        try:
            self.send_notification(identifier, notification)
        except Exception:
            pass

    def show_web_notification(self, notification) -> None:
        self._web_notification_sequence += 1
        key = f"dsh-web-{self._web_notification_sequence}"
        self._web_notifications[key] = notification
        while len(self._web_notifications) > 32:
            self._web_notifications.pop(next(iter(self._web_notifications)))
        title = ""
        body = ""
        try:
            title = notification.get_title() or ""
            body = notification.get_body() or ""
        except Exception:
            pass
        clean_title, clean_body = notify.notification_payload(title, body)
        native = Gio.Notification.new(clean_title)
        if clean_body:
            native.set_body(clean_body)
        icon = self._notification_icon()
        if icon is not None:
            try:
                native.set_icon(icon)
            except Exception:
                pass
        try:
            native.set_default_action_and_target(
                "app.notification-click", GLib.Variant("s", key)
            )
        except Exception:
            try:
                native.set_default_action("app.present")
            except Exception:
                pass
        try:
            self.send_notification(key, native)
        except Exception:
            self._web_notifications.pop(key, None)
        else:
            window = self.window
            if (
                window is not None
                and not self._window_destroyed
                and not window.get_visible()
            ):
                attention.mark_attention()

    def _on_notification_click(self, _action, parameter) -> None:
        try:
            key = parameter.get_string()
        except Exception:
            key = ""
        notification = self._web_notifications.pop(key, None)
        self._present_window()
        if notification is not None:
            try:
                notification.clicked()
            except Exception:
                pass

    def do_activate(self) -> None:
        if self.window is None or self._window_destroyed:
            self._window_destroyed = False
            self.window = HarnessWindow(self, self.options)
            self.window.connect("destroy", self._on_window_destroyed)
            if not self.window.started_minimized:
                self.window.present_window()
            return
        self.window.present_window()

    def _on_window_destroyed(self, *_args) -> None:
        self._window_destroyed = True

    def do_shutdown(self) -> None:
        try:
            for source_id in self._signal_sources:
                try:
                    GLib.source_remove(source_id)
                except Exception:
                    pass
            self._signal_sources.clear()
            if self.window is not None:
                self.window.cleanup()
                self.window = None
        finally:
            presence.clear_shell_presence()
            presence.clear_app_presence()
            attention.clear_attention()
            Gtk.Application.do_shutdown(self)


def run(options: Options) -> int:
    app = HarnessApplication(options)
    return int(app.run([sys.argv[0]]) or 0)
