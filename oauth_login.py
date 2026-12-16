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

"""Browser window that runs one interactive OAuth login and reports the code.

Started as a subprocess by ``oauth.LoginRunner`` (see that module for why the
login cannot use the system browser: the redirect URI is a Cyclomedia-hosted
page, so the authorization code has to be read off the URL of a window this
plugin controls).

    oauth_login.py <qt|webview> <authorize_url> <redirect_uri> <result_file>

It opens the authorization URL, waits for a navigation to the redirect URI,
writes ``{"status": ..., "code": ..., "state": ...}`` to the result file and
exits. It never sees the PKCE verifier, so the code it reports cannot be
exchanged by anything but the QGIS process that started it.

Like the panorama viewer this runs standalone -- it never imports ``qgis`` --
and it uses the same browser engine as the viewer on the same platform, and
the same browser profile, so the identity provider's session cookie ends up
where the viewer can benefit from it too.
"""
import argparse
import json
import os
import sys
import threading
import time
import urllib.parse

from viewer_branding import (configure_native_identity,
                             configure_qt_application,
                             webview_start_options)
from profile_paths import (QT_PROFILE, WEBVIEW_PROFILE,
                           browser_profile_dir)
from viewer_proxy import (add_proxy_arguments, apply_qt_proxy,
                          apply_webview_proxy)

_WINDOW_TITLE = "Street Smart login"
_WINDOW_SIZE = (620, 820)
_POLL_INTERVAL_S = 0.25
_TIMEOUT_S = 15 * 60

# The viewer's browser profile, deliberately: the identity provider's session
# cookie has to land where the viewer will look for it. The Street Smart API
# signs in silently against that cookie, which is its designed path and the
# fallback when the plugin has no token pair to hand over.
#
# Both engines lock their profile directory, so this window and the viewer
# must never run at the same time -- the plugin closes the viewer before
# starting a login (StreetSmart.start_oauth_login), which is also what the
# user wants: you cannot use the viewer while you are logging in anyway.
#
# The directories themselves come from profile_paths (per-user, outside the
# plugin directory), the same function the viewer uses.


class _Result:
    """The single result this process produces, written exactly once."""

    def __init__(self, path):
        self._path = path
        self._written = False
        self._lock = threading.Lock()

    @property
    def written(self):
        """True once a result has been written."""
        return self._written

    def write(self, **payload):
        """Writes the result file atomically; the first write wins."""
        with self._lock:
            if self._written:
                return
            self._written = True
        temporary = self._path + ".part"
        try:
            with open(temporary, "w") as handle:
                json.dump(payload, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._path)
        except OSError:
            print("could not write the login result", file=sys.stderr)


def _is_redirect(url, redirect_uri):
    """True if ``url`` is the OAuth redirect target (ignoring the query)."""
    if not url:
        return False
    return url.split("#")[0].split("?")[0].rstrip("/") == redirect_uri.rstrip("/")


