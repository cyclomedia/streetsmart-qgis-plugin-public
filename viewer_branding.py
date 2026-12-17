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

"""Native application identity shared by the standalone viewer windows.

The panorama and OAuth windows run in Python subprocesses. Without explicit
branding, Windows groups them under the Python interpreter and macOS uses the
Python executable's Dock name and icon. This module changes only that native
application identity; it has no QGIS dependency and is safe in the macOS
sidecar environment.
"""
import hashlib
import inspect
import logging
import os
import plistlib
import subprocess  # nosec B404 - fixed local commands, no shell
import sys

try:
    from .plugin_info import plugin_version
except ImportError:
    # Imported as a top-level module by the viewer subprocesses.
    from plugin_info import plugin_version


APPLICATION_NAME = "Street Smart"
ORGANIZATION_NAME = "Cyclomedia"
APPLICATION_ID = "com.cyclomedia.streetsmart.qgis-viewer"

_ASSET_DIRECTORY = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "viewer_assets")
PNG_ICON = os.path.join(_ASSET_DIRECTORY, "street-smart-256.png")
WINDOWS_ICON = os.path.join(_ASSET_DIRECTORY, "street-smart.ico")
MACOS_ICON = os.path.join(_ASSET_DIRECTORY, "street-smart.icns")


def _replace_file(path, content):
    """Atomically writes binary ``content`` when ``path`` has changed."""
    try:
        with open(path, "rb") as handle:
            if handle.read() == content:
                return
    except OSError:
        pass

    temporary = path + ".new"
    with open(temporary, "wb") as handle:
        handle.write(content)
    os.replace(temporary, path)


def _replace_symlink(path, target):
    """Atomically points ``path`` at ``target``."""
    if os.path.islink(path) and os.readlink(path) == target:
        return
    temporary = path + ".new"
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    os.symlink(target, temporary)
    os.replace(temporary, path)


def _foreign_python_env():
    """Environment for running a non-QGIS interpreter.

    Mirrors utils.FOREIGN_PYTHON_ENV; duplicated rather than imported because
    this module must stay QGIS-independent (utils imports it, not vice versa).
    """
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    return env


