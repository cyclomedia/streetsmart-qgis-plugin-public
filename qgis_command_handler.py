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

''' Module fetches commands for QGIS Street Smart plugin '''
import queue

from qgis.core import Qgis  # pylint: disable=import-error

try:
    from . import oauth
    from .logger import Logger
    from .cone_handler import ConeHandler
    from .settings import Settings
    from .measure_handler import MeasureHandler
    from .window_loaded_handler import WindowLoadedHandler
    from .commands.create_measure_command import CreateMeasureCommand
except ImportError:
    # Absolute-import fallback is for standalone use only
    # (viewer subprocess, sphinx). Inside the QGIS package it
    # would fail with a misleading 'No module named ...' that
    # masks the real missing module -- re-raise the original.
    if __package__:
        raise
    import oauth
    from logger import Logger
    from cone_handler import ConeHandler
    from settings import Settings
    from measure_handler import MeasureHandler
    from window_loaded_handler import WindowLoadedHandler
    from commands.create_measure_command import CreateMeasureCommand


logger = Logger(__name__).get()  # pylint: disable=invalid-name


class QGISCommandHandler():  # pylint: disable=too-few-public-methods
    ''' Public interface for QGIS '''
    def __init__(self, streetsmart, command_queue):
        self.command_queue = command_queue
        self.streetsmart = streetsmart
        self.iface = streetsmart.iface
        height = Settings.getInstance().get_cone_height()
        self.cone_handler = ConeHandler(self.streetsmart, height)
        self.measureHandler = MeasureHandler(self.iface, None)
        self.window_loaded_handler = WindowLoadedHandler(self.streetsmart,
                                                         Settings.getInstance())
        # Debounced so a stream of measure updates while unarmed doesn't
        # stack the message bar; re-armed once the tool is checked again.
        self._measure_not_armed_warned = False

    def fetch_commands(self):
        ''' Fetch commands from queue '''
        try:
            while not self.command_queue.empty():
                comm = self.command_queue.get_nowait()
                if comm[0] == "cone":
                    logger.debug("Cone with %s", comm[1])
                    self.cone_handler.handle(comm[1])
                    # The first cone means the panorama is on screen.
                    self.streetsmart.on_viewer_progress("cone")
                elif comm[0] == "initialized":
                    logger.debug("Viewer API initialized")
                    self.streetsmart.on_viewer_progress("initialized")
                elif comm[0] == "measure":
                    commands = [c for c in self.streetsmart.commands if isinstance(c, CreateMeasureCommand)]
                    if commands and commands[0].is_checked:
                        logger.debug("Measure with %s", comm[1])
                        self.measureHandler.handle(comm[1])
                        self._measure_not_armed_warned = False
                    else:
                        logger.debug("Measure received but command is not checked")
                        self._warn_measure_not_armed()
                elif comm[0] == "windowloaded":
                    logger.debug("Window Loaded")
                    self.window_loaded_handler.handle(None)
                    self.streetsmart.on_viewer_progress("windowloaded")
                elif comm[0] == "stop":
                    logger.debug("Viewer Stopped")
                    # Stop is given when viewer is closed. Assume this here
                    self.streetsmart.buttonstate.viewer_open = False
                    self.streetsmart.buttonstate.panorama_viewer_server_port = 0
                    self.cone_handler.handle(None)
                    self.streetsmart.on_viewer_progress("stop")
                elif comm[0] == "serveron":
                    logger.debug("Server On")
                    self.streetsmart.pv_server_port = int(comm[1])
                elif comm[0] == "oauthuser":
                    # The viewer's oidc client renewed the OAuth session.
                    # Take it over, so the recording layer keeps a token that
                    # is still valid (refresh tokens are single use). The
                    # layer itself needs no attention: its requests get the
                    # current token from the network preprocessor.
                    logger.debug("OAuth session renewed by the viewer")
                    oauth.store_oidc_user(comm[1])
                    # Usually the layer needs no attention. If it was restored
                    # before this fresh token existed, however, its provider
                    # is already invalid and QGIS will not retry it itself.
                    self.streetsmart.repair_recording_layer_authentication()
                elif comm[0] == "oauthdiag":
                    # The viewer page reporting how signing in went. Logged
                    # rather than shown: it is diagnostic detail, and the user
                    # already gets a message from the viewer when init fails.
                    logger.warning("Viewer OAuth: %s", comm[1])
                else:
                    logger.debug("Unknown command %s", comm[0])
        except queue.Empty:
            logger.debug("QGIS Command Queue is empty")

    def _warn_measure_not_armed(self):
        ''' Tells the user once that a measurement was not saved because the
        "Start Measure" tool isn't armed in QGIS.

        Debounced: the viewer streams a "measure" update per vertex while
        drawing, and would otherwise stack a message bar entry per update.
        '''
        if self._measure_not_armed_warned or not self.iface:
            return
        self._measure_not_armed_warned = True
        self.iface.messageBar().pushMessage(
            "Street Smart",
            "Measurement not saved: click \"Start Measure\" on the Street "
            "Smart toolbar (with a vector layer selected) before drawing in "
            "the panorama viewer.",
            level=Qgis.Warning, duration=8)
