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

"""Street Smart panorama viewer hosted in the OS-native webview (pywebview).

Replaces the QtWebEngine host, which is disqualified on Windows: its GPU
compositing handoff produces black-tile flicker on real hardware across every
flag and every engine version 6.8-6.11 (ARCHITECTURE.md, Windows). The
OS-native engines composite without a cross-toolkit texture handoff and
render the same workload cleanly:

    Windows : WebView2 (Chromium; ships with Windows 10/11, evergreen)
    macOS   : WKWebView (WebKit; part of the OS)
    Linux   : WebKitGTK (distro package)

Everything around the browser is unchanged from the QtWebEngine viewer:

* Wire protocol: newline-terminated ``command|args`` over localhost TCP,
  both directions (Invariant 1). ``command_getter`` / ``command_handler``
  untouched.
* ``_WebviewBrowserAdapter`` presents the CEF-era ``ExecuteFunction`` /
  ``CloseBrowser`` API that ``command_handler`` dispatches to (Invariant 2).
* The page JavaScript calls bare globals (``js_cone`` and friends); a shim
  installs those as delegates to pywebview's JS bridge, so neither
  ``panorama_viewer_index.js`` nor the injected init JavaScript changes.
* The command-line interface is identical, so ``street_smart.py`` only
  chooses a different script name.

Known limitation, accepted for now (ARCHITECTURE.md, known gaps): OAuth's
login popup does not work here -- ``window.open`` escapes to the system
browser without a usable opener reference. Authentication uses the
username/password settings (the pre-OAuth default). The longer-term plan is
to move OAuth out of the viewer into a settings-dialog login action.

Dependency: ``pywebview`` (pip). The plugin's preflight reports how to
install it if missing.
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

from logger import Logger  # pylint: disable=import-error
from command_getter import CommandGetter, channel_token, sign  # pylint: disable=import-error
from command_handler import CommandHandler  # pylint: disable=import-error
from panorama_init_js import generate_init_javascript  # pylint: disable=import-error
from viewer_branding import (configure_native_identity,
                             webview_start_options)
from viewer_proxy import add_proxy_arguments, apply_webview_proxy
from profile_paths import WEBVIEW_PROFILE, browser_profile_dir

standalone = False
if __name__ == "__main__":
    # Keep __main__ out of the log names, as the previous viewers did.
    __name__ = os.path.splitext(os.path.basename(__file__))[0]
    standalone = True

_HOST = "localhost"
_INDEX_URI = "panorama_viewer_index.html"
_STREETSMART_DIRECT_URL = (
    "https://streetsmart.cyclomedia.com/api/v26.3/api-dotnet.html")
_DRAIN_INTERVAL_S = 0.05

log_port = 0
temp_list = []


# --------------------------------------------------------------------------
# Messaging back to QGIS (unchanged from the previous viewers)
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
# JavaScript bridge
# --------------------------------------------------------------------------
class _JsApi:
    """Exposed to page JavaScript as ``window.pywebview.api``.

    Method names mirror the CEF binding names, so the shim can install them
    as globals under exactly the names the existing page scripts call.
    pywebview exposes every public method of this object; each call arrives
    on a worker thread, so handlers only set flags or enqueue sends.
    """

    def __init__(self, viewer):
        self._viewer = viewer

    def js_cone(self, msg):
        """Viewer position/orientation changed."""
        self._viewer.command_sender.send_message("cone|{}".format(msg))

    def js_measure(self, msg):
        """Active measurement changed."""
        self._viewer.command_sender.send_message("measure|{}".format(msg))

    def js_initialized(self):
        """Street Smart API finished initialising."""
        self._viewer.panorama_viewer_initialized = True
        # Progress for QGIS's loading window; older plugins ignore it.
        self._viewer.command_sender.send_message("initialized")

    def js_oauth_user(self, msg):
        """The page's oidc client rotated the OAuth tokens.

        Forwarded so QGIS can store them: the identity server invalidates a
        refresh token once used, so without this the copy QGIS holds for the
        WFS layer goes stale the first time the viewer renews.
        """
        self._viewer.command_sender.send_message_synchronously(
            "oauthuser|{}".format(msg))

    def js_oauth_diagnostic(self, msg):
        """How signing in went, as seen from the page.

        The Street Smart API swallows sign-in failures into a console line,
        and this host captures no console output at all, so without this the
        reason is simply unobservable.
        """
        logging.warning("OAuth diagnostic: %s", msg)
        print("[JS oauth] {}".format(msg), flush=True)
        self._viewer.command_sender.send_message("oauthdiag|{}".format(msg))

    def js_window_loaded(self):
        """Page reports load; deduplicated with the host's loaded event."""
        self._viewer.notify_window_loaded()