def _adhoc_sign(executable):
    """Re-signs a copied launcher ad-hoc, best effort.

    The framework launcher is signed inside its own Python.app, and that
    signature seals that bundle's Info.plist. Copied next to ours the seal no
    longer matches, and a Developer-ID/hardened-runtime launcher (python.org,
    Apple) is then SIGKILLed by AMFI at exec -- while an ad-hoc one (Homebrew)
    still runs, which is why this went unnoticed until a python.org machine.
    Signing the Mach-O as a plain file leaves the Info.plist unbound, so no
    plist hash is checked. Failure here is not fatal: the caller validates.

    `executable` must NOT be inside the bundle: at Contents/MacOS/<name>
    codesign signs the whole bundle instead, which fails on the bundle's
    pyvenv.cfg ("code object is not signed at all"), leaving the original
    signature in place and the launcher SIGKILLed -- see _install_launcher.
    """
    try:
        subprocess.run(  # nosec B603 B607 - fixed OS binary, no shell
            ["/usr/bin/codesign", "--force", "--sign", "-",
             "--identifier", APPLICATION_ID, executable],
            capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        logging.debug("Could not ad-hoc sign the Street Smart launcher",
                      exc_info=True)


def _install_launcher(source, executable, staging):
    """Puts an ad-hoc signed copy of the launcher `source` at `executable`.

    The copy is signed in `staging`, outside the bundle, and then moved into
    place; the signature is embedded in the file, so it survives the move.
    Signing it in place makes codesign treat it as the bundle's main
    executable and sign (and fail on) the whole bundle.

    Signing changes the file, so it can no longer be compared with `source`.
    A fingerprint of `source` in `staging` records what the installed copy
    was made from; it is only redone when the base Python's launcher changes
    or the copy was replaced by the fallback symlink.
    """
    with open(source, "rb") as handle:
        content = handle.read()
    fingerprint = hashlib.sha256(content).hexdigest()
    marker = os.path.join(staging, "launcher.sha256")
    if os.path.isfile(executable) and not os.path.islink(executable):
        try:
            with open(marker, "r", encoding="ascii") as handle:
                if handle.read().strip() == fingerprint:
                    return
        except OSError:
            pass

    os.makedirs(staging, exist_ok=True)
    staged = os.path.join(staging, APPLICATION_NAME)
    with open(staged, "wb") as handle:
        handle.write(content)
    os.chmod(staged, 0o700)
    _adhoc_sign(staged)
    os.replace(staged, executable)
    with open(marker, "w", encoding="ascii") as handle:
        handle.write(fingerprint)


def _launcher_runs(executable):
    """True if `executable` actually starts Python.

    The launcher is assembled from another installation's parts, so whether
    it runs depends on how that Python was signed and linked. Both known
    failures (AMFI kill, dyld failing a relative framework link) happen at
    exec, before any of our code runs: the process dies with an empty output
    log and neither viewer window ever appears, with nothing reported
    anywhere. One short subprocess turns that into a fallback.
    """
    try:
        result = subprocess.run(  # nosec B603 - locally assembled launcher
            [executable, "-c", "import sys"], capture_output=True,
            timeout=60, env=_foreign_python_env(), check=False)
    except (OSError, subprocess.SubprocessError):
        logging.debug("The Street Smart launcher could not be run",
                      exc_info=True)
        return False
    if result.returncode != 0:
        logging.warning(
            "The Street Smart launcher %r exited with %s: %s", executable,
            result.returncode,
            (result.stderr or b"")[-400:].decode("utf-8", "replace"))
        return False
    return True


def macos_app_executable(python_executable):
    """Returns a bundled launcher path that gives macOS the correct name.

    A runtime ``NSProcessInfo`` name is not used for the Dock tooltip when
    Python itself owns the application process; macOS takes that label from
    Python's bundle instead.  This lightweight local bundle supplies Street
    Smart's Info.plist and icon while its executable remains a symlink to the
    framework's small GUI launcher while retaining the exact virtual
    environment selected by the plugin. No Python runtime is copied or
    replaced.

    If the bundle cannot be prepared, callers can safely fall back to the
    original interpreter path.
    """
    if sys.platform != "darwin":
        return python_executable

    data = os.path.expanduser("~/Library/Application Support/streetsmart-qgis")
    bundle = os.path.join(data, "Street Smart.app")
    staging = os.path.join(data, "launcher")
    contents = os.path.join(bundle, "Contents")
    macos_directory = os.path.join(contents, "MacOS")
    resources = os.path.join(contents, "Resources")
    executable = os.path.join(macos_directory, APPLICATION_NAME)
    icon = os.path.join(resources, "street-smart.icns")

    try:
        os.makedirs(macos_directory, exist_ok=True)
        os.makedirs(resources, exist_ok=True)

        version = plugin_version()
        if not version[:1].isdigit():
            version = "0"  # bundle versions must be numeric
        info = {
            "CFBundleDisplayName": APPLICATION_NAME,
            "CFBundleExecutable": APPLICATION_NAME,
            "CFBundleIconFile": "street-smart.icns",
            "CFBundleIdentifier": APPLICATION_ID,
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleName": APPLICATION_NAME,
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "LSMinimumSystemVersion": "10.15",
            "NSHighResolutionCapable": True,
            "NSPrincipalClass": "NSApplication",
        }
        _replace_file(os.path.join(contents, "Info.plist"),
                      plistlib.dumps(info, sort_keys=True))

        with open(MACOS_ICON, "rb") as handle:
            _replace_file(icon, handle.read())

        target = os.path.abspath(python_executable)
        resolved = os.path.realpath(target)
        framework_version = os.path.dirname(os.path.dirname(resolved))
        gui_launcher = os.path.join(
            framework_version, "Resources", "Python.app", "Contents",
            "MacOS", "Python")
        copied = os.path.isfile(gui_launcher)
        if copied:
            # Owner-only executable (see _install_launcher): the bundle lives
            # in the user's own Application Support folder and is only ever
            # started by that user.
            _install_launcher(gui_launcher, executable, staging)
        else:
            # Non-framework Python installations have no GUI launcher. The
            # symlink still starts the viewer; the runtime AppKit fallback in
            # configure_native_identity supplies as much branding as that
            # interpreter permits.
            _replace_symlink(executable, target)

        # Python discovers a virtual environment from pyvenv.cfg beside the
        # directory containing its invoked executable. The bundle changes
        # that location from <venv>/bin to Contents/MacOS, so mirror the tiny
        # config file and link the environment's package directory into the
        # corresponding bundle location. This keeps sys.prefix and imports
        # isolated to the plugin-managed viewer environment.
        environment = os.path.dirname(os.path.dirname(target))
        environment_config = os.path.join(environment, "pyvenv.cfg")
        environment_lib = os.path.join(environment, "lib")
        if (os.path.isfile(environment_config)
                and os.path.isdir(environment_lib)):
            with open(environment_config, "rb") as handle:
                _replace_file(os.path.join(contents, "pyvenv.cfg"),
                              handle.read())
            _replace_symlink(os.path.join(contents, "lib"), environment_lib)
        else:
            stale_config = os.path.join(contents, "pyvenv.cfg")
            stale_lib = os.path.join(contents, "lib")
            if os.path.isfile(stale_config):
                os.unlink(stale_config)
            if os.path.islink(stale_lib):
                os.unlink(stale_lib)

        # Only hand back a launcher that has been proven to start. Branding is
        # cosmetic; a viewer window that never opens is not.
        if _launcher_runs(executable):
            return executable
        if copied:
            logging.warning(
                "The copied Python launcher does not run in the Street Smart "
                "bundle; falling back to a symlinked interpreter")
            _replace_symlink(executable, target)
            if _launcher_runs(executable):
                return executable
        logging.warning(
            "The Street Smart app bundle cannot start %r; launching the "
            "interpreter directly without native branding", target)
        return python_executable
    except OSError:
        logging.exception("Could not prepare the Street Smart macOS app bundle")
        return python_executable


def _set_windows_identity():
    """Gives Windows a stable taskbar grouping identity."""
    try:
        import ctypes  # pylint: disable=import-outside-toplevel
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]  # noqa: E501
            APPLICATION_ID)
    except Exception:  # pylint: disable=broad-except
        logging.exception("Could not set the Street Smart Windows app id")


