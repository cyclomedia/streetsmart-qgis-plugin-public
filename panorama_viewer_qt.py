# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2026 Cyclomedia Technology B.V.
#
# Added in 2026 for the Qt6 / QGIS 4 port; see CHANGES.md.
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Shows a QtWebEngine browser with the Street Smart Panorama viewer.

Replaces the cefpython3 viewer. Runs as a standalone subprocess launched by the
plugin and talks to QGIS over localhost TCP in both directions; it never
imports qgis.

Architecture notes that matter when changing this file:

* The wire protocol is unchanged. Newline-terminated ``command|args`` strings,
  both directions, same escaping. ``command_getter`` and ``command_handler``
  are untouched.
* ``_QtBrowserAdapter`` presents the two methods ``command_handler`` expects
  from the old CEF browser object (``ExecuteFunction`` / ``CloseBrowser``), so
  that dispatch table needed no changes.
* The page JavaScript calls bare globals (``js_cone`` and friends). The
  bootstrap script installs those globals as delegates to the QWebChannel
  object, so neither ``panorama_viewer_index.js`` nor the injected
  initialisation JavaScript needed editing.
"""
import argparse
import json
import logging
import os
import queue
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Tuple

def _load_env_file():
    """Applies KEY=VALUE lines from a `viewer_env` file next to the plugin.

    Rendering experiments need to set variables that must be in place *before*
    Qt is imported -- QTWEBENGINE_CHROMIUM_FLAGS, QSG_RHI_BACKEND,
    QT_OPENGL and so on. Setting those in a shell does not work in practice:
    the viewer inherits QGIS's environment, so they would have to be exported
    in whatever shell launched QGIS, and QGIS is normally started from the
    Start Menu or Dock.

    A file read at startup avoids that entirely. Format is one KEY=VALUE per
    line; blank lines and lines starting with # are ignored. Existing
    environment variables are overwritten, so the file always wins.

    Returns a list of the keys applied, for the startup banner.
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "viewer_env")
    applied = []
    try:
        with open(path, "r") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key:
                    os.environ[key] = value.strip()
                    applied.append(key)
    except OSError:
        pass
    return applied


_ENV_FILE_KEYS = _load_env_file()


def _install_qt_message_handler():
    """Routes Qt's own messages to stderr.

    Qt's default handler on Windows writes qDebug/qWarning output to the system
    debug channel (OutputDebugString) when no console is attached, and the
    viewer is spawned detached. So Qt messages -- including the
    qt.webenginecontext startup banner that reports the GL backend and whether
    shared GL is in use -- never reached the captured output log on Windows,
    even with QT_LOGGING_RULES set correctly.

    Installing an explicit handler makes that output land in stderr on every
    platform, which is where the parent process is redirecting from.
    """
    from PyQt6.QtCore import qInstallMessageHandler  # noqa: PLC0415

    def handler(_mode, _context, message):
        try:
            print("[Qt] {}".format(message), file=sys.stderr, flush=True)
        except Exception:  # pylint: disable=broad-except
            pass

    qInstallMessageHandler(handler)


def _gl_debug_enabled():
    """True if WebGL instrumentation should be injected.

    An environment variable alone proved impractical: the viewer inherits
    QGIS's environment, so the variable has to be set in the shell that
    launches QGIS. Launching from the Start Menu or Dock -- which is how people
    actually start it -- silently skips it, and the first attempt at
    reproducing the depth-map flicker produced a log with no instrumentation
    in it at all.

    A marker file next to the plugin needs no relaunch ritual: create
    `gl_debug`, reopen the viewer, delete it when finished.
    """
    if os.environ.get("STREETSMART_GL_DEBUG"):
        return True
    marker = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "gl_debug")
    return os.path.exists(marker)


