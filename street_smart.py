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

"""Street Smart

This module is the main entrance for the QGIS plugin. The functions and classes
in this module make it possible to communicate between QGIS, the plugin
commands and the panorama viewer.

This module defines:

    - an AbstractCommand class which must be implemented by the actions which
      the plugin will register in the QGIS toolbar.

    - the StreetSmart class which is the entry point for the plugin and
      contains the necessary functionality for the plugin

    - a SendMessage class which sends message over TCP to the panorama viewer.

"""
import importlib


import inspect
import logging
import os
import os.path
import queue
import secrets
import signal
import socket
import subprocess
import sys
import time
import typing
import shutil



from abc import abstractmethod, ABCMeta
from threading import Thread
from qgis.PyQt.QtCore import (QTimer)  # pylint: disable=import-error
from qgis.PyQt.QtCore import (  # pylint: disable=import-error
    QEventLoop,
    QTranslator,
    QCoreApplication,
)

from qgis.core import (QgsVectorLayer, QgsExpressionContextUtils, QgsProject,
                       QgsNetworkAccessManager, Qgis)  # pylint: disable=import-error
# NB: QAction moved from QtWidgets to QtGui in Qt6; qgis.PyQt.QtGui provides
# it on Qt5 QGIS (3.44 LTR) too.
from qgis.PyQt.QtGui import (QIcon, QAction)  # pylint: disable=import-error
from qgis.PyQt.QtNetwork import QNetworkProxy  # pylint: disable=import-error
from qgis.PyQt.QtWidgets import (QMessageBox)  # pylint: disable=import-error
from qgis.PyQt.QtCore import (QObject, pyqtSignal)  # pylint: disable=import-error
from qgis.PyQt.QtWidgets import QInputDialog, QVBoxLayout, QWidget, QCheckBox, QDialog, QLabel, QDialogButtonBox

# pylint: disable=wildcard-import, unused-wildcard-import
# Try-Except construct is needed because sphinx autodoc feature does not
# import this module from a package and thus cannot use relative imports.
try:
    from . import oauth
    from .command_getter import (CommandGetter, CHANNEL_TOKEN_ENV,
                                 sign as sign_channel_message)
    from .logger import register_secret
    from .logger import Logger
    from .logger import log
    from .logger import set_socket_port
    from .logger import remove_handlers
    from .settings import Settings, qgis_ui_locale
    from .controller import initialize_servers
    from .loading_splash import LoadingSplash
    # Split out in 4.2; re-exported here, where the commands, cone_handler
    # and the tests import them from.
    from .abstract_command import (AbstractCommand, resource_icon,  # noqa: F401
                                   PLUGINDIRECTORY, RESOURCESDIRECTORY)
    from .button_state import StreetSmart_Cone, ButtonStateSubject  # noqa: F401
    from .viewer_messaging import SendMessage  # noqa: F401
    from .viewer_engine import (ViewerEngineMixin, VIEWER_HOSTS,  # noqa: F401
                                DEFAULT_VIEWER_HOST, resolve_viewer_host)
    from .utils import (start_python_script, convert_meters_to_mapunits,
                    resolve_python_interpreter, resolve_viewer_python,
                    viewer_venv_python_path, find_macos_base_python,
                    merge_env, python_version, MINIMUM_VIEWER_PYTHON,
                    FOREIGN_PYTHON_ENV)
except ImportError:
    # Absolute-import fallback is for standalone use only
    # (viewer subprocess, sphinx). Inside the QGIS package it
    # would fail with a misleading 'No module named ...' that
    # masks the real missing module -- re-raise the original.
    if __package__:
        raise
    import oauth
    from command_getter import (CommandGetter, CHANNEL_TOKEN_ENV,
                                sign as sign_channel_message)
    from logger import register_secret
    from logger import Logger
    from logger import log
    from logger import set_socket_port
    from logger import remove_handlers
    from settings import Settings, qgis_ui_locale
    from controller import initialize_servers
    from loading_splash import LoadingSplash
    # Split out in 4.2; re-exported here, where the commands, cone_handler
    # and the tests import them from.
    from abstract_command import (AbstractCommand, resource_icon,  # noqa: F401
                                   PLUGINDIRECTORY, RESOURCESDIRECTORY)
    from button_state import StreetSmart_Cone, ButtonStateSubject  # noqa: F401
    from viewer_messaging import SendMessage  # noqa: F401
    from viewer_engine import (ViewerEngineMixin, VIEWER_HOSTS,  # noqa: F401
                                DEFAULT_VIEWER_HOST, resolve_viewer_host)
    from utils import (start_python_script, convert_meters_to_mapunits,
                   resolve_python_interpreter, resolve_viewer_python,
                   viewer_venv_python_path, find_macos_base_python,
                   merge_env, python_version, MINIMUM_VIEWER_PYTHON,
                   FOREIGN_PYTHON_ENV)
