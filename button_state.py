# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2019-2026 Merkator B.V. <info@merkator.com>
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

"""Tracks the plugin state that decides which toolbar buttons work.

Split out of street_smart.py in 4.2; street_smart re-exports it.
"""
import logging
import typing

from qgis.PyQt.QtCore import QObject, pyqtSignal  # pylint: disable=import-error
from qgis.core import QgsProject  # pylint: disable=import-error

try:
    from .settings import Settings
    from .utils import convert_meters_to_mapunits
except ImportError:
    # Absolute-import fallback is for standalone use only (sphinx).
    # Inside the QGIS package it would mask the real error.
    if __package__:
        raise
    from settings import Settings
    from utils import convert_meters_to_mapunits

logger = logging.getLogger(__name__)


class StreetSmart_Cone(typing.NamedTuple):
    """A streetsmart cone"""
    cone: typing.Any
    srs: str


class ButtonStateSubject(QObject):
    """Sends signals whenever the state of the plugin is changed.

    Keeps track of the state of the plugin."""
    panorama_viewer_opened = pyqtSignal()
    panorama_viewer_closed = pyqtSignal()
    atlas_wfs_added = pyqtSignal()
    atlas_wfs_removed = pyqtSignal()
    new_project_created = pyqtSignal()
    project_read = pyqtSignal()
    map_canvas_refreshed = pyqtSignal()
    map_scale_changed = pyqtSignal()
    cone_moved = pyqtSignal()
    panorama_viewer_server_port_set = pyqtSignal()

    def __init__(self, iface, streetsmart):
        """Constructor

        :params iface: Interface with QGIS
        :type iface: QgsInterface
        """
        super().__init__()
        self.__viewer_open = False
        self.__wfs_added = False
        self.__previous_cone: typing.Optional[StreetSmart_Cone] = None
        self.iface = iface
        self.__panorama_viewer_server_port = 0
        self.__streetsmart = streetsmart

        # Wire up the signals. Kept as (signal, slot) pairs so unload() can
        # disconnect exactly these again: a plugin reload otherwise leaves the
        # old instance's slots attached to QGIS.
        map_canvas = iface.mapCanvas()
        project = QgsProject.instance()
        self.__connections = [
            (iface.newProjectCreated, self.on_project_created),
            (iface.projectRead, self.on_project_read),
            (map_canvas.mapCanvasRefreshed, self.on_map_canvas_refreshed),
            (map_canvas.scaleChanged, self.on_map_scale_changed),
            (project.layerWillBeRemoved, self.on_layer_will_be_removed),
            (project.layersAdded, self.on_layers_added),
        ]
        for signal_, slot in self.__connections:
            signal_.connect(slot)

        # QGIS version compatibility is enforced by metadata.txt
        # (qgisMinimumVersion=4.0); no runtime check needed.
        #
        # The cefpython3 install / OpenSSL-DLL-copy block that used to live here
        # was removed with the CEF engine. Note it was also mis-indented at class
        # body level, so it ran at import time rather than in __init__.






    









    

    @property
    def panorama_viewer_server_port(self):
        """Returns the port the panorama viewer is listening to."""
        return self.__panorama_viewer_server_port

    @panorama_viewer_server_port.setter
    def panorama_viewer_server_port(self, value):
        logger.debug("Set state port to %s", value)
        self.__panorama_viewer_server_port = value
        if value != 0:
            self.panorama_viewer_server_port_set.emit()

    @property
    def previous_cone(self):
        """ Returns the cone which is currently shown on the mapCanvas """
        return self.__previous_cone

    @staticmethod
    def get_rubberband_points(cone):
        """ Returns the points of the given rubberband """
        if cone:
            return [cone.getPoint(0, i) for i in range(cone.numberOfVertices())]

        return []

    def disconnect_signals(self):
        """Detaches every QGIS signal connected in the constructor."""
        for signal_, slot in self.__connections:
            try:
                signal_.disconnect(slot)
            except (TypeError, RuntimeError):
                pass  # already disconnected, or the sender is gone
        self.__connections = []

    def on_layer_will_be_removed(self, layer_id):
        """Handles the layer removed signal"""
        project = QgsProject.instance()
        layer = project.mapLayer(layer_id)
        default_layer_name = Settings.getInstance().getRecordingLayerName()
        if (layer
                and layer.name() == default_layer_name):
            # Only when it was the last recording layer: a second copy in
            # the project still lets the user pick a panorama.
            remaining = [other for other in project.mapLayers().values()
                         if other.id() != layer_id
                         and other.name() == default_layer_name]
            if remaining:
                return
            self.__streetsmart.hide_viewer()
            self.atlas_added = False

    def on_layers_added(self, layers):
        """Enables picking a panorama once a recording layer is present.

        Covers every way the layer can arrive -- the toolbar action, a
        layer definition file, drag and drop, or copy/paste from another
        project -- not only the plugin's own "Add Atlas Recording WFS".
        """
        default_layer_name = Settings.getInstance().getRecordingLayerName()
        if not self.__wfs_added and any(
                layer.name() == default_layer_name for layer in layers):
            self.atlas_added = True

    def __has_cone_moved(self, previous_cone, cone):
        """Returns True if the cone has moved."""
        previous_points = self.get_rubberband_points(previous_cone)
        current_points = self.get_rubberband_points(cone)

        for point in current_points:
            for prev_point in previous_points:
                # Compare points, if one point is in an area 1 meters then the
                # cone is not moved.
                epsilon = convert_meters_to_mapunits(1, self.iface.mapCanvas())
                if point.compare(prev_point, epsilon=epsilon):
                    return False

        return True

    def raise_if_cone_moved(self, previous_cone, cone):
        """ Emit signal if the cone has moved

        The cone has move if all three points are different
        """
        if self.__has_cone_moved(previous_cone, cone):
            self.cone_moved.emit()

    @previous_cone.setter
    def previous_cone(self, cone):
        if not self.__previous_cone:
            prev_cone = None
        else:
            prev_cone = self.__previous_cone.cone
        self.__previous_cone = cone
        self.raise_if_cone_moved(prev_cone, cone.cone)

    def set_cone_srs(self, srs: str):
        """Set spatial reference for cone"""
        self.__previous_cone.srs = srs

    @property
    def viewer_open(self):
        """ Returns true if the panorama viewer is visible """
        return self.__viewer_open

    @viewer_open.setter
    def viewer_open(self, value):
        logger.debug("Set viewer open: %s", value)
        if value == self.__viewer_open:
            return

        if value:
            self.panorama_viewer_opened.emit()
        else:
            self.panorama_viewer_closed.emit()

        self.__viewer_open = value

    @property
    def atlas_added(self):
        """ Returns true if the Atlas WFS is added to the current project """
        return self.__wfs_added

    @atlas_added.setter
    def atlas_added(self, value):
        if value:
            self.atlas_wfs_added.emit()
        else:
            self.atlas_wfs_removed.emit()

        self.__wfs_added = value

    def on_project_created(self):
        """ Executes when a new project is created """
        self.__streetsmart.hide_viewer()
        self.viewer_open = False
        self.new_project_created.emit()

    @staticmethod
    def __get_legend_layer_names():
        """Returns a list with layer names"""
        layers = QgsProject.instance().mapLayers().values()
        return [l.name() for l in layers]

    def project_contains_atlas_layer(self):
        """Returns if the current project has the atlas layer in its legend."""
        layer_names = self.__get_legend_layer_names()
        return Settings.getInstance().getRecordingLayerName() in layer_names

    def on_project_read(self):
        """ Executes when an existing project is read """
        self.__streetsmart.hide_viewer()
        # stop_panorama_viewer_if_necessary()
        if not self.project_contains_atlas_layer():
            self.viewer_open = False
            self.atlas_added = False
        else:
            self.atlas_added = True

        # Projects saved by older versions in username/password mode carry
        # the password inside the recording layer's source; take it out.
        self.__streetsmart.secure_recording_layers()

        # Loading a project constructs its WFS providers before this signal.
        # If the saved OAuth access token had expired while QGIS was closed,
        # that one-shot capabilities request failed. Refresh now (normally a
        # no-op because initGui already did it) and rebuild only an invalid
        # recording provider so the project repairs itself automatically.
        self.__streetsmart.refresh_oauth_session()

        self.project_read.emit()

    def on_map_canvas_refreshed(self):
        """ Executes when the mapCanvas is refreshed """
        self.map_canvas_refreshed.emit()

    def on_map_scale_changed(self):
        """ Executes when the mapScale is changed """
        self.map_scale_changed.emit()