def _default_chromium_flags():
    """Chromium switches for the embedded browser.

    QTWEBENGINE_CHROMIUM_FLAGS *replaces* the flag string, it does not append,
    so anything set here is the complete list.

    --no-sandbox is required on every platform, not just Linux. It was briefly
    restricted to Linux on the assumption that it was a Linux-only workaround;
    that broke the viewer on Windows outright, with the page served correctly
    but loadFinished reporting ok=False -- the render process failing to start.
    The viewer is spawned detached and in its own process group, which is
    evidently not an environment the Chromium sandbox tolerates here.

    This does disable the Chromium sandbox, which is a real cost: the viewer
    loads remote content, so the renderer is the process you would most want
    sandboxed. Narrowing it (rather than removing it) means finding out which
    part of the detached spawn the sandbox objects to, and should be done with
    a Windows machine to test on -- not by reasoning about it.

    No GPU switches are set. The CEF viewer passed enable-gpu-rasterization,
    enable-zero-copy and enable-webgl, but those are defaults in current
    Chromium. It also passed use-gl=Desktop, which forces native OpenGL instead
    of ANGLE; that is a real behavioural difference on Windows and is left off
    deliberately, since ANGLE is generally the more robust path there. Use the
    override below to A/B it rather than guessing --- and confirm with
    port_verify/gpu_probe.py, which reports the actual renderer.
    """
    flags = ["--no-sandbox"]

    # Route Chromium's own logging to stderr so the parent's redirect captures
    # it. Without this its GPU, compositor and renderer diagnostics are
    # invisible: on Windows Chromium logs to the system debug channel
    # (OutputDebugString), not stderr, so a redirected pipe stays empty even
    # while the engine is reporting errors. That is exactly why the first
    # captured viewer log contained only this process's own prints and none of
    # the shared-image/mailbox messages we were looking for.
    #
    # log-level=2 is ERROR and above: low volume, and the messages that matter
    # for rendering faults (shared image, mailbox, MakeCurrent, context lost)
    # are all logged at ERROR.
    flags += ["--enable-logging=stderr", "--log-level=2"]

    if _gl_debug_enabled():
        flags[-1] = "--log-level=0"      # diagnostic mode: down to INFO

    return " ".join(flags)


# STREETSMART_CHROMIUM_FLAGS replaces the defaults entirely, for experimenting
# with rendering backends without editing this file. Example on Windows:
#   set STREETSMART_CHROMIUM_FLAGS=--use-gl=desktop
if _gl_debug_enabled():
    # Reports the selected GL backend and context details at startup.  The
    # compositor category is separate and covers Chromium-to-Qt texture import,
    # which is the path implicated by the Windows black-tile flicker.
    #
    # Appended, not setdefault: QGIS sets QT_LOGGING_RULES in some
    # configurations, and setdefault would then silently do nothing -- which is
    # one of two reasons the banner never appeared on Windows.
    _existing_rules = os.environ.get("QT_LOGGING_RULES", "")
    _wanted_rules = (
        "qt.webenginecontext.debug=true",
        "qt.webengine.compositor=true",
    )
    for _wanted_rule in _wanted_rules:
        if _wanted_rule not in _existing_rules:
            _existing_rules = (
                _existing_rules + ";" + _wanted_rule if _existing_rules
                else _wanted_rule)
    os.environ["QT_LOGGING_RULES"] = _existing_rules
    # Qt's Windows graphics troubleshooting guidance recommends QSG_INFO for
    # reporting the chosen RHI device/backend.  Do not affect normal runs.
    os.environ.setdefault("QSG_INFO", "1")

_override = os.environ.get("STREETSMART_CHROMIUM_FLAGS")
if _override is not None:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = _override
else:
    # setdefault, not assignment: an externally set QTWEBENGINE_CHROMIUM_FLAGS
    # (from QGIS or the user's environment) still wins, as it did before.
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                          _default_chromium_flags())


def _configure_linux_webengine_paths():
    """Points QtWebEngine at its helper/resources when Qt's defaults miss.

    In the QGIS Flatpak (KDE runtime), Qt lives in the multiarch layout
    (/usr/lib/x86_64-linux-gnu/...), but the bundled PyQt6 reports a
    different prefix, so QtWebEngine searches /usr/lib/libexec and
    /usr/bin for QtWebEngineProcess and finds nothing -- the viewer then
    runs windowless with only that complaint in the log. The same prefix
    mismatch can hide the resources directory (qtwebengine_resources.pak,
    icudtl.dat). Both have official env-var overrides; discover and set
    them when, and only when, the default locations are wrong.
    """
    import glob as _glob  # noqa: PLC0415
    from PyQt6.QtCore import QLibraryInfo  # noqa: PLC0415

    if not os.environ.get("QTWEBENGINEPROCESS_PATH"):
        default_dir = QLibraryInfo.path(
            QLibraryInfo.LibraryPath.LibraryExecutablesPath)
        if not os.path.isfile(os.path.join(default_dir,
                                           "QtWebEngineProcess")):
            patterns = [
                "/usr/lib/*/libexec/QtWebEngineProcess",   # multiarch (Flatpak KDE, Debian/Ubuntu)
                "/usr/libexec/qt6/QtWebEngineProcess",     # Fedora qt6
                "/usr/libexec/QtWebEngineProcess",
                "/usr/lib/qt6/libexec/QtWebEngineProcess",  # Arch
                "/usr/lib64/qt6/libexec/QtWebEngineProcess",
                "/app/lib/*/libexec/QtWebEngineProcess",   # app-bundled Qt
                "/app/lib/libexec/QtWebEngineProcess",
            ]
            for pattern in patterns:
                hits = [h for h in sorted(_glob.glob(pattern))
                        if os.access(h, os.X_OK)]
                if hits:
                    os.environ["QTWEBENGINEPROCESS_PATH"] = hits[0]
                    print("QtWebEngineProcess override: {}".format(hits[0]),
                          file=sys.stderr)
                    break

    if not os.environ.get("QTWEBENGINE_RESOURCES_PATH"):
        default_data = QLibraryInfo.path(QLibraryInfo.LibraryPath.DataPath)
        marker = "qtwebengine_resources.pak"
        if not os.path.isfile(os.path.join(default_data, "resources",
                                           marker)):
            patterns = [
                "/usr/share/qt6/resources",
                "/usr/lib/*/qt6/resources",
                "/usr/lib/qt6/resources",
                "/usr/lib64/qt6/resources",
                "/app/share/qt6/resources",
            ]
            for pattern in patterns:
                for directory in sorted(_glob.glob(pattern)):
                    if os.path.isfile(os.path.join(directory, marker)):
                        os.environ["QTWEBENGINE_RESOURCES_PATH"] = directory
                        print("QtWebEngine resources override: {}".format(
                            directory), file=sys.stderr)
                        return