def _parse_redirect(url):
    """Turns the redirect URL into the payload for the result file."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    error = query.get("error", [None])[0]
    if error:
        description = query.get("error_description", [""])[0]
        return {"status": "error",
                "error": "{}: {}".format(error, description).strip(": ")}
    code = query.get("code", [None])[0]
    if not code:
        return {"status": "error",
                "error": "The identity server returned no authorization code."}
    return {"status": "ok", "code": code,
            "state": query.get("state", [None])[0]}


# --------------------------------------------------------------------------
# QtWebEngine host
# --------------------------------------------------------------------------
def _run_qt(authorize_url, redirect_uri, result, proxy_args):
    """Shows the login window in QtWebEngine (the viewer host on Linux)."""
    # Imported for its module-level side effects: the viewer_env file, the
    # Chromium flag defaults and the Linux QtWebEngineProcess/resources
    # discovery all have to be in place before QtWebEngine is imported, and
    # they are identical for this window. Nothing of it runs on import.
    import panorama_viewer_qt  # noqa: F401  pylint: disable=unused-import,import-outside-toplevel

    from PyQt6.QtCore import QTimer, QUrl  # pylint: disable=import-outside-toplevel
    from PyQt6.QtWebEngineCore import (QWebEnginePage,  # pylint: disable=import-outside-toplevel
                                       QWebEngineProfile)
    from PyQt6.QtWebEngineWidgets import QWebEngineView  # pylint: disable=import-outside-toplevel
    from PyQt6.QtWidgets import QApplication  # pylint: disable=import-outside-toplevel

    app = QApplication(sys.argv)
    configure_qt_application(app)
    apply_qt_proxy(proxy_args)

    # The viewer's named, on-disk profile (see profile_paths). The name
    # matters twice: an unnamed profile is off-the-record and would forget the
    # identity provider's cookie the moment the window closes, and it has to
    # be the same name the viewer uses or they would not share a cookie jar.
    profile = QWebEngineProfile("streetsmart", app)
    cache_path = browser_profile_dir(QT_PROFILE)
    profile.setPersistentStoragePath(cache_path)
    profile.setCachePath(cache_path)
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)

    view = QWebEngineView()
    view.setPage(QWebEnginePage(profile, view))

    def on_url_changed(url):
        text = url.toString()
        if not _is_redirect(text, redirect_uri):
            return
        result.write(**_parse_redirect(text))
        app.quit()

    view.urlChanged.connect(on_url_changed)
    view.setWindowTitle(_WINDOW_TITLE)
    view.resize(*_WINDOW_SIZE)
    view.show()
    view.raise_()
    view.activateWindow()
    view.load(QUrl(authorize_url))

    # A login left open forever would leave a stray window and a QGIS timer
    # waiting on it; close it on the same deadline the plugin uses.
    QTimer.singleShot(int(_TIMEOUT_S * 1000), app.quit)

    app.exec()
    return 0


# --------------------------------------------------------------------------
# OS-native webview host (pywebview)
# --------------------------------------------------------------------------
def _run_webview(authorize_url, redirect_uri, result, proxy_args):
    """Shows the login window in the OS-native webview (Windows/macOS)."""
    # Establish the macOS bundle before pywebview imports its Cocoa backend;
    # otherwise Python.app becomes the registered Dock application.
    configure_native_identity()
    apply_webview_proxy(proxy_args)

    import webview  # pylint: disable=import-outside-toplevel

    stop = threading.Event()

    def watch(window):
        """Polls the window's URL until it reaches the redirect target.

        Polling rather than a navigation callback: pywebview exposes no
        cross-backend "navigation started" event, and get_current_url() is
        supported by every backend.
        """
        deadline = time.time() + _TIMEOUT_S
        while not stop.is_set() and time.time() < deadline:
            try:
                url = window.get_current_url()
            except Exception:  # pylint: disable=broad-except
                url = None
            if _is_redirect(url, redirect_uri):
                result.write(**_parse_redirect(url))
                try:
                    window.destroy()
                except Exception:  # pylint: disable=broad-except
                    pass
                return
            stop.wait(_POLL_INTERVAL_S)

    window = webview.create_window(_WINDOW_TITLE, url=authorize_url,
                                   width=_WINDOW_SIZE[0],
                                   height=_WINDOW_SIZE[1])
    window.events.closed += stop.set

    # Not private mode, so the identity provider's session cookie survives
    # (shared with the viewer, see profile_paths).
    storage = browser_profile_dir(WEBVIEW_PROFILE)
    gui = "edgechromium" if sys.platform == "win32" else None
    webview.start(watch, window, gui=gui, private_mode=False,
                  storage_path=storage, **webview_start_options(webview))
    stop.set()
    return 0


def parse_arguments(argv):
    """Parses the login-window arguments and shared viewer proxy switches."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=("qt", "webview"))
    parser.add_argument("authorize_url")
    parser.add_argument("redirect_uri")
    parser.add_argument("result_path")
    add_proxy_arguments(parser)
    return parser.parse_args(argv[1:])


def main(argv):
    """Runs the login window; returns a process exit code."""
    args = parse_arguments(argv)
    host = args.host
    authorize_url = args.authorize_url
    redirect_uri = args.redirect_uri
    result_path = args.result_path

    result = _Result(result_path)
    print("=== oauth_login startup ===", file=sys.stderr)
    print("  host        : {}".format(host), file=sys.stderr)
    print("  redirect uri: {}".format(redirect_uri), file=sys.stderr)
    sys.stderr.flush()

    try:
        if host == "qt":
            code = _run_qt(authorize_url, redirect_uri, result, args)
        else:
            code = _run_webview(authorize_url, redirect_uri, result, args)
    except ImportError as exc:
        result.write(status="error",
                     error="No browser engine for the login window: "
                           "{}".format(exc))
        return 3
    except Exception as exc:  # pylint: disable=broad-except
        result.write(status="error", error=str(exc))
        raise

    # The window closed without reaching the redirect: the user gave up.
    result.write(status="cancelled")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
