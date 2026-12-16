# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2019-2026 Merkator B.V. <info@merkator.com>
# Copyright (C) 2026 Cyclomedia Technology B.V.
#
# Modified in 2026 for the Qt6 / QGIS 4 port; see CHANGES.md.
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

"""Utilities to start a python subprocess"""
import datetime
import glob
import logging
import os
import shutil
import subprocess
import sys
import tempfile

from .logger import (Logger, log)
from .profile_paths import log_dir
from qgis.core import QgsMessageLog
from qgis.PyQt.QtCore import QT_VERSION_STR
logger = Logger(__name__).get()

# Set for every helper process of a Qt5 QGIS (3.44 LTR); settings.py reads it.
# The Linux viewer and login window always run on PyQt6, and importing QGIS's
# Python bindings there would load QGIS's Qt5 into the same process. With the
# variable set, settings.py uses its stand-in classes instead -- what it
# always does in the macOS viewer venv, where QGIS is not importable. Never
# set under QGIS 4 (Qt6), so nothing changes there.
NO_QGIS_ENV = "STREETSMART_NO_QGIS"
QGIS_IS_QT5 = QT_VERSION_STR.startswith("5.")

# Windows-only process creation flags. subprocess raises ValueError if
# creationflags is passed on POSIX, so these are applied conditionally.
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESSGROUP = 0x00000200


def child_output_log_path(name):
    """Where a child process's captured output goes (per-user log dir)."""
    return os.path.join(log_dir(), "streetsmart_{}_output.log".format(name))


def _open_output_log(command):
    """Opens a file to capture a child process's stdout and stderr.

    Chromium writes GPU, compositor and renderer diagnostics to *stderr*, not
    to the JavaScript console, so javaScriptConsoleMessage never sees them.
    The viewer is spawned detached, so without this its stderr goes nowhere and
    messages like

        SharedImageStub: context already lost
        RasterDecoderImpl: Context lost during MakeCurrent
        SharedImageManager::ProduceSkia: non-existent mailbox

    are lost -- exactly the class of message needed to diagnose rendering
    problems in the embedded browser.

    Returns an open file object, or None if it could not be created; failing to
    open a log must never stop the process from starting.
    """
    try:
        name = os.path.splitext(os.path.basename(command[1]))[0] \
            if len(command) > 1 else "child"
    except (IndexError, TypeError):
        name = "child"
    path = child_output_log_path(name)
    try:
        handle = open(path, "w", buffering=1, errors="replace")
        handle.write("=== {} started {} ===\n".format(
            name, datetime.datetime.now().isoformat(timespec="seconds")))
        logger.info("Child process output -> %s", path)
        return handle
    except OSError:
        logger.exception("Could not open child output log at %s", path)
        return None