if sys.platform.startswith("linux"):
    _configure_linux_webengine_paths()

from PyQt6.QtCore import (QCoreApplication, QFile, QIODevice, QObject,  # noqa: E402
                          Qt, QTimer, QUrl, pyqtSlot)
from PyQt6.QtWebChannel import QWebChannel  # noqa: E402
# NB: on Qt6 these live in QtWebEngineCore, not QtWebEngineWidgets. Only
# QWebEngineView is in the widgets module.
from PyQt6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile,  # noqa: E402
                                   QWebEngineScript)
from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from logger import Logger  # pylint: disable=import-error  # noqa: E402
from logger import log  # pylint: disable=import-error  # noqa: E402
from command_getter import CommandGetter, channel_token, sign  # pylint: disable=import-error  # noqa: E402
from command_handler import CommandHandler  # pylint: disable=import-error  # noqa: E402
from panorama_init_js import generate_init_javascript  # pylint: disable=import-error  # noqa: E402
from viewer_branding import configure_qt_application  # noqa: E402
from viewer_proxy import add_proxy_arguments, apply_qt_proxy  # noqa: E402
from profile_paths import QT_PROFILE, browser_profile_dir  # noqa: E402

# Renderer-string fragments of Mesa's CPU rasterizers.
_SOFTWARE_GL_MARKERS = ("llvmpipe", "softpipe", "swrast", "software rasterizer")

# Added when only a software renderer is available (VMs without 3D
# acceleration, remote desktops, machines without a working GPU driver).

_SOFTWARE_GL_FLAGS = ("--ignore-gpu-blocklist", "--disable-gpu-compositing")


def _query_gl_renderer():
    """Returns the GL_RENDERER string of a throw-away OpenGL context.

    Returns "" when a context can be created but the string cannot be read,
    and None when no OpenGL context can be created at all. Must run after
    QApplication exists and before the first QtWebEngine object is created.
    """
    import ctypes  # noqa: PLC0415
    from PyQt6.QtGui import QOffscreenSurface, QOpenGLContext  # noqa: PLC0415

    surface = QOffscreenSurface()
    surface.create()
    context = QOpenGLContext()
    if not context.create() or not context.makeCurrent(surface):
        surface.destroy()
        return None
    try:
        get_string = None
        address = context.getProcAddress(b"glGetString")
        if address:
            get_string = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_uint)(
                int(address))
        else:
            for name in ("libGL.so.1", "libGLESv2.so.2"):
                try:
                    get_string = ctypes.CDLL(name).glGetString
                    get_string.restype = ctypes.c_char_p
                    get_string.argtypes = [ctypes.c_uint]
                    break
                except (OSError, AttributeError):
                    continue
        if get_string is None:
            return ""
        raw = get_string(0x1F01)  # GL_RENDERER
        return raw.decode("utf-8", "replace") if raw else ""
    finally:
        context.doneCurrent()
        surface.destroy()


