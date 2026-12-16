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

""" Module select cyclorama """
import json
import logging

from qgis.gui import (QgsMapToolEmitPoint)  # pylint: disable=import-error
from ..logger import Logger
from ..logger import log
from ..street_smart import AbstractCommand, resource_icon

logger = Logger(__name__).get()


class ShowCycloramaCommand(AbstractCommand):
    """
    Class for Show Cyclorama Command
    """
    def __init__(self, iface, streetsmart):
        """
        Constructor
        """
        super().__init__(iface, streetsmart)
        super().set_disabled()
        self.streetsmart.buttonstate.atlas_wfs_added.connect(self.set_enabled)
        self.streetsmart.buttonstate.atlas_wfs_removed.connect(
            self.set_disabled)
        self.select_point_tool = QgsMapToolEmitPoint(self.iface.mapCanvas())
        self.select_point_tool.canvasClicked.connect(self.canvas_clicked)

    def unload(self):
        """Takes the point picker off the map before the plugin goes."""
        canvas = self.iface.mapCanvas()
        if canvas.mapTool() is self.select_point_tool:
            canvas.unsetMapTool(self.select_point_tool)
        try:
            self.select_point_tool.canvasClicked.disconnect(
                self.canvas_clicked)
        except (TypeError, RuntimeError):
            pass

    @staticmethod
    def icon_path():
        """
        Path for the icon
        """
        return resource_icon('street_smart_goto_point.svg')

    def text(self):
        """
        Text for the command to show
        """
        return super().tr('Select Cyclorama point')

    def parent(self):
        """
        Parent
        """
        return self.iface.mainWindow()

    def callback(self):
        """
        Code to execute when command is clicked
        """
        if self.require_authentication():
            self.iface.mapCanvas().setMapTool(self.select_point_tool)

    @log(logging.DEBUG, print_return=True)
    def __create_point_string(self, point) -> str:
        """Creates JSON string from point"""
        logger.debug("Select cyclorama around (%s,%s)", point.x, point.y)
        point = "{},{}".format(point.x(), point.y())
        crs = self.iface.mapCanvas().mapSettings().destinationCrs().authid()
        msg = {}
        msg["point"] = point
        msg["crs"] = crs
        return json.dumps(msg).replace('\n', '')

    def __send_point_to_viewer(self, point) -> None:
        """Sends the view point to the viewer."""
        msg = self.__create_point_string(point)
        msg = "open|" + msg + '\n'

        self.streetsmart.sendToViewer(msg)

    @log(logging.DEBUG, print_args=True)
    def canvas_clicked(self, point, button):
        """ Draw cone on the clicked point

        Input: point: point where the user has clicked on the canvas

        Output: none
        """
        # Checked again here, not just in callback(): the map tool stays
        # active, so a session that expired (or was signed out) in between
        # would otherwise open a viewer that cannot authenticate.
        if not self.require_authentication():
            return

        if not self.streetsmart.panorama_viewer_visible:
            self.streetsmart.show_viewer()

        self.__send_point_to_viewer(point)

        # Only when a viewer is actually running: show_viewer() returns
        # without one when the browser engine is unavailable.
        self.streetsmart.buttonstate.viewer_open = (
            self.streetsmart.panorama_viewer_visible)
