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

"""Which browser engine hosts the viewer, whether it works, and installing it.

Split out of street_smart.py in 4.2; street_smart re-exports the names.
"""
import logging
import os
import shutil
import subprocess
import sys
from threading import Thread

try:
    from .utils import (resolve_python_interpreter, resolve_viewer_python,
                        viewer_venv_python_path, find_macos_base_python,
                        merge_env, python_version, MINIMUM_VIEWER_PYTHON,
                        FOREIGN_PYTHON_ENV)
except ImportError:
    # Absolute-import fallback is for standalone use only (sphinx).
    # Inside the QGIS package it would mask the real error.
    if __package__:
        raise
    from utils import (resolve_python_interpreter, resolve_viewer_python,
                       viewer_venv_python_path, find_macos_base_python,
                       merge_env, python_version, MINIMUM_VIEWER_PYTHON,
                       FOREIGN_PYTHON_ENV)

logger = logging.getLogger(__name__)


# Two viewer hosts exist while the engine switch settles (see
# ARCHITECTURE.md): the OS-native webview (default -- QtWebEngine's GPU
# compositing flickers on real Windows hardware) and the QtWebEngine host.
# A `viewer_host` file next to the plugin containing `qt` or `webview`
# overrides the default, same pattern as the gl_debug marker.
VIEWER_HOSTS = {
    "webview": "panorama_viewer_webview.py",
    "qt": "panorama_viewer_qt.py",
}
# Per platform: Windows uses the OS webview (QtWebEngine's GPU compositing
# flickers there, sessions 14-21); macOS uses the OS webview via the sidecar
# venv (QGIS ships no QtWebEngine at all). Linux defaults to QtWebEngine:
# pywebview's GTK backend needs WebKitGTK/PyGObject, which QGIS Python
# environments there typically lack (the Flathub flatpak runs on the KDE
# runtime -- no WebKitGTK), while Linux QGIS builds commonly ship
# QtWebEngine, and the compositing defect has only been observed on Windows.
DEFAULT_VIEWER_HOST = "qt" if sys.platform.startswith("linux") else "webview"

def resolve_viewer_host():
    """Returns the viewer host name, honouring the `viewer_host` marker."""
    marker = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "viewer_host")
    try:
        with open(marker, "r") as handle:
            choice = handle.read().strip().lower()
        if choice in VIEWER_HOSTS:
            return choice
        logger.warning("viewer_host file names unknown host %r; using %s",
                       choice, DEFAULT_VIEWER_HOST)
    except OSError:
        pass
    return DEFAULT_VIEWER_HOST