def _apply_software_gl_fallback():
    """Adds the software-rendering Chromium switches when needed (Linux only).

    Machines with a real GPU are left untouched. A STREETSMART_CHROMIUM_FLAGS
    override (viewer_env or environment) always wins, so the fallback can be
    switched off without a code change. Any failure here means "no change":
    the worst case is the previous behaviour.

    Returns a short description for the startup banner.
    """
    if not sys.platform.startswith("linux"):
        return "not checked (not Linux)"
    if os.environ.get("STREETSMART_CHROMIUM_FLAGS") is not None:
        return "not checked (STREETSMART_CHROMIUM_FLAGS override)"
    try:
        renderer = _query_gl_renderer()
    except Exception as error:  # pylint: disable=broad-except
        return "check failed ({}) - no change".format(error)

    if renderer is None:
        software, label = True, "no OpenGL context"
    else:
        software = any(m in renderer.lower() for m in _SOFTWARE_GL_MARKERS)
        label = renderer or "unknown renderer"
    if not software:
        return "{} - hardware, no change".format(label)

    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
    flags += [f for f in _SOFTWARE_GL_FLAGS if f not in flags]
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)
    return "{} - software, fallback applied".format(label)


standalone = False
if __name__ == "__main__":
    # Keep __main__ out of the log names, as the CEF viewer did.
    __name__ = os.path.splitext(os.path.basename(__file__))[0]
    standalone = True

_HOST = "localhost"
_INDEX_URI = "panorama_viewer_index.html"
_STREETSMART_DIRECT_URL = (
    "https://streetsmart.cyclomedia.com/api/v26.3/api-dotnet.html")
_QUEUE_INTERVAL_MS = 50

log_port = 0
temp_list = []