def _set_macos_identity():
    """Overrides the unbundled Python process name and Dock icon."""
    try:
        from AppKit import NSApplication, NSImage  # pylint: disable=import-outside-toplevel
        application = NSApplication.sharedApplication()
        icon = NSImage.alloc().initWithContentsOfFile_(MACOS_ICON)
        if icon is not None:
            application.setApplicationIconImage_(icon)
    except Exception:  # pylint: disable=broad-except
        logging.exception("Could not set the Street Smart macOS Dock icon")

    # NSApplication has to claim the generated Street Smart bundle first.
    # Touching Foundation's process singleton before that causes framework
    # Python to register its own Python.app as the main bundle.
    try:
        from Foundation import NSProcessInfo  # pylint: disable=import-outside-toplevel
        process_info = NSProcessInfo.processInfo()
        setter = getattr(process_info, "setProcessName_", None)
        if setter is not None:
            setter(APPLICATION_NAME)
    except Exception:  # pylint: disable=broad-except
        logging.exception("Could not set the Street Smart macOS process name")


def configure_native_identity():
    """Applies the identity available before a native GUI loop starts."""
    if sys.platform == "win32":
        _set_windows_identity()
    elif sys.platform == "darwin":
        _set_macos_identity()


def webview_start_options(webview_module):
    """Returns supported branding options for ``webview.start``.

    Current pywebview versions accept a platform-specific application icon,
    but older versions did not. Signature detection preserves compatibility
    with an already-installed older dependency instead of making the viewer
    fail at startup with an unexpected keyword argument.
    """
    try:
        parameters = inspect.signature(webview_module.start).parameters
    except (TypeError, ValueError):
        return {}
    if "icon" not in parameters:
        return {}
    if sys.platform == "win32":
        return {"icon": WINDOWS_ICON}
    if sys.platform == "darwin":
        return {"icon": MACOS_ICON}
    return {"icon": PNG_ICON}


def configure_qt_application(application):
    """Sets the Qt application name, organization, and global window icon."""
    application.setApplicationName(APPLICATION_NAME)
    application.setApplicationDisplayName(APPLICATION_NAME)
    application.setOrganizationName(ORGANIZATION_NAME)
    application.setOrganizationDomain("cyclomedia.com")

    from PyQt6.QtGui import QIcon  # pylint: disable=import-outside-toplevel
    icon = QIcon(PNG_ICON)
    if not icon.isNull():
        application.setWindowIcon(icon)
    return icon