# Installs js_cone / js_measure / js_initialized / js_window_loaded as
# globals delegating to the pywebview bridge.
#
# The pending queue is load-bearing here just as it was under QWebChannel:
# this shim is evaluated after the page's DOM is ready, and pywebview's own
# bridge object appears asynchronously (the 'pywebviewready' event), so any
# early calls are queued and replayed.
_BRIDGE_SHIM_JS = r"""
(function () {
    if (window.__qgisBridgeReady) { return; }
    var pending = [];
    function call(name, args) {
        if (window.pywebview && window.pywebview.api &&
                window.pywebview.api[name]) {
            window.pywebview.api[name].apply(null, args);
        } else {
            pending.push([name, args]);
        }
    }
    ['js_cone', 'js_measure', 'js_initialized', 'js_window_loaded',
     'js_oauth_user', 'js_oauth_diagnostic']
        .forEach(function (name) {
            window[name] = function () {
                call(name, Array.prototype.slice.call(arguments));
            };
        });
    window.__qgisBridgeReady = true;
    window.addEventListener('pywebviewready', function () {
        var queued = pending;
        pending = [];
        queued.forEach(function (item) {
            window.pywebview.api[item[0]].apply(null, item[1]);
        });
    });
})();
"""


class _WebviewBrowserAdapter:
    """Presents the CEF browser API that command_handler.py expects."""

    def __init__(self, viewer):
        self._viewer = viewer

    def ExecuteFunction(self, name, *args):  # noqa: N802 - CEF API name
        """Calls a global JavaScript function with JSON-encoded arguments."""
        call = "{}({})".format(name, ", ".join(json.dumps(a) for a in args))
        self._viewer.run_javascript(call)

    def ExecuteJavascript(self, code):  # noqa: N802 - CEF API name
        """Runs arbitrary JavaScript in the page."""
        self._viewer.run_javascript(code)

    def GetMainFrame(self):  # noqa: N802 - CEF API name
        """CEF calls looked like browser.GetMainFrame().ExecuteJavascript()."""
        return self

    def CloseBrowser(self, _force=False):  # noqa: N802 - CEF API name
        """Closes the viewer window."""
        self._viewer.close_window()