# --------------------------------------------------------------------------
# Messaging back to QGIS (migrated unchanged from the CEF viewer)
# --------------------------------------------------------------------------
class _SendToQGIS:  # pylint: disable=too-few-public-methods
    """Sends a message to the plugin's TCP listener."""

    def __init__(self, streetsmart_port: int):
        self.port = streetsmart_port

    def send_message(self, msg: str):
        """Sends a message to the QGIS TCP server in a parallel thread."""
        _SendMessageInThread((_HOST, self.port),
                             sign(msg, channel_token())).start()

    def send_message_synchronously(self, msg: str):
        """Sends a critical message before process shutdown can discard it."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(2)
                sock.connect((_HOST, self.port))
                sock.sendall(bytes(sign(msg, channel_token()) + "\n",
                                   "utf-8"))
        except OSError:
            logging.debug("Could not deliver critical message to QGIS")


class _SendMessageInThread(threading.Thread):
    """Sends one message to QGIS without blocking the GUI thread."""

    def __init__(self, address: Tuple[str, int], msg: str):
        threading.Thread.__init__(self, daemon=True)
        self.msg = msg
        self.address = address

    def run(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.connect(self.address)
                sock.sendall(bytes(self.msg + "\n", "utf-8"))
            except OSError:
                # Not the message itself: it starts with the channel secret.
                logging.debug("Could not deliver a message to %s",
                              self.address)


# --------------------------------------------------------------------------
# Python <-> JavaScript bridge
# --------------------------------------------------------------------------
class _JsBridge(QObject):
    """Exposed to page JavaScript as ``qgisBridge``.

    Slot names mirror the CEF binding names, so the shim can install them as
    globals under exactly the names the existing page scripts already call.
    Only @pyqtSlot-decorated methods are visible over QWebChannel.
    """

    def __init__(self, viewer):
        super().__init__()
        self._viewer = viewer

    @pyqtSlot(str)
    def js_cone(self, msg):
        """Viewer position/orientation changed."""
        self._viewer.command_sender.send_message("cone|{}".format(msg))

    @pyqtSlot(str)
    def js_measure(self, msg):
        """Active measurement changed."""
        self._viewer.command_sender.send_message("measure|{}".format(msg))

    @pyqtSlot()
    def js_initialized(self):
        """Street Smart API finished initialising."""
        self._viewer.panorama_viewer_initialized = True
        # Progress for QGIS's loading window; older plugins ignore it.
        self._viewer.command_sender.send_message("initialized")

    @pyqtSlot(str)
    def js_oauth_user(self, msg):
        """The page's oidc client rotated the OAuth tokens.

        Forwarded so QGIS can store them: the identity server invalidates a
        refresh token once used, so without this the copy QGIS holds for the
        WFS layer goes stale the first time the viewer renews.
        """
        self._viewer.command_sender.send_message_synchronously(
            "oauthuser|{}".format(msg))

    @pyqtSlot(str)
    def js_oauth_diagnostic(self, msg):
        """How signing in went, as seen from the page.

        The Street Smart API swallows sign-in failures into a console line;
        this is the only way the reason reaches a log the user can find.
        """
        logging.warning("OAuth diagnostic: %s", msg)
        self._viewer.command_sender.send_message("oauthdiag|{}".format(msg))

    @pyqtSlot()
    def js_window_loaded(self):
        """Page finished loading.

        Goes through notify_window_loaded() rather than sending directly: the
        loadFinished signal reports the same event, and QGIS answers
        "windowloaded" with initapi, so sending it twice initialises the
        Street Smart API twice.
        """
        self._viewer.notify_window_loaded()


# Installs js_cone / js_measure / js_initialized / js_window_loaded as globals
# delegating to the QWebChannel object.
#
# The pending queue is load-bearing: panorama_viewer_index.js calls
# js_window_loaded() from a window 'load' handler, which can fire before the
# channel handshake completes. Without queueing, QGIS would occasionally never
# receive "windowloaded" and would wait forever.
_BRIDGE_SHIM_JS = r"""
(function () {
    if (window.__qgisBridgeReady) { return; }
    var pending = [];
    function stub(name) {
        return function () {
            var args = Array.prototype.slice.call(arguments);
            if (window.__qgisBridge) {
                window.__qgisBridge[name].apply(window.__qgisBridge, args);
            } else {
                pending.push([name, args]);
            }
        };
    }
    window.js_cone          = stub('js_cone');
    window.js_measure       = stub('js_measure');
    window.js_initialized   = stub('js_initialized');
    window.js_window_loaded = stub('js_window_loaded');
    window.js_oauth_user    = stub('js_oauth_user');
    window.js_oauth_diagnostic = stub('js_oauth_diagnostic');
    window.__qgisBridgeReady = true;

    new QWebChannel(qt.webChannelTransport, function (channel) {
        window.__qgisBridge = channel.objects.qgisBridge;
        for (var i = 0; i < pending.length; i++) {
            window.__qgisBridge[pending[i][0]].apply(
                window.__qgisBridge, pending[i][1]);
        }
        pending = [];
    });
})();
"""


# Opt-in WebGL instrumentation, enabled with STREETSMART_GL_DEBUG=1.
#
# Toggling the Street Smart depth map (tilde key) swaps shaders and render
# targets. If that flickers and will not switch back, the usual cause is WebGL
# contexts being lost -- Chromium caps how many live at once and drops the
# oldest, and the cap is reached sooner under some compositing paths. This
# reports context creation, loss and restore into the normal log, turning that
# hypothesis into an observation.
#
# It patches a prototype method, so it stays off by default rather than
# perturbing the page in normal use.
_GL_DEBUG_JS = r"""
(function () {
    if (window.__qgisGlDebug) { return; }
    window.__qgisGlDebug = true;
    var live = 0, made = 0;
    var orig = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (type) {
        var ctx = orig.apply(this, arguments);
        if (ctx && /webgl/i.test(String(type))) {
            made++; live++;
            console.log('[gl] context created (' + type + ') made=' + made +
                        ' live=' + live + ' canvas=' +
                        this.width + 'x' + this.height);
            this.addEventListener('webglcontextlost', function () {
                live--;
                console.error('[gl] CONTEXT LOST  live=' + live +
                              ' (Chromium dropped a WebGL context)');
            }, false);
            this.addEventListener('webglcontextrestored', function () {
                live++;
                console.log('[gl] context restored  live=' + live);
            }, false);
        }
        return ctx;
    };
    window.addEventListener('error', function (e) {
        console.error('[gl] window error: ' + (e && e.message));
    });
})();
"""


def _read_qwebchannel_js():
    """Reads qwebchannel.js from Qt's resources (no network access)."""
    handle = QFile(":/qtwebchannel/qwebchannel.js")
    if not handle.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError(
            "qwebchannel.js resource not found - is PyQt6-WebChannel installed?")
    try:
        return bytes(handle.readAll()).decode("utf-8")
    finally:
        handle.close()


# --------------------------------------------------------------------------
# Browser page
# --------------------------------------------------------------------------
class _StreetSmartPage(QWebEnginePage):
    """Page that logs console output and lets OAuth popups through."""

    def __init__(self, profile, parent=None):
        super().__init__(profile, parent)
        # Popups must be kept referenced or they are garbage collected
        # mid-flow and the OAuth window vanishes.
        self._popups = []

    def javaScriptConsoleMessage(self, level, message, line, source):
        """Console output is the primary diagnostic for the viewer page."""
        logging.info("[JS %s] %s (%s:%s)",
                     getattr(level, "name", level), message, source, line)
        print("[JS] {} ({}:{})".format(message, source, line), flush=True)

    def createWindow(self, _window_type):
        """Opens popups on the same profile so they share the cookie jar.

        Returning None (the default) blocks the popup, and the OAuth login
        window never appears.
        """
        popup_page = _StreetSmartPage(self.profile(), self)
        view = QWebEngineView()
        view.setPage(popup_page)
        view.resize(600, 800)
        view.setWindowTitle("Street Smart login")
        view.show()
        self._popups.append(view)
        return popup_page