class ViewerEngineMixin:
    """Viewer browser-engine check and installer, mixed into StreetSmart.

    The methods are used exactly as before through the plugin object
    (self.viewer_engine_available(host), StreetSmart.forget_viewer_engine(),
    ...). They expect the host class to provide tr() and the
    viewer_dependency_error attribute.
    """

    @staticmethod
    def _viewer_host_probe(host):
        """Import statement proving the host's engine actually works.

        webview on macOS additionally imports objc: `import webview` alone
        succeeds while the Cocoa backend is unloadable (that is exactly how
        the first macOS run slipped past the preflight -- the pyobjc
        native extension is what QGIS's python refuses to load).
        """
        if host == "qt":
            return "import PyQt6.QtWebEngineWidgets, PyQt6.QtWebEngineCore"
        if sys.platform == "darwin":
            return "import webview, objc, Network"
        return "import webview"

    @staticmethod
    def _run_hidden(cmd, timeout, env):
        """subprocess.run without a console window flashing up on Windows."""
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return subprocess.run(  # nosec B603 - fixed args, resolved interpreter
            cmd, capture_output=True, timeout=timeout, env=env, check=False,
            **kwargs)

    # Hosts whose engine probe succeeded this session. The probe starts a
    # Python process and imports a browser engine: 1-3 s (up to 60 s) with
    # QGIS frozen, and it used to run before every viewer open and login.
    # A success is remembered; forget_viewer_engine() drops it again when a
    # viewer dies during start-up, so a broken install is re-diagnosed.
    _engine_ok = set()

    @classmethod
    def forget_viewer_engine(cls, host=None):
        """Makes the next viewer open probe the engine again."""
        if host is None:
            cls._engine_ok.clear()
        else:
            cls._engine_ok.discard(host)

    @classmethod
    def viewer_engine_available(cls, host):
        """True if the selected viewer host's browser engine imports.

        Probed in a subprocess, with the same interpreter the viewer will
        actually run on: importing a browser engine into the QGIS process
        itself has side effects, and the viewer runs out-of-process anyway.
        Only the first success per session costs a probe.
        """
        if host in cls._engine_ok:
            return True
        if cls._probe_viewer_engine(host):
            cls._engine_ok.add(host)
            return True
        return False

    @classmethod
    def _probe_viewer_engine(cls, host):
        """Runs the engine probe subprocess; True if the engine imports."""
        try:
            if host == "webview":
                python_exe, env_overrides = resolve_viewer_python()
            else:
                python_exe, env_overrides = resolve_python_interpreter()
        except RuntimeError:
            return False
        try:
            result = cls._run_hidden(
                [python_exe, "-c", cls._viewer_host_probe(host)], 60,
                merge_env(env_overrides))
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def ensure_viewer_dependency(self):
        """Installs pywebview for QGIS's Python in the background if missing.

        Mirrors what the CEF-era plugin did for cefpython3, minus its two
        mistakes: it ran pip synchronously on the GUI thread (which froze
        QGIS at load, and is why dependency auto-install was removed during
        the port), and it downloaded wheels from a personal GitHub account.
        This probes and installs on a worker thread, from PyPI, into the
        user site -- so installing the plugin is enough and no shell
        commands are needed. If it fails (offline, locked-down pip), the
        show_viewer() preflight message remains the fallback.
        """
        def _log_pip_result(result):
            tail = (result.stderr or b"")[-400:].decode("utf-8", "replace")
            if result.returncode == 0:
                logger.info("pywebview installed")
            else:
                logger.error("pywebview install failed rc=%s: %s",
                             result.returncode, tail)

        def _install_macos():
            """Builds the sidecar venv and installs pywebview into it.

            QGIS's own python cannot host the viewer on macOS (library
            validation rejects pip-installed native extensions such as
            pyobjc -- see resolve_viewer_python), so the viewer gets its
            own venv on a system/Homebrew Python, outside the plugin
            directory so upgrades keep it.

            Self-healing matters as much as building it in the first place: an
            existing venv used to be trusted forever, so one built on a base
            that cannot host the engine (Apple's 3.9, which pyobjc refuses)
            stayed broken through plugin reinstalls, QGIS restarts and even
            installing a newer Python -- there was no way out without deleting
            the directory in a terminal (session 38).
            """
            venv_python = viewer_venv_python_path()
            venv_dir = os.path.dirname(os.path.dirname(venv_python))
            env = merge_env(FOREIGN_PYTHON_ENV)

            def engine_works():
                return self._run_hidden(
                    [venv_python, "-c", self._viewer_host_probe("webview")],
                    120, env).returncode == 0

            def create_venv(discard_existing):
                """(Re)creates the venv on the best base python available."""
                base = find_macos_base_python()
                if base is None:
                    self.viewer_dependency_error = (
                        "No Python {}+ was found to build the viewer "
                        "environment. Install Python from python.org or "
                        "Homebrew, then restart QGIS.".format(
                            ".".join(str(part)
                                     for part in MINIMUM_VIEWER_PYTHON)))
                    logger.error(self.viewer_dependency_error)
                    return False
                if discard_existing and os.path.isdir(venv_dir):
                    logger.info("Discarding the unusable viewer venv at %s",
                                venv_dir)
                    shutil.rmtree(venv_dir, ignore_errors=True)
                logger.info("Creating viewer venv at %s (base: %s)",
                            venv_dir, base)
                created = self._run_hidden(
                    [base, "-m", "venv", venv_dir], 300, env)
                if created.returncode == 0:
                    return True
                self.viewer_dependency_error = (
                    "Could not create the viewer environment at {}: {}".format(
                        venv_dir,
                        (created.stderr or b"")[-200:].decode("utf-8",
                                                              "replace")))
                logger.error(self.viewer_dependency_error)
                return False

            def install_packages():
                logger.info("Installing pywebview and macOS proxy support "
                            "into the viewer venv")
                result = self._run_hidden(
                    [venv_python, "-m", "pip", "install", "pywebview",
                     "pyobjc-framework-Network"], 900, env)
                _log_pip_result(result)
                if result.returncode != 0:
                    self.viewer_dependency_error = (
                        "Installing the viewer's browser support failed: "
                        "{}".format((result.stderr or b"")[-200:].decode(
                            "utf-8", "replace")))
                return result.returncode == 0

            # A venv whose interpreter is too old can never host the engine,
            # so replace it rather than trying to install into it again.
            existing = (python_version(venv_python)
                        if os.path.isfile(venv_python) else None)
            if existing is not None and existing < MINIMUM_VIEWER_PYTHON:
                logger.warning(
                    "The viewer venv runs Python %s, below the %s pyobjc "
                    "needs; rebuilding it",
                    ".".join(str(part) for part in existing),
                    ".".join(str(part) for part in MINIMUM_VIEWER_PYTHON))
                existing = None
                if not create_venv(discard_existing=True):
                    return
            elif existing is None and not create_venv(discard_existing=True):
                return

            if engine_works():
                self.viewer_dependency_error = None
                return
            if install_packages() and engine_works():
                self.viewer_dependency_error = None
                return

            # Installing into the existing venv did not produce a working
            # engine. Before giving up, rebuild it once from scratch: a venv
            # left half-built by an interrupted first run looks complete.
            logger.warning("The viewer venv still has no working browser "
                           "engine; rebuilding it from scratch")
            if not create_venv(discard_existing=True):
                return
            if install_packages() and engine_works():
                self.viewer_dependency_error = None
                return
            if not self.viewer_dependency_error:
                self.viewer_dependency_error = (
                    "The viewer environment was built but its browser engine "
                    "does not load.")
            logger.error("Viewer dependency install failed: %s",
                         self.viewer_dependency_error)

        def _install_default():
            """Windows/Linux: pip --user into QGIS's own Python."""
            try:
                python_exe, env_overrides = resolve_python_interpreter()
            except RuntimeError:
                logger.warning("No Python interpreter found; cannot "
                               "auto-install pywebview")
                return
            env = merge_env(env_overrides)
            probe = self._run_hidden(
                [python_exe, "-c", self._viewer_host_probe("webview")],
                120, env)
            if probe.returncode == 0:
                return
            logger.info("pywebview missing; installing from PyPI into "
                        "the user site")
            _log_pip_result(self._run_hidden(
                [python_exe, "-m", "pip", "install", "--user", "pywebview"],
                900, env))

        def install():
            # Only the webview host has a pip dependency; the qt host
            # (Linux default) uses QtWebEngine from the QGIS install.
            if resolve_viewer_host() != "webview":
                return
            # An explicit STREETSMART_VIEWER_PYTHON is the user's own
            # environment; never install into it behind their back.
            if os.environ.get("STREETSMART_VIEWER_PYTHON"):
                return
            if sys.platform == "darwin":
                _install_macos()
            else:
                _install_default()

        def worker():
            try:
                install()
            except (OSError, subprocess.SubprocessError):
                logger.exception("pywebview auto-install failed")
            # Warm the engine check here, off the GUI thread, so the first
            # viewer open of the session does not freeze QGIS for it.
            try:
                self.viewer_engine_available(resolve_viewer_host())
            except Exception:  # pylint: disable=broad-except
                logger.exception("Background viewer engine check failed")

        Thread(target=worker, daemon=True,
               name="streetsmart-dependency-install").start()

    def _viewer_unavailable_message(self, host):
        """Explains why ``host``'s browser engine is not available yet."""
        if host == "webview":
            message = self.tr(
                "The panorama viewer and OAuth login need the pywebview "
                "package, which is not installed for QGIS's Python yet.\n\n"
                "The plugin installs it automatically in the background "
                "when QGIS starts, which needs an internet connection "
                "and can take a minute -- try again shortly.\n\n"
                "If this message persists:\n"
                "- Windows/Linux: run  python -m pip install --user "
                "pywebview  with QGIS's Python.\n"
                "- macOS: the viewer needs a separate Python "
                "{}+ from python.org or Homebrew; install one, "
                "then restart QGIS.").format(
                    ".".join(str(part) for part in MINIMUM_VIEWER_PYTHON))
            if self.viewer_dependency_error:
                message += self.tr(
                    "\n\nThe last attempt reported:\n") \
                    + self.viewer_dependency_error
            return message
        return self.tr(
            "The panorama viewer and OAuth login need QtWebEngine, which "
            "is not available in this QGIS installation.\n\n"
            "Linux, install it with your package manager, then restart "
            "QGIS:\n"
            "- Ubuntu / Debian:  sudo apt install python3-pyqt6.qtwebengine\n"
            "- Fedora:  sudo dnf install python3-pyqt6-webengine\n"
            "- Arch:  sudo pacman -S python-pyqt6-webengine")