# pylint: enable=wildcard-import, unused-wildcard-import






# Module constants
HOST = "localhost"
COMMANDSDIRECTORY = "commands"
# How often the plugin checks whether the OAuth access token needs renewing.
# Well under the ~1 hour lifetime of a Cyclomedia access token, and cheap: it
# is a settings read unless the token is actually close to expiring.
OAUTH_REFRESH_INTERVAL_MS = 5 * 60 * 1000


FILENAME = os.path.basename(__file__)
if __name__ == "__main__":
    logger = Logger(FILENAME).get()
else:
    logger = Logger(__name__).get()  # pylint: disable=invalid-name

show_cmd = False





class StreetSmart(ViewerEngineMixin):  # pylint: disable=too-many-instance-attributes
    """QGIS Plugin Implementation.

    The StreetSmart class is the intermediate between QGIS and the Street Smart
    plugin functionality. The constructor gets an instance of the QgsInterface.
    The class must have an initGui, """

    def __init__(self, iface):
        """Constructor.

        :param iface: An interface instance that will be passed to this class
            which provides the hook by which you can manipulate the QGIS
            application at run time.
        :type iface: QgsInterface
        """
        if logger:
            logger.debug("Init Street Smart Plugin")

        # Save reference to the QGIS interface
        self.iface = iface
        # initialize plugin directory
        plugin_dir = os.path.dirname(__file__)
        # initialize locale (QGIS's effective UI language; never None)
        locale = qgis_ui_locale()[0:2]
        if logger:
            logger.debug("Locale: %s", locale)
        locale_path = os.path.join(
            plugin_dir,
            'i18n',
            'StreetSmart_{}.qm'.format(locale))

        if logger:
            logger.debug("Locale path: %s", locale_path)
        if os.path.exists(locale_path):
            if logger:
                logger.debug("Install Translator")
                logger.debug("Locale path: %s", locale_path)
                logger.debug("Locale: %s", locale)
            self.translator = QTranslator()
            self.translator.load(locale_path)
            QCoreApplication.installTranslator(self.translator)

        # Declare instance attributes
        self.actions = []
        self.commands = []  # Commands must be save, otherwise they disappear
        self.proc = None
        self.__pv_server_port = 0
        # One command server per viewer process, replaced on the next open,
        # and one timer draining its queue for the whole session (it used to
        # be a fresh, never-ending zero-interval timer chain per open).
        self.command_getter = None
        self.command_timer = None
        self.loading_splash = None
        self.__viewer_starting = False
        # Secret for the command channel of the current viewer (see
        # command_getter.CHANNEL_TOKEN_ENV); new for every viewer process.
        self.channel_token = None

        self.menu = self.tr(u'&Street Smart')
        self.toolbar = self.iface.addToolBar(u'Street Smart')
        self.toolbar.setObjectName(u'Street Smart')
        self.buttonstate = ButtonStateSubject(iface, self)
        self.command_queue = queue.Queue()
        self.command_handler = None
        self.log_port = None
        self.log_pid = None
        self.log_proc = None
        # A LoginRunner is a QObject driven by a QTimer; without a reference
        # here it is garbage collected the moment the settings dialog's slot
        # returns and the login never completes.
        self.oauth_login_runner = None
        # Why the background dependency install failed, if it did. Written by
        # the installer thread, read by the preflight message: without it the
        # user only ever meets the consequence ("no module named 'webview'"),
        # never the cause.
        self.viewer_dependency_error = None
        self.oauth_refresh_timer = None
        # Dependency auto-install removed: it ran pip synchronously on the
        # GUI thread with no timeout, freezing QGIS at load. geojson is no
        # longer used at all; shapely ships with QGIS.


    @property
    def pv_server_port(self):
        """Returns the Panorama Viewer server port."""
        return self.__pv_server_port

    @pv_server_port.setter
    def pv_server_port(self, value):
        logger.debug("Set port %s", value)
        self.buttonstate.panorama_viewer_server_port = value

    @property
    def panorama_viewer_visible(self):
        """Returns true if the panorama viewer is visible."""
        if self.proc is not None:
            poll = self.proc.poll()
            if poll is None:
                # panoramaview subprocess is still alive
                return True

        return False

    def get_action_for_command(self, command):
        """Returns the QGIS action for the Street Smart command."""
        action = None
        if self.commands:
            try:
                command_index = self.commands.index(command)
            except ValueError:
                command_index = -1

            if command_index >= 0:
                action = self.actions[command_index]

        return action

    def sendToViewer(self, msg: str):  # pylint: disable=invalid-name
        """Sends message to viewer."""
        # Only the command name: the arguments can carry credentials.
        command = msg.split("|", 1)[0].strip()
        logger.debug("Send message to PanoramaViewer: %s", command)

        sender = SendMessage(self.buttonstate,
                             sign_channel_message(msg, self.channel_token),
                             command)
        sender.start()

    # noinspection PyMethodMayBeStatic
    @staticmethod
    def tr(message):  # pylint: disable=invalid-name
        """Get the translation for a string using Qt translation API.

        We implement this ourselves since we do not inherit QObject.

        :param message: String for translation.
        :type message: str, QString

        :returns: Translated version of message.
        :rtype: QString
        """
        # noinspection PyTypeChecker,PyArgumentList,PyCallByClass
        return QCoreApplication.translate('StreetSmart', message)

    def add_action(  # pylint: disable=too-many-arguments
            self,
            icon_path,
            text,
            callback,
            enabled_flag=True,
            add_to_menu=True,
            add_to_toolbar=True,
            status_tip=None,
            whats_this=None,
            parent=None):
        """Add a toolbar icon to the toolbar.

        :param icon_path: Path to the icon for this action. Can be a resource
            path (e.g. ':/plugins/foo/bar.png') or a normal file system path.
        :type icon_path: str

        :param text: Text that should be shown in menu items for this action.
        :type text: str

        :param callback: Function to be called when the action is triggered.
        :type callback: function

        :param enabled_flag: A flag indicating if the action should be enabled
            by default. Defaults to True.
        :type enabled_flag: bool

        :param add_to_menu: Flag indicating whether the action should also
            be added to the menu. Defaults to True.
        :type add_to_menu: bool

        :param add_to_toolbar: Flag indicating whether the action should also
            be added to the toolbar. Defaults to True.
        :type add_to_toolbar: bool

        :param status_tip: Optional text to show in a popup when mouse pointer
            hovers over the action.
        :type status_tip: str

        :param parent: Parent widget for the new action. Defaults None.
        :type parent: QWidget

        :param whats_this: Optional text to show in the status bar when the
            mouse pointer hovers over the action.

        :returns: The action that was created. Note that the action is also
            added to self.actions list.
        :rtype: QAction
        """

        icon = QIcon(icon_path)
        action = QAction(icon, text, parent)
        action.triggered.connect(callback)
        action.setEnabled(enabled_flag)

        if status_tip is not None:
            action.setStatusTip(status_tip)

        if whats_this is not None:
            action.setWhatsThis(whats_this)

        if add_to_toolbar:
            # Adds plugin icon to Plugins toolbar
            self.toolbar.addAction(action)