def merge_env(env_overrides):
    """Returns a copy of the environment with overrides applied.

    A None value REMOVES the variable. That matters when spawning a
    non-QGIS interpreter: QGIS exports PYTHONHOME/PYTHONPATH for its own
    bundled Python, and any foreign interpreter inheriting those dies at
    startup ("Could not find platform independent libraries").
    """
    env = os.environ.copy()
    for key, value in (env_overrides or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


@log(logging.DEBUG, print_args=True)
def start_command(command, detached_process, new_processgroup=True,
                  env_overrides=None):
    """Starts a shell command"""
    env = None
    if env_overrides:
        env = merge_env(env_overrides)

    out = _open_output_log(command)
    streams = {}
    if out is not None:
        streams = {"stdout": out, "stderr": subprocess.STDOUT}

    if sys.platform == "win32":
        flags = 0x0
        if new_processgroup:
            flags = CREATE_NEW_PROCESSGROUP
        if detached_process:
            flags = flags | DETACHED_PROCESS
        return subprocess.Popen(command, close_fds=True, env=env,  # nosec B603 - plugin-internal script path
                                creationflags=flags, **streams)

    # POSIX: start_new_session is the portable equivalent of
    # DETACHED_PROCESS | CREATE_NEW_PROCESSGROUP.
    return subprocess.Popen(command, close_fds=True, env=env,  # nosec B603 - plugin-internal script path
                            start_new_session=bool(detached_process or new_processgroup),
                            **streams)


def _looks_like_python(path):
    """True if `path` names a Python interpreter rather than a host app.

    Separators are normalised so the check behaves identically regardless of
    which platform the path was produced on, which keeps it unit-testable.
    """
    return os.path.basename(path.replace("\\", "/")).lower().startswith("python")


def resolve_python_interpreter():
    """Returns (interpreter_path, env_overrides) for spawning helper scripts.

    ``sys.executable`` MUST NOT be used directly here. Inside QGIS it is the
    QGIS application binary, not a Python interpreter -- on macOS
    ``/Applications/QGIS.app/Contents/MacOS/QGIS-...``. Spawning it relaunches
    QGIS, which reloads this plugin, which spawns again: a fork bomb.

    Every candidate is therefore checked with _looks_like_python() before it is
    returned, so a non-interpreter can never be spawned.

    :raises RuntimeError: if no interpreter can be located.
    """
    ver = "{}.{}".format(sys.version_info.major, sys.version_info.minor)
    base = sys.base_exec_prefix
    exe = sys.executable or ""
    exe_dir = os.path.dirname(exe)

    candidates = []
    # Running standalone (outside QGIS): sys.executable is already correct.
    if exe and _looks_like_python(exe):
        candidates.append(exe)

    if sys.platform == "win32":
        # OSGeo4W: sys.base_exec_prefix is .../apps/Python312, python.exe sits there.
        for directory in (base, exe_dir):
            candidates.append(os.path.join(directory, "python.exe"))
    else:
        # macOS app bundle keeps python3.12 next to the QGIS binary; Linux uses bin/.
        for directory in (base, exe_dir):
            candidates.append(os.path.join(directory, "bin", "python" + ver))
            candidates.append(os.path.join(directory, "bin", "python3"))
            candidates.append(os.path.join(directory, "python" + ver))
            candidates.append(os.path.join(directory, "python3"))

    for candidate in candidates:
        if candidate and _looks_like_python(candidate) and os.path.isfile(candidate):
            env = {}
            if candidate != exe:
                # The bundled interpreter is built for the app and does not find
                # its own stdlib when launched directly; base_exec_prefix (correct
                # while running inside QGIS) supplies it.
                env["PYTHONHOME"] = base
            return candidate, env

    raise RuntimeError(
        "Could not locate a Python interpreter to run helper scripts. "
        "sys.executable={!r} is not one, and no candidate was found under {!r}."
        .format(exe, base))


# Environment for a NON-QGIS interpreter: QGIS's PYTHONHOME/PYTHONPATH
# point at its bundled Python and must not leak into a foreign one.
FOREIGN_PYTHON_ENV = {"PYTHONHOME": None, "PYTHONPATH": None}


def viewer_venv_python_path():
    """Where the plugin-managed viewer venv's interpreter lives (macOS).

    Outside the plugin directory on purpose: QGIS replaces the plugin
    directory on every upgrade (see ARCHITECTURE.md).
    """
    return os.path.expanduser(
        "~/Library/Application Support/streetsmart-qgis/viewer-venv/"
        "bin/python3")


# The viewer venv's floor is set by pyobjc, not by our own code: pywebview
# itself still declares >=3.8, but its macOS Cocoa backend needs pyobjc, and
# every pyobjc distribution requires >=3.10. A 3.9 base therefore builds a venv
# that can never get a working engine -- and Apple's /usr/bin/python3 is 3.9.6,
# the only candidate present on a Mac with neither Homebrew nor python.org
# installed. Gating on 3.9 there produced a permanently broken venv (session
# 38).
MINIMUM_VIEWER_PYTHON = (3, 10)


def python_version(candidate):
    """Returns (major, minor) for an interpreter, or None if it will not run."""
    try:
        result = subprocess.run(  # nosec B603 - discovered interpreter, no shell
            [candidate, "-c",
             "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, timeout=30, text=True,
            env=merge_env(FOREIGN_PYTHON_ENV), check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        major, minor = result.stdout.strip().split(".")[:2]
        return (int(major), int(minor))
    except ValueError:
        return None


def _base_python_candidates():
    """Every plausible non-QGIS interpreter on this Mac, de-duplicated.

    Three fixed paths used to be the whole list, which misses a python.org
    install that did not create the /usr/local/bin symlink, Homebrew's
    versioned kegs, and anything else on PATH.
    """
    candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                  "/usr/bin/python3"]
    candidates += sorted(glob.glob(
        "/Library/Frameworks/Python.framework/Versions/*/bin/python3"))
    candidates += sorted(glob.glob("/opt/homebrew/opt/python@3.*/bin/python3"))
    on_path = shutil.which("python3")
    if on_path:
        candidates.append(on_path)

    unique = []
    seen = set()
    for candidate in candidates:
        if not os.path.isfile(candidate):
            continue
        # Same interpreter reached by several symlinks: probe it once.
        resolved = os.path.realpath(candidate)
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(candidate)
    return unique


def find_macos_base_python():
    """Returns the best non-QGIS Python to seed the viewer venv, or None.

    The *newest* usable interpreter wins rather than the first one found: a
    machine can have both Apple's 3.9 and a user-installed 3.13, and picking by
    discovery order is what pinned a fresh Mac to an unusable base.
    """
    best = None
    best_version = None
    for candidate in _base_python_candidates():
        version = python_version(candidate)
        if version is None or version < MINIMUM_VIEWER_PYTHON:
            logger.debug("Base python candidate %s rejected (version %s)",
                         candidate, version)
            continue
        if best_version is None or version > best_version:
            best, best_version = candidate, version
    if best is not None:
        logger.info("Viewer venv base python: %s (%s)", best,
                    ".".join(str(part) for part in best_version))
    return best


def resolve_viewer_python():
    """Returns (interpreter, env_overrides) for the panorama viewer.

    The viewer never imports qgis (Invariant 3), so it does not need
    QGIS's Python -- and on macOS it must NOT use it: QGIS's bundled
    python3.12 enforces library validation (no disable-library-validation
    entitlement, ARCHITECTURE.md), so it refuses to load
    pip-installed native extensions such as pyobjc, which pywebview's
    Cocoa backend needs. The viewer therefore runs on, in order:

    1. STREETSMART_VIEWER_PYTHON -- explicit override, any platform.
    2. The plugin-managed venv (macOS; created by the dependency
       installer in street_smart.py).
    3. QGIS's own interpreter -- correct on Windows/Linux, where no
       library-validation wall exists.
    """
    override = os.environ.get("STREETSMART_VIEWER_PYTHON")
    if override and _looks_like_python(override) and os.path.isfile(override):
        return override, dict(FOREIGN_PYTHON_ENV)

    if sys.platform == "darwin":
        venv_python = viewer_venv_python_path()
        if os.path.isfile(venv_python):
            return venv_python, dict(FOREIGN_PYTHON_ENV)

    return resolve_python_interpreter()


@log(logging.DEBUG, print_args=True)
def start_python_script(python_file_name, args, detached_process,
                        new_processgroup=True, python_spec=None,
                        extra_env=None):
    """Starts a python script, by default with the QGIS python interpreter.

    python_spec: optional (interpreter, env_overrides) tuple, e.g. from
    resolve_viewer_python(), to run the script on a different Python.
    extra_env: further environment variables for the child only.
    """
    base_path = os.path.dirname(os.path.abspath(__file__))
    file_to_execute = os.path.join(base_path, python_file_name)

    python_exe, env_overrides = python_spec or resolve_python_interpreter()
    if extra_env:
        env_overrides = dict(env_overrides or {})
        env_overrides.update(extra_env)
    if QGIS_IS_QT5:
        env_overrides = dict(env_overrides or {})
        env_overrides[NO_QGIS_ENV] = "1"

    launch_exe = python_exe
    if (sys.platform == "darwin"
            and python_file_name in ("panorama_viewer_webview.py",
                                     "oauth_login.py")):
        # A Python process keeps the Dock label "Python" even after changing
        # NSProcessInfo at runtime. Launching the two native viewer windows
        # through our tiny .app bundle gives macOS a real display name and
        # icon while still executing this exact interpreter.
        from .viewer_branding import macos_app_executable  # pylint: disable=import-outside-toplevel
        launch_exe = macos_app_executable(python_exe)

    command = [launch_exe, file_to_execute]
    command.extend(args)

    proc = start_command(command, detached_process, new_processgroup,
                         env_overrides=env_overrides)

    # logger.info("panoramaviewer pid: %s", proc.pid)
    return proc


def convert_meters_to_mapunits(value, map_canvas):
    """Converts and returns a value in meters to the units used in the
    canvas."""
    canvas_units = map_canvas.mapUnits()
    return convert_distance(value, 0, canvas_units)


def convert_distance(value, from_distance, to_distance):
    """Converts a distance to another distance unit"""
    # Conversion table for Meters, Km, Feet, NauticalMiles, Yards, Miles, Degrees, Centimeters, Millimeters, Unknown
    to_meters = [1, 1000, 0.3048, 1852.001, 0.9144, 1609.344, 111111.111, 0.01, 0.001, 1]

    value_in_meters = value * to_meters[from_distance]
    transformed_value = value_in_meters / to_meters[to_distance]
    logger.debug(transformed_value)
    #QgsMessageLog.logMessage(str(transformed_value),"transformed_value" )
    return transformed_value