class _QtBrowserAdapter:
    """Presents the CEF browser API that command_handler.py expects.

    Keeping these signatures identical is what allows command_handler.py to
    stay untouched.
    """

    def __init__(self, page, view):
        self._page = page
        self._view = view

    def ExecuteFunction(self, name, *args):  # noqa: N802 - CEF API name
        """Calls a global JavaScript function with JSON-encoded arguments."""
        call = "{}({})".format(name, ", ".join(json.dumps(a) for a in args))
        self._page.runJavaScript(call)

    def ExecuteJavascript(self, code):  # noqa: N802 - CEF API name (lowercase s)
        """Runs arbitrary JavaScript in the page."""
        self._page.runJavaScript(code)

    def GetMainFrame(self):  # noqa: N802 - CEF API name
        """CEF calls looked like browser.GetMainFrame().ExecuteJavascript()."""
        return self

    def CloseBrowser(self, _force=False):  # noqa: N802 - CEF API name
        """Closes the viewer window."""
        self._view.close()


# --------------------------------------------------------------------------
# Local HTTP server helpers (migrated from the CEF viewer)
# --------------------------------------------------------------------------
def _determine_http_server_exe_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "httpserver.py")


def _create_temp_filename():
    handle, filename = tempfile.mkstemp()
    os.close(handle)
    return filename


def _start_http_server(port):
    """Starts httpserver.py in another process and returns its info file."""
    temp_filename = _create_temp_filename()
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(  # nosec B603 - plugin-internal script path
        [sys.executable, _determine_http_server_exe_path(),
         str(port), temp_filename, str(log_port)], **kwargs)
    return temp_filename


