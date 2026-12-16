# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2026 Cyclomedia Technology B.V.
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

"""Where the viewer and login windows keep their browser profile.

Imported by the viewer and login subprocesses, so it must not import qgis
(the macOS viewer runs on a Python without it).

The profile (cookies, cache, local storage) used to live inside the plugin
directory. QGIS replaces that directory on every plugin upgrade, and a
system-wide install makes it read-only, in which case the browser had nowhere
to write at all. It now lives in the per-user data location of each OS:

- Windows: %LOCALAPPDATA%\\streetsmart-qgis
- macOS:   ~/Library/Application Support/streetsmart-qgis (next to the
           viewer venv, see utils.viewer_venv_python_path)
- Linux:   $XDG_DATA_HOME/streetsmart-qgis, default ~/.local/share/...

The viewer and the login window must use the same directory per engine: the
identity provider's session cookie has to be where the viewer looks for it.
"""
import os
import sys

APP_DIR_NAME = "streetsmart-qgis"

# One profile per browser engine; the two cannot share a directory format.
QT_PROFILE = "qt_profile"
WEBVIEW_PROFILE = "webview_profile"


def user_data_dir():
    """Returns the plugin's per-user data directory (not created here)."""
    if sys.platform == "win32":
        base = (os.environ.get("LOCALAPPDATA")
                or os.path.join(os.path.expanduser("~"), "AppData", "Local"))
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = (os.environ.get("XDG_DATA_HOME")
                or os.path.expanduser("~/.local/share"))
    return os.path.join(base, APP_DIR_NAME)


def log_dir():
    """Returns (and creates) the directory for the plugin's log files.

    Per user, next to the browser profile. The logs used to go to fixed file
    names in the shared temp directory (/tmp on Linux and macOS), where other
    users of the machine could read them or plant a file under that name.
    Falls back to the temp directory if the per-user one cannot be created.
    """
    path = os.path.join(user_data_dir(), "logs")
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except OSError:
        import tempfile  # pylint: disable=import-outside-toplevel
        return tempfile.gettempdir()


def browser_profile_dir(engine):
    """Returns (and creates) the profile directory for ``engine``.

    ``engine`` is QT_PROFILE or WEBVIEW_PROFILE. Falls back to the old
    location inside the plugin directory if the per-user one cannot be
    created, so the viewer still starts on an unusual setup.
    """
    path = os.path.join(user_data_dir(), engine)
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except OSError:
        legacy = {QT_PROFILE: "qt_cache", WEBVIEW_PROFILE: "webview_profile"}
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            legacy.get(engine, engine))