#            self.iface.addToolBarIcon(action)

        if add_to_menu:
            self.iface.addPluginToMenu(
                self.menu,
                action)

        self.actions.append(action)

        return action

    def initGui(self):  # pylint: disable=invalid-name
        """Creates the menu entries and toolbar icons inside the QGIS GUI."""

        # Background thread; must never block plugin load (see the method's
        # docstring for the history behind that requirement).
        self.ensure_viewer_dependency()

        log_pid, server_log_port, log_proc = initialize_servers()
        logger.debug("Log service pid %s, port %s", log_pid, server_log_port)
        self.log_port = server_log_port
        self.log_pid = log_pid
        self.log_proc = log_proc
        set_socket_port(server_log_port)
        # Must create a new logger to add the tcp handler.
        # The set_socket_port apparently does not suffice
        Logger(__name__, port=server_log_port).get()  # pylint: disable=invalid-name
        logger.info("=== %s initialized ===", __name__)

        self.install_commands()
        # Authenticates the Atlas recording WFS. Installed at load, not when
        # the layer is added: a project saved with the layer in it opens
        # without anyone touching the plugin's actions.
        oauth.install_network_authentication()
        # A project may already be open when the plugin is enabled or
        # upgraded; projectRead will not fire for it.
        self.secure_recording_layers()
        # The saved access token is normally expired after QGIS has been
        # closed overnight. Refresh it now, before project restoration starts
        # the saved WFS provider; waiting for the first five-minute timer tick
        # makes that provider fail its one-shot capabilities request.
        self.refresh_oauth_session()
        self.start_oauth_refresh_timer()

    # -- OAuth --------------------------------------------------------------
    @log()
    def start_oauth_login(self, on_finished):
        """Runs the interactive OAuth login window.

        ``on_finished(success, message)`` is called on the GUI thread when the
        login finished, was cancelled or failed. The window runs on the same
        browser engine (and interpreter) as the panorama viewer -- QGIS's own
        Python has no usable browser on every platform.
        """
        # The login window shares the viewer's browser profile so the identity
        # provider's session cookie lands where the viewer looks for it, and
        # both engines lock that profile directory -- so the viewer has to go
        # first. No loss: it cannot show anything useful mid-login anyway.
        self.close_viewer_and_wait()

        host = resolve_viewer_host()
        if not self.viewer_engine_available(host):
            on_finished(False, self._viewer_unavailable_message(host))
            return

        spec = resolve_viewer_python() if host == "webview" else None
        if self.oauth_login_runner is not None:
            self.oauth_login_runner.deleteLater()
        runner = oauth.LoginRunner(
            host, spec, proxy_args=self.__create_proxy_command_line_arguments(),
            parent=self.buttonstate)
        runner.finished.connect(on_finished)
        runner.finished.connect(
            lambda succeeded, _message: succeeded
            and self.on_oauth_session_changed())
        self.oauth_login_runner = runner
        runner.start()

    @log()
    def close_viewer_and_wait(self, timeout_s=10):
        """Closes the panorama viewer and waits for the process to be gone.

        Waiting matters: the browser profile directory is locked for as long
        as the viewer process lives, so a login window started too early gets
        no profile (WebView2 refuses to start at all).
        """
        if not self.panorama_viewer_visible:
            return
        self.hide_viewer()
        deadline = time.time() + timeout_s
        while self.panorama_viewer_visible and time.time() < deadline:
            # Keep the GUI responsive: the viewer answers "stop" over the
            # command channel, which QGIS processes on this thread.
            QCoreApplication.processEvents()
            time.sleep(0.05)
        if self.panorama_viewer_visible:
            logger.warning("The viewer did not close in time; terminating it")
            try:
                self.proc.terminate()
            except OSError:
                logger.exception("Could not terminate the viewer")

    def start_oauth_refresh_timer(self):
        """Keeps the stored access token usable while QGIS stays open.

        Access tokens live about an hour; the Atlas WFS layer would start
        returning 401s after that without a refresh. The viewer refreshes on
        its own while it is open (and hands the result back, see
        qgis_command_handler), so this only has to cover the time it is not.
        """
        self.oauth_refresh_timer = QTimer()
        self.oauth_refresh_timer.timeout.connect(self.refresh_oauth_session)
        self.oauth_refresh_timer.start(OAUTH_REFRESH_INTERVAL_MS)

    def refresh_oauth_session(self):
        """Refreshes the access token and repairs a failed saved WFS layer."""
        try:
            if not Settings.getInstance().settings[Settings.USE_OAUTH].value:
                return
            if not oauth.is_authenticated():
                return
            if self.panorama_viewer_visible:
                # IdentityServer rotates refresh tokens, so only one party may
                # use one: while the viewer is open, that party is the viewer.
                return
            if oauth.access_token():
                # Valid providers read the refreshed token from the request
                # preprocessor automatically. A provider restored earlier
                # with an expired token is already invalid and never retries,
                # so rebuild only that case.
                self.repair_recording_layer_authentication()
        except Exception:  # pylint: disable=broad-except
            logger.exception("Refreshing the OAuth session failed")

    def repair_recording_layer_authentication(self):
        """Retries a saved recording layer whose provider failed to start."""
        try:
            from .commands.add_atlas_wfs_layer_command import (
                refresh_recording_layer_authentication)
        except ImportError:
            if __package__:
                raise
            from commands.add_atlas_wfs_layer_command import (
                refresh_recording_layer_authentication)
        refresh_recording_layer_authentication(only_invalid=True)

    def secure_recording_layers(self):
        """Removes credentials older versions stored in recording layers."""
        try:
            from .commands.add_atlas_wfs_layer_command import (
                remove_stored_credentials)
        except ImportError:
            if __package__:
                raise
            from commands.add_atlas_wfs_layer_command import (
                remove_stored_credentials)
        try:
            if remove_stored_credentials() and self.iface:
                self.iface.messageBar().pushMessage(
                    self.tr("Street Smart"),
                    self.tr("The Cyclomedia password is no longer stored in "
                            "this project. Save the project to remove it "
                            "from the project file as well."),
                    level=Qgis.MessageLevel.Info, duration=10)
        except Exception:  # pylint: disable=broad-except
            logger.exception("Could not remove stored credentials")

    def on_oauth_session_changed(self):
        """Re-applies the new credentials to the layers that carry them."""
        try:
            from .commands.add_atlas_wfs_layer_command import (
                refresh_recording_layer_authentication)
        except ImportError:
            if __package__:
                raise
            from commands.add_atlas_wfs_layer_command import (
                refresh_recording_layer_authentication)
        # Runs as a Qt slot: an exception escaping it closes QGIS on PyQt5
        # (QGIS 3.44), so log it instead, like refresh_oauth_session().
        try:
            refresh_recording_layer_authentication()
        except Exception:  # pylint: disable=broad-except
            logger.exception("Could not reload the recording layer after "
                             "the sign-in changed")

    def current_layer_changed(self, new_current_layer):
        """ Event handler when current layer changes """
        is_vector_layer = isinstance(new_current_layer, QgsVectorLayer)
        if is_vector_layer and new_current_layer.isEditable():
            geometry_type = self.get_vectorlayer_feature_type(new_current_layer)
            geometry_type = geometry_type if geometry_type else 'point'  # Set default value
            self.sendToViewer("restartmeasure|" + geometry_type)
        else:
            self.sendToViewer("stopmeasure")

    @log(level=logging.DEBUG, print_return=True)
    def get_vectorlayer_feature_type(self, layer):
        """ Returns the geometric type of features are kept in the layer """
        geometry_type = layer.geometryType()
        return self.__geometry_to_string(geometry_type)

    @staticmethod
    @log(level=logging.DEBUG, print_args=True, print_return=True)
    def __geometry_to_string(geometry_type: int):
        """Converts a geomtry type to a readable string."""
        if geometry_type == 0:
            return "point"
        if geometry_type == 1:
            return "polyline"
        if geometry_type == 2:
            return 'polygon'

        return None

    @log(level=logging.DEBUG)
    def __add_actions(self, modules):
        """ Add Actions """
        toolbar_ordered_commands = ['AddAtlasWFSLayerCommand',
                                    'ShowCycloramaCommand',
                                    'AddOverlayCommand',
                                    'CreateMeasureCommand',
                                    'ManageSettingsCommand',
                                    'ShowHelpCommand',
                                    ]

        all_commands = {}
        for module in modules:
            pkg_parent = module[0]
            command_module = module[1]
            clsmembers = inspect.getmembers(command_module,
                                            inspect.isclass)
            for clsname, cls in clsmembers:
                if (cls.__module__.startswith(pkg_parent) and
                    issubclass(cls, AbstractCommand)):
                        all_commands[clsname] = cls

        for cmd in toolbar_ordered_commands:
            if cmd in all_commands:
                cls = all_commands[cmd]
                del all_commands[cmd]
                self.__create_action_from_class(cls, True)

        for cmd in all_commands:
            cls = all_commands[cmd]
            self.__create_action_from_class(cls, False)

        # Import QGISCommandHandler here, to prevent cyclic imports e.g.
        # QGISCommandHandler imports CreateMeasureCommand which imports
        # StreetSmart which imports logger
        # pylint: disable=import-outside-toplevel
        from .qgis_command_handler import QGISCommandHandler
        # pylint: enable=import-outside-toplevel
        self.command_handler = QGISCommandHandler(self, self.command_queue)

    def __create_action_from_class(self, command_class, add_to_toolbar):
        """ Create an action from a given AbstractCommand class """
        command_instance = command_class(self.iface, self)
        if hasattr(command_instance, 'enabled'):
            enabled = command_instance.enabled
        else:
            enabled = True

        self.add_action(
            command_instance.icon_path(),
            text=self.tr(command_instance.text()),
            add_to_toolbar=add_to_toolbar,
            enabled_flag=enabled,
            callback=command_instance.callback,
            parent=command_instance.parent())

        self.commands.append(command_instance)

    def install_commands(self):
        """ Install all the commands """
        modules = _import_commands(COMMANDSDIRECTORY)
        self.__add_actions(modules)
        # The plugin can be enabled (or reloaded) with a project open that
        # already has the recording layer; no signal reports that case.
        self.buttonstate.atlas_added = (
            self.buttonstate.project_contains_atlas_layer())

    @log(print_return=True)
    def __start_qgis_command_tcp_server(self, command_queue):
        """ Start tcp server to get commands from panoramaviewer """
        # The previous viewer is gone by now (show_viewer only gets here when
        # no viewer process is alive). Its server normally stopped itself on
        # the viewer's "stop", but not if the viewer crashed.
        self.__stop_command_server()
        # A fresh channel secret per viewer process. Registered as a secret
        # so the log redaction filter scrubs it from every log line.
        self.channel_token = secrets.token_hex(16)
        register_secret(self.channel_token)
        server = CommandGetter(command_queue, token=self.channel_token)
        server.daemon = True
        port = server.server_address[1]
        server.start()
        self.command_getter = server
        return port

    def __stop_command_server(self):
        """Shuts down the command server of the previous viewer, if any."""
        server, self.command_getter = self.command_getter, None
        if server is None:
            return

        def stop():
            try:
                server.shutdown()
            except (OSError, RuntimeError):
                logger.debug("Command server was already stopped")
        # In a thread: socketserver's shutdown() waits for serve_forever()
        # to acknowledge, and must never be able to block the GUI thread.
        Thread(target=stop, daemon=True,
               name="streetsmart-command-server-stop").start()

    def __create_proxy_command_line_arguments(self):
        """Returns the effective, live QGIS proxy for the viewer.

        The viewer is a separate process, so it cannot inherit QGIS's
        QNetworkAccessManager. Reading its configured fallback proxy here is
        preferable to re-reading QgsSettings or urllib's OS proxy snapshot:
        it is the same object which successfully loads WFS and basemap data,
        and it reflects settings changed during this QGIS session.
        """
        from . import proxyutils

        manager = QgsNetworkAccessManager.instance()
        proxy = manager.fallbackProxy()
        proxy_type = proxy.type()

        enum = QNetworkProxy.ProxyType
        if manager.useSystemProxy() or proxy_type == enum.DefaultProxy:
            proxy_name = "DefaultProxy"
            enabled = True
        elif proxy_type == enum.NoProxy:
            proxy_name = "NoProxy"
            enabled = False
        elif proxy_type == enum.Socks5Proxy:
            proxy_name = "Socks5Proxy"
            enabled = True
        elif proxy_type in (enum.HttpProxy, enum.HttpCachingProxy):
            proxy_name = "HttpProxy"
            enabled = True
        else:
            # Street Smart performs no FTP requests. Treat unsupported proxy
            # kinds as direct instead of silently applying the wrong scheme.
            proxy_name = "NoProxy"
            enabled = False

        proxy_settings = proxyutils.ProxySettings(
                use_proxy_server=enabled,
                proxy_server_type=proxy_name,
                proxy_excluded_urls=manager.excludeList(),
                proxy_no_proxy_urls=manager.noProxyList(),
                proxy_address=proxy.hostName(),
                proxy_port=proxy.port()
        )
        arguments = proxyutils.create_proxy_command_line_arguments(
            proxy_settings, {})
        logger.info("Viewer proxy handoff: type=%s host=%s port=%s "
                    "bypass=%s", proxy_name, proxy.hostName(), proxy.port(),
                    arguments[-1] if arguments else "")
        return arguments

    @log(print_return=True)
    def __create_command_line_arguments(self, port, log_port):
        """Returns the command line arguments for the viewer process."""
        cmd_line_args = [str(port), str(log_port)]
        cmd_line_args.extend(self.__create_proxy_command_line_arguments())

        # Add --use-direct-loading flag if OAuth is enabled
        qgis_settings = Settings.getInstance().settings
        use_oauth = qgis_settings[Settings.USE_OAUTH].value
        if use_oauth:
            logger.debug("OAuth is enabled, adding --use-direct-loading flag")
            cmd_line_args.append("--use-direct-loading")

        return cmd_line_args

    @log()
    def start_panorama_viewer(self, port, log_port):
        """ Start the panorama viewer in another process """
        cmd_line_args = self.__create_command_line_arguments(port, log_port)
        host = resolve_viewer_host()
        # The webview host may run on a different interpreter than QGIS's
        # (mandatory on macOS -- see resolve_viewer_python's docstring).
        spec = resolve_viewer_python() if host == "webview" else None
        logger.info("Viewer host: %s (interpreter: %s)", host,
                    spec[0] if spec else "qgis")
        # The channel secret travels in the environment, not on the command
        # line: other users can list a process's arguments, not its
        # environment.
        return start_python_script(
            VIEWER_HOSTS[host], cmd_line_args, not show_cmd,
            python_spec=spec,
            extra_env={CHANNEL_TOKEN_ENV: self.channel_token or ""})

    @log()
    def show_viewer(self):
        """Show the panorama viewer window"""

        if self.panorama_viewer_visible or self.__viewer_starting:
            return
        self.__viewer_starting = True
        try:
            self.__start_viewer_process()
        finally:
            self.__viewer_starting = False

    def __start_viewer_process(self):
        """show_viewer() proper; guarded against re-entry by the caller."""
        # Shown first, so that even the (now rare) engine check below happens
        # with the logo up instead of a QGIS that looks frozen.
        splash = self.__loading_splash()
        splash.start()
        # Paint it now, but take no clicks: a second map click while this
        # one is still starting the viewer must not start another one.
        QCoreApplication.processEvents(
            QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

        # Without this the viewer subprocess dies on startup and the only
        # symptom is that nothing happens, which is the plugin's longest
        # standing support complaint.
        host = resolve_viewer_host()
        if not self.viewer_engine_available(host):
            splash.cancel()
            QMessageBox.warning(
                self.iface.mainWindow() if self.iface else None,
                self.tr("Panorama viewer unavailable"),
                self._viewer_unavailable_message(host),
                QMessageBox.StandardButton.Ok)
            return

        # Command server must be started before the viewer is shown.
        port = self.__start_qgis_command_tcp_server(self.command_queue)

        try:
            self.proc = self.start_panorama_viewer(port, self.log_port)
        except Exception:
            splash.cancel()
            raise

        # Start fetching commands
        self.__start_command_timer()

    def __loading_splash(self):
        """The loading window, created on first use."""
        if self.loading_splash is None:
            self.loading_splash = LoadingSplash(
                self.iface.mainWindow() if self.iface else None,
                # Also alive while show_viewer() is still starting the
                # process: the splash timer can tick before self.proc exists.
                is_alive=lambda: (self.__viewer_starting
                                  or self.panorama_viewer_visible),
                on_failed=self.__viewer_start_failed)
        return self.loading_splash

    def __viewer_start_failed(self, reason):
        """The viewer died or hung while starting (see LoadingSplash)."""
        logger.warning("Viewer start-up failed: %s", reason)
        # Re-check the browser engine next time: the remembered success may
        # be what is now out of date (e.g. pywebview was uninstalled).
        self.forget_viewer_engine()
        # No viewer: grey out Add Overlay / Start Measure again, as the
        # viewer's own "stop" message would have done.
        if not self.panorama_viewer_visible:
            self.buttonstate.viewer_open = False
            self.buttonstate.panorama_viewer_server_port = 0
        if self.iface:
            self.iface.messageBar().pushMessage(
                self.tr("Street Smart"), reason,  # already translated
                level=Qgis.MessageLevel.Warning, duration=10)

    def on_viewer_progress(self, stage):
        """Start-up milestones reported by the viewer, for the loading window.

        ``stage`` is "windowloaded", "initialized", "cone" (panorama on
        screen) or "stop". Ignored when no loading window is showing, i.e.
        for every message after start-up.
        """
        splash = self.loading_splash
        if splash is None or not splash.active:
            return
        if stage == "cone":
            splash.finish()
        elif stage == "stop":
            splash.cancel()
        else:
            splash.advance(stage)

    def __start_command_timer(self):
        """Drains the viewer's commands on the GUI thread, every 100 ms.

        A single timer for the whole session. get_timer_interval() is in
        seconds; int() of it used to give 0, i.e. a busy loop, and every
        viewer open stacked another one that never stopped.
        """
        if self.command_timer is None:
            self.command_timer = QTimer()
            self.command_timer.timeout.connect(self.__fetch_viewer_commands)
        if not self.command_timer.isActive():
            interval_ms = int(
                Settings.getInstance().get_timer_interval() * 1000)
            self.command_timer.start(max(interval_ms, 20))

    def __fetch_viewer_commands(self):
        """ Fetch the commands from the panorama viewer """
        try:
            self.command_handler.fetch_commands()
        except Exception:  # pylint: disable=broad-except
            # One bad message must not stop the timer for the session.
            logger.exception("Handling a viewer command failed")

    @log()
    def __remove_actions(self):
        """Removes the Qt actions"""
        for action in self.actions:
            self.iface.removePluginMenu(
                self.tr(u'&Street Smart'),
                action)
            self.iface.removeToolBarIcon(action)

    @log()
    def hide_viewer(self):
        """Stops the panorama viewer."""
        if self.panorama_viewer_visible:
            self.sendToViewer("stopviewer")

    @log()
    def unload(self):
        """Restores the state of QGIS as if the plugin was never installed.

        Removes the plugin menu items and icons from QGIS GUI. Stops the
        viewer, the timers and the command server, and disconnects every
        QGIS signal, so a reload or upgrade leaves nothing of this instance
        behind. Each step is guarded: one failure must not skip the rest.
        """
        def attempt(step, *args):
            try:
                step(*args)
            except Exception:  # pylint: disable=broad-except
                logger.exception("Unload step %s failed",
                                 getattr(step, "__name__", step))

        attempt(self.hide_viewer)
        if self.loading_splash is not None:
            attempt(self.loading_splash.cancel)
            attempt(self.loading_splash.deleteLater)
            self.loading_splash = None

        for timer_name in ("oauth_refresh_timer", "command_timer"):
            timer = getattr(self, timer_name)
            if timer is not None:
                attempt(timer.stop)
                setattr(self, timer_name, None)
        if self.oauth_login_runner is not None:
            attempt(self.oauth_login_runner.deleteLater)
            self.oauth_login_runner = None
        attempt(oauth.remove_network_authentication)

        attempt(self.__stop_command_server)
        attempt(self.__stop_log_service)

        for command in self.commands:
            attempt(command.unload)
        attempt(self.buttonstate.disconnect_signals)
        attempt(self.__remove_cone)

        attempt(self.__remove_actions)

        # remove the toolbar: `del` only dropped the Python name and left
        # the (empty) toolbar in the QGIS window after every reload.
        if self.toolbar is not None:
            attempt(self.iface.mainWindow().removeToolBar, self.toolbar)
            attempt(self.toolbar.deleteLater)
            self.toolbar = None

        logger.info("Shutdown")
        remove_handlers()

    def __remove_cone(self):
        """Takes the viewing cone off the map."""
        cone = self.buttonstate.previous_cone
        if (cone is not None and cone.cone is not None
                and cone.cone.scene() is not None):
            cone.cone.scene().removeItem(cone.cone)

    def __stop_log_service(self):
        """Stops the log listener.

        Through the Popen where possible: the pid only exists if the
        handshake succeeded, and it is stale the moment the listener dies on
        its own. Falling back to it keeps older behaviour for the case where
        the process was started but never reported back.
        """
        proc = self.log_proc
        self.log_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
                return
            except (OSError, subprocess.SubprocessError):
                logger.debug("Log service did not stop when asked")
        self.__kill_process(self.log_pid)

    @staticmethod
    @log(print_args=True)
    def __kill_process(pid):
        """Kills a process, if it is still there to kill.

        The pid comes from the log listener over a socket, so it is None
        when the handshake never completed and stale once the listener has
        gone. Neither is a reason to raise out of unload() and abandon the
        rest of it.
        """
        if not pid:
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def _import_commands(directory: str) -> typing.List:
    """Imports all the modules under a given directory.

    :paramater directory: absolute path to the directory which contains the
        modules
    :returns: A list with all the modules in the directory"""
    _old_cwd = os.getcwd()
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    result = []

    # Drop command modules left over from a previous load of the plugin in
    # this QGIS session. QGIS only unloads the modules it saw imported
    # through `import` statements; these are loaded with importlib, so after
    # a reinstall/upgrade without a restart QGIS handed back the old copies,
    # whose classes derive from the old AbstractCommand and were skipped:
    # the toolbar came up with only some of its buttons.
    package = ".".join(__name__.split('.')[:-1])
    if package:
        prefix = package + "." + directory
        for name in [name for name in sys.modules
                     if name == prefix or name.startswith(prefix + ".")]:
            del sys.modules[name]

    possible_commands = os.listdir(directory)

    for command in possible_commands:
        if not (command != "__init__.py" and command.endswith(".py")):
            continue

        if logger:
            logger.debug("Import %s", command)
        filename, _ = os.path.splitext(command)
        modulename = directory + "." + filename
        if __name__ != '__main__':
            pkg = ".".join(__name__.split('.')[:-1])
            if len(pkg.strip()) > 0:
                modulename = pkg + "." + modulename
                pkg_parent = pkg + "." + directory
        try:
            command_module = importlib.import_module(modulename)
            result.append((pkg_parent, command_module))
        except ImportError:
            logger.exception("Could not load command module %s", modulename)

    # Restore old path
    os.chdir(_old_cwd)

    return result