def _fetch_http_port_number(filename, timeout_s=20.0):
    """Waits for httpserver.py to publish its port.

    Polls every 50 ms and gives up after ``timeout_s``: this used to spin
    without sleeping (100% CPU) and hang forever if the server never came up.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with open(filename, "r") as process_file:
                lines = process_file.readlines()
            if len(lines) >= 2:
                return int(lines[1].strip())
        except (OSError, ValueError):
            pass  # not written (completely) yet
        time.sleep(0.05)
    raise RuntimeError("The local HTTP server did not report its port "
                       "within {:.0f} s".format(timeout_s))


def _get_httpserver_pid(filename):
    with open(filename, "r") as handle:
        content = handle.readline()
    try:
        return int(content)
    except ValueError:
        return 0


# --------------------------------------------------------------------------
# Viewer
# --------------------------------------------------------------------------
class PanoramaViewerQt:
    """Owns the browser window, the command queue and the QGIS channel."""

    def __init__(self, command_sender, args):
        self.command_sender = command_sender
        self.args = args
        self.command_queue = queue.Queue()
        self.panorama_viewer_loaded = False
        self.panorama_viewer_initialized = False
        self.use_direct_page_loading = bool(
            getattr(args, "use_direct_loading", False))

        self.pid_filename = None
        self.tcp_server = None
        self.init_settings = None
        self.initialization_started = False
        self.windowloaded_sent = False

        self._app = None
        self._view = None
        self._page = None
        self._profile = None
        self._channel = None
        self._bridge = None
        self._timer = None
        self._command_handler = None
        self.browser = None

    # -- setup ------------------------------------------------------------
    def _build_profile(self):
        """Creates a named, on-disk profile.

        A profile constructed without a name is off-the-record and silently
        discards cookies on exit, which would force re-authentication every
        session.
        """
        # Per-user location, shared with the login window (profile_paths).
        cache_path = browser_profile_dir(QT_PROFILE)
        logging.info("Browser profile: %s", cache_path)
        profile = QWebEngineProfile("streetsmart", self._app)
        profile.setPersistentStoragePath(cache_path)
        profile.setCachePath(cache_path)
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)

        script = QWebEngineScript()
        script.setName("qgis_bridge_bootstrap")
        source = _read_qwebchannel_js() + "\n" + _BRIDGE_SHIM_JS
        if _gl_debug_enabled():
            logging.info("WebGL debug instrumentation enabled")
            source += "\n" + _GL_DEBUG_JS
        else:
            logging.info("WebGL debug instrumentation off (set "
                         "STREETSMART_GL_DEBUG=1 or create the marker file "
                         "gl_debug next to the plugin)")
        script.setSourceCode(source)
        script.setInjectionPoint(
            QWebEngineScript.InjectionPoint.DocumentCreation)
        # MainWorld is required: the page's own JavaScript must see the globals.
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        # Main frame only. Every caller of the js_* bridge functions (the init
        # script, the panorama event handlers, the local page) runs in the
        # top-level page; injecting into sub-frames also handed the QGIS
        # bridge to any third-party iframe the page embeds.
        script.setRunsOnSubFrames(False)
        profile.scripts().insert(script)
        return profile

    def _apply_proxy(self):
        """Maps the CEF proxy switches onto Qt's application proxy."""
        apply_qt_proxy(self.args)

    def show(self, url):
        """Builds the window and starts loading."""
        self._profile = self._build_profile()
        self._view = QWebEngineView()
        self._page = _StreetSmartPage(self._profile, self._view)
        self._view.setPage(self._page)

        self._bridge = _JsBridge(self)
        self._channel = QWebChannel(self._page)
        self._channel.registerObject("qgisBridge", self._bridge)
        self._page.setWebChannel(self._channel)

        self.browser = _QtBrowserAdapter(self._page, self._view)

        self._page.loadFinished.connect(self._on_load_finished)
        self._view.setWindowTitle("Street Smart Panorama Viewer")
        self._view.resize(1200, 900)
        self._view.show()
        self._view.raise_()
        self._view.activateWindow()
        self._view.load(QUrl(url))

    def _on_load_finished(self, ok):
        """Mirrors the CEF OnLoadEnd handler, including its one-shot guards."""
        logging.info("loadFinished ok=%s", ok)
        if not ok:
            return
        self.notify_window_loaded()

        # The page reloads after OAuth completes; without these guards the API
        # would be initialised a second time.
        if self.panorama_viewer_initialized or self.initialization_started:
            return
        if self.init_settings:
            self.initialization_started = True
            self._page.runJavaScript(
                generate_init_javascript(self.init_settings))

    def notify_window_loaded(self):
        """Tells QGIS the page is up, exactly once.

        Two sources report this: the loadFinished signal (the only source for
        the remote Cyclomedia page in direct-loading mode) and the local page's
        own js_window_loaded() call. Both are needed; only the first should
        reach QGIS, because QGIS replies to it with initapi.
        """
        self.panorama_viewer_loaded = True
        if self.windowloaded_sent:
            return
        self.windowloaded_sent = True
        self.command_sender.send_message("windowloaded")

    def set_init_settings(self, settings_json):
        """Stores settings for the direct-loading path, injecting if ready."""
        if self.panorama_viewer_initialized:
            return
        self.init_settings = json.loads(settings_json)
        if self.panorama_viewer_loaded and not self.initialization_started:
            self.initialization_started = True
            self._page.runJavaScript(
                generate_init_javascript(self.init_settings))

    # -- command loop -----------------------------------------------------
    def _drain_commands(self):
        """Runs commands on the GUI thread.

        CommandGetter receives on a background thread, but every
        runJavaScript call must happen here.
        """
        while self.panorama_viewer_loaded and not self.command_queue.empty():
            try:
                comm = self.command_queue.get_nowait()
            except queue.Empty:
                break
            if not self.panorama_viewer_initialized and not comm[0].startswith("init"):
                temp_list.append(comm)
            else:
                self._execute(comm)

        # Oldest first: pop() replayed the queue newest-first, so e.g. a
        # "removeoverlay" could run after the "overlay" that followed it.
        while self.panorama_viewer_initialized and temp_list:
            self._execute(temp_list.pop(0))

    def _execute(self, command):
        try:
            self._command_handler.execute(command)
        except Exception:  # pylint: disable=broad-except
            # Only the command name, never the full command: its payload can
            # carry the user's password/API key (init) or live OAuth tokens.
            logging.exception("Unhandled exception in command %s", command[0])

    def exec_viewer(self):
        """Starts the TCP server, the drain timer and the Qt event loop."""
        self.tcp_server = CommandGetter(self.command_queue,
                                        token=channel_token())
        # Non-daemon by default; daemonise so the process can exit as soon
        # as the window closes instead of lingering on the halt-check sleep.
        self.tcp_server.daemon = True
        self.tcp_server.start()
        self.command_sender.send_message(
            "serveron|{}".format(self.tcp_server.server_address[1]))

        self._command_handler = CommandHandler(self.browser, log_port, self)

        self._timer = QTimer()
        self._timer.timeout.connect(self._drain_commands)
        self._timer.start(_QUEUE_INTERVAL_MS)

        self._view.destroyed.connect(self._app.quit)
        result = self._app.exec()
        self.shutdown()
        return result

    def shutdown(self):
        """Tears down servers and tells QGIS the viewer is gone."""
        self.command_sender.send_message("stop")
        if self.pid_filename:
            pid = _get_httpserver_pid(self.pid_filename)
            if pid:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    logging.debug("Could not stop http server %s", pid)
            try:
                os.remove(self.pid_filename)
            except OSError:
                pass
        if self.tcp_server:
            self.tcp_server.shutdown()


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def parse_arguments():
    """Parses the command line. Identical to the CEF viewer's interface."""
    parser = argparse.ArgumentParser()
    parser.add_argument("command_port",
                        help="port to which commands will be send", type=int)
    parser.add_argument("log_port", help="port to which logging will be send",
                        type=int)
    add_proxy_arguments(parser)
    parser.add_argument("--use-direct-loading",
                        help="use direct Cyclomedia page loading (for OAuth)",
                        action="store_true")
    parser.add_argument("--start-url",
                        help="override the page to load (testing only)")
    return parser.parse_args()