# --------------------------------------------------------------------------
# Local HTTP server helpers (unchanged from the previous viewers)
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
class PanoramaViewerWebview:
    """Owns the webview window, the command queue and the QGIS channel."""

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

        self.browser = _WebviewBrowserAdapter(self)
        self._api = _JsApi(self)
        self._window = None
        self._command_handler = None
        self._stop = threading.Event()

    # -- JS plumbing --------------------------------------------------------
    def run_javascript(self, code):
        """Runs JS in the page. pywebview marshals across threads itself."""
        if self._window is None:
            return
        try:
            self._window.evaluate_js(code)
        except Exception:  # pylint: disable=broad-except
            # Not the script itself: it can contain credentials.
            logging.exception("evaluate_js failed (%d characters of script)",
                              len(code))

    def close_window(self):
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:  # pylint: disable=broad-except
                logging.exception("window.destroy failed")

    def notify_window_loaded(self):
        """Tells QGIS the page is up, exactly once.

        Two sources report this: pywebview's loaded event and the local
        page's own js_window_loaded() call. Only the first may reach QGIS,
        because QGIS answers it with initapi.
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
            self.run_javascript(generate_init_javascript(self.init_settings))

    def _on_loaded(self, *_ignored):
        """Mirrors the loadFinished handler of the QtWebEngine viewer.

        Fires on every navigation. The shim must be (re)installed first so
        the page's bare-global calls resolve; the one-shot guards keep the
        Street Smart API from being initialised twice.
        """
        logging.info("webview loaded event")
        self.run_javascript(_BRIDGE_SHIM_JS)
        self.notify_window_loaded()
        if self.panorama_viewer_initialized or self.initialization_started:
            return
        if self.init_settings:
            self.initialization_started = True
            self.run_javascript(generate_init_javascript(self.init_settings))

    # -- command loop -------------------------------------------------------
    def _drain_commands_forever(self):
        """Background drain of the QGIS command queue.

        The Qt viewer needed a QTimer because runJavaScript is
        main-thread-only; evaluate_js is not, so a plain thread suffices.
        """
        while not self._stop.is_set():
            self._stop.wait(_DRAIN_INTERVAL_S)
            while self.panorama_viewer_loaded and not self.command_queue.empty():
                try:
                    comm = self.command_queue.get_nowait()
                except queue.Empty:
                    break
                if (not self.panorama_viewer_initialized
                        and not comm[0].startswith("init")):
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

    # -- lifecycle ----------------------------------------------------------
    def _target_url(self):
        if self.args.start_url:
            return self.args.start_url
        if self.use_direct_page_loading:
            return _STREETSMART_DIRECT_URL
        self.pid_filename = _start_http_server(0)
        return "http://{}:{}/{}".format(
            _HOST, _fetch_http_port_number(self.pid_filename), _INDEX_URI)

    def run(self):
        """Starts the TCP server, the drain thread and the webview loop."""
        # The process is launched through a Python interpreter. Give the
        # native host its own taskbar/Dock identity before pywebview imports
        # its Cocoa backend; that import otherwise selects Python.app as the
        # main macOS bundle and fixes the Dock label as "Python".
        configure_native_identity()
        apply_webview_proxy(self.args)

        import webview  # noqa: PLC0415  (import fails fast in main())

        self.tcp_server = CommandGetter(self.command_queue,
                                        token=channel_token())
        # CommandGetter's thread is non-daemon and sleeps between halt
        # checks, which keeps this process alive after the window closes.
        # Daemonising it lets the process exit as soon as shutdown() is done.
        self.tcp_server.daemon = True
        self.tcp_server.start()
        self.command_sender.send_message(
            "serveron|{}".format(self.tcp_server.server_address[1]))

        self._command_handler = CommandHandler(self.browser, log_port, self)

        url = self._target_url()
        logging.info("Loading %s", url)

        self._window = webview.create_window(
            "Street Smart Panorama Viewer", url=url,
            width=1200, height=900, js_api=self._api)
        self._window.events.loaded += self._on_loaded

        drain = threading.Thread(target=self._drain_commands_forever,
                                 daemon=True)
        drain.start()

        # Named storage => cookies persist across sessions, matching the
        # QtWebEngine profile behaviour. Per-user location, outside the plugin
        # directory, shared with the login window (profile_paths).
        storage = browser_profile_dir(WEBVIEW_PROFILE)
        logging.info("Browser profile: %s", storage)
        gui = "edgechromium" if sys.platform == "win32" else None
        try:
            webview.start(gui=gui, private_mode=False, storage_path=storage,
                          **webview_start_options(webview))
        finally:
            self._stop.set()
            self.shutdown()
        return 0

    def _send_stop_synchronously(self):
        """Delivers "stop" inline rather than on a daemon thread.

        This message is the only way QGIS learns the viewer is gone; a
        daemon send-thread can be killed by interpreter teardown before the
        connect completes, leaving QGIS believing the viewer is still open.
        """
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(2)
                sock.connect((_HOST, self.command_sender.port))
                sock.sendall(bytes(sign("stop", channel_token()) + "\n",
                                   "utf-8"))
        except OSError:
            logging.debug("Could not deliver stop to QGIS")

    def shutdown(self):
        """Tears down servers and tells QGIS the viewer is gone."""
        self._send_stop_synchronously()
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
    """Parses the command line. Identical to the previous viewers' interface."""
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

    print("=== panorama_viewer_webview startup ===", file=sys.stderr)
    print("  platform            : {}".format(sys.platform), file=sys.stderr)
    print("  direct loading      : {}".format(
        getattr(args, "use_direct_loading", False)), file=sys.stderr)
    sys.stderr.flush()

    # On macOS AppKit must see the Street Smart bundle before pywebview loads
    # its Cocoa backend. This is idempotent with the call in run().
    configure_native_identity()

    try:
        import webview  # noqa: PLC0415,F401
    except ImportError:
        print("FATAL: pywebview is not installed for this interpreter.\n"
              "Install it with:  {} -m pip install --user pywebview".format(
                  sys.executable), file=sys.stderr)
        return 3

    viewer = PanoramaViewerWebview(_SendToQGIS(args.command_port), args)
    GracefullKiller(on_kill=viewer.close_window)
    result = viewer.run()

    # WinForms/WebView2 (and pyobjc on macOS) can leave framework threads
    # alive after the last window closes. Everything this process owns is
    # torn down by now -- "stop" delivered, HTTP server killed, TCP server
    # halted -- so exit unconditionally rather than let a stray non-daemon
    # thread keep a zombie viewer holding the port and the output log.
    logging.shutdown()
    sys.stderr.flush()
    os._exit(result)


if __name__ == "__main__" or standalone:
    sys.exit(main(parse_arguments()))