class GracefullKiller:  # pylint: disable=too-few-public-methods
    """Sets a flag when the process is asked to stop."""

    kill_now = False

    def __init__(self, on_kill=None):
        self._on_kill = on_kill
        # SIGBREAK is Windows-only; getattr keeps this importable on POSIX.
        for signame in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, signame, None)
            if sig is not None:
                try:
                    signal.signal(sig, self.exit_gracefully)
                except (ValueError, OSError):
                    pass

    def exit_gracefully(self, _signum, _frame):
        """Sets the stop flag."""
        GracefullKiller.kill_now = True
        if self._on_kill:
            self._on_kill()


def main(args):
    """Starts the viewer."""
    global log_port  # pylint: disable=global-statement
    log_port = args.log_port
    Logger(__name__, args.log_port).get()

    _install_qt_message_handler()

    # Startup banner, so the captured output log always says which mode this
    # run was in. Diagnosing "the log has no diagnostics in it" twice was
    # enough.
    print("=== panorama_viewer_qt startup ===", file=sys.stderr)
    print("  gl_debug            : {}".format(_gl_debug_enabled()),
          file=sys.stderr)
    print("  chromium flags      : {!r}".format(
        os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS")), file=sys.stderr)
    print("  QT_LOGGING_RULES    : {!r}".format(
        os.environ.get("QT_LOGGING_RULES")), file=sys.stderr)
    print("  viewer_env applied  : {}".format(_ENV_FILE_KEYS or "(none)"),
          file=sys.stderr)
    for _key in ("QSG_RHI_BACKEND", "QT_OPENGL"):
        if os.environ.get(_key):
            print("  {:<20}: {!r}".format(_key, os.environ[_key]),
                  file=sys.stderr)
    sys.stderr.flush()

    # MUST be set before QApplication is constructed; it is ignored afterwards.
    #
    # Without it QtWebEngine reports "Using Shared GL: no", meaning Chromium's
    # GL context and Qt's scene graph are separate. Every rendered frame is
    # then copied between contexts instead of being handed over as a shared
    # texture. That copy is the extra step CEF does not have -- CEF composites
    # into its own native child window -- and it is the most likely cause of
    # the flicker seen when toggling the Street Smart depth map, which swaps
    # render targets rapidly.
    #
    # Verify with the gl_debug marker: the startup banner should read
    # "Using Shared GL: yes".
    QCoreApplication.setAttribute(
        Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

    app = QApplication(sys.argv)

    # Needs a QApplication (for the GL probe) but must run before the first
    # QtWebEngine object exists: QTWEBENGINE_CHROMIUM_FLAGS is read when the
    # engine initialises, which happens lazily with the first profile/page.
    print("  software GL check   : {}".format(_apply_software_gl_fallback()),
          file=sys.stderr)
    print("  final chromium flags: {!r}".format(
        os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS")), file=sys.stderr)
    sys.stderr.flush()

    configure_qt_application(app)
    viewer = PanoramaViewerQt(_SendToQGIS(args.command_port), args)
    viewer._app = app  # pylint: disable=protected-access
    viewer._apply_proxy()  # pylint: disable=protected-access

    GracefullKiller(on_kill=app.quit)

    if args.start_url:
        url = args.start_url
    elif viewer.use_direct_page_loading:
        url = _STREETSMART_DIRECT_URL
    else:
        viewer.pid_filename = _start_http_server(0)
        url = "http://{}:{}/{}".format(
            _HOST, _fetch_http_port_number(viewer.pid_filename), _INDEX_URI)

    logging.info("Loading %s", url)
    viewer.show(url)
    return viewer.exec_viewer()


if __name__ == "__main__" or standalone:
    sys.exit(main(parse_arguments()))
