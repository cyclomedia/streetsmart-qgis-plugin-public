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

""" Module for Add Overlay Command """

# pylint: disable=wrong-import-position
import logging
import json
from qgis.PyQt.QtWidgets import QMessageBox

from qgis.PyQt.QtXml import (QDomDocument)  # noqa pylint: disable=no-name-in-module
from qgis.core import (QgsFeatureRequest,  # noqa pylint: disable=import-error
                       QgsJsonExporter,
                       QgsPointXY,
                       QgsProject,
                       QgsRectangle,
                       QgsVectorLayer,
                       QgsCircle,
                       )

from ..logger import Logger  # noqa
from ..logger import log  # noqa
from ..settings import Settings  # noqa
from ..sld import create_sld_description  # noqa
from ..street_smart import AbstractCommand, resource_icon  # noqa
from ..geometry_utils import (transform_point,
                              transform_json_feature_collection,
                              simplify_json_feature_collection)
from ..utils import (convert_distance)
#from qgis.core import QgsMessageLog
logger = Logger(__name__).get()


def remove_newline(message: str) -> str:
    """ Remove newline from a string """
    return "".join([l.strip() for l in message.splitlines()])


def _loop_toc(scale):
    """
    Loop over all layers in the table of contents to find visible layers
    """
    cyclo_layer_name = Settings.getInstance().getRecordingLayerName()
    root_toc = QgsProject.instance().layerTreeRoot()
    checked_layers = root_toc.checkedLayers()
    visible_layers = [layer for layer in checked_layers
                      if layer.isInScaleRange(scale)
                      and not cyclo_layer_name.lower() in layer.name().lower()
                      and isinstance(layer, QgsVectorLayer)]

    return visible_layers


def _get_sld_for_layer(layer: QgsVectorLayer) -> str:
    """ Get SLD for symbology layer """
    temp_doc = QDomDocument()
    element = temp_doc.createElement("sld")
    error = ""
    if layer.writeSld(element, temp_doc, error, {}):
        temp_doc.appendChild(element)

    if not error:
        return create_sld_description(temp_doc)

    logger.error("Error fetching SLD for layer %s. Error: %s",
                 layer.name(), error)
    return ''


class ExplodeGeometryCollection:
    """Explodes a feature with a multi-part geometry into several simple
    features.

    Pure GeoJSON structure manipulation. This used shapely (shape() +
    iterating .geoms + mapping()) for the same splits, but shapely is a
    module-level hard dependency not every QGIS ships -- the Flathub
    flatpak does not -- and GeoJSON already encodes the part boundaries.
    """

    # Multi-type -> the member type each part becomes.
    _MULTI_TYPES = {
        "MultiPoint": "Point",
        "MultiLineString": "LineString",
        "MultiPolygon": "Polygon",
    }

    @classmethod
    def _split_geometry(cls, geometry):
        """Returns the list of simple-geometry dicts inside `geometry`.

        A simple geometry comes back as a single-item list. Mirrors
        shapely's .geoms iteration: exactly one level deep, so a
        GeometryCollection member that is itself a Multi* stays intact.
        """
        gtype = geometry.get("type")
        if gtype == "GeometryCollection":
            return list(geometry.get("geometries", []))
        if gtype in cls._MULTI_TYPES:
            return [{"type": cls._MULTI_TYPES[gtype], "coordinates": part}
                    for part in geometry.get("coordinates", [])]
        return [geometry]

    def explode_feature(self, feature_as_json: str):
        """Create a list of features each with the original attributes and a
        simple geometry"""
        feature = json.loads(feature_as_json)
        parts = self._split_geometry(feature["geometry"])

        exploded_features = []
        for simple_geometry in parts:
            new_feature = json.loads(feature_as_json)
            new_feature["geometry"] = simple_geometry
            exploded_features.append(new_feature)
        return exploded_features


    def explode_feature_collection(self,
                                   featurecollection_as_json: str) -> str:
        """Creates a list of features each with the attributes of the original
        feature and with a simple geometry

        :param featurecollection_as_json: FeatureCollection as GeoJSON string

        :returns: Another FeatureCollection as GeoJSON string
        """
        featurecollection = json.loads(featurecollection_as_json)
        exploded_features = []
        for feature in featurecollection["features"]:
            features = self.explode_feature(json.dumps(feature))
            exploded_features.extend(features)
        exploded_feature_collection = {}
        exploded_feature_collection["type"] = "FeatureCollection"
        exploded_feature_collection["features"] = exploded_features
        return json.dumps(exploded_feature_collection)


def _transform_coordinates(json_features: str, from_srs_id, to_srs_id):
    """Transform the coordinates for the features"""
    if json_features is None:
        return None
    if from_srs_id is None or to_srs_id is None:
        return json_features

    json_features = json.loads(json_features)
    json_features = transform_json_feature_collection(json_features,
                                                      from_srs_id, to_srs_id)
    return json.dumps(json_features)


def _simplify_featuregeometry(json_features: str, tolerance):
    """Transform the coordinates for the features"""
    if json_features is None:
        return None
    json_features = json.loads(json_features)
    json_features = simplify_json_feature_collection(json_features,
                                                     tolerance)
    return json.dumps(json_features)


def _get_features_as_json(layer: QgsVectorLayer,
                          point: QgsPointXY,
                          width: int) -> str:
    """Returns a GeoJSON string for all features in the layer around a point

    A feature will be duplicated if the original feature has a collection as
    geometry (e.g., multipoint, multiline,...). The geometry for each duplicated
    feature is a simple geometry from the collection.

    :param layer: QgsVectorLayer for which the features will be returned
    :param point: QgsPointXY around where the features will be searched for
    :param width: Width of the bounding box in which features will be searched for

    :returns: a GeoJSON featurecollection string if features are found,
        otherwise None
    """
    json_features = _get_all_layer_features_as_json(layer, point, width)
    if _has_features(json_features):
        exp = ExplodeGeometryCollection()
        exploded_json_features = exp.explode_feature_collection(json_features)
        return exploded_json_features

    return ""


def _get_all_layer_features_as_json(layer: QgsVectorLayer,
                                    point: QgsPointXY,
                                    width: int) -> str:
    """Returns a GeoJSON string for all features in the layer around a point

    A feature will be duplicated if the original feature has a collection as
    geometry (e.g., multipoint, multiline,...). The geometry for each duplicated
    feature is a simple geometry from the collection.

    :param layer: QgsVectorLayer for which the features will be returned
    :param point: QgsPointXY around where the features will be searched for
    :param width: Width of the bounding box in which features will be searched for

    :returns: a GeoJSON featurecollection string if features are found,
        otherwise None
    """
    rectangle = QgsRectangle.fromCenterAndSize(point, width, width)
    #cirlce = QgsCircle.fromCenterDiameter(point, width)

    _feature_iterator = layer.getFeatures(QgsFeatureRequest(rectangle))

    json_exporter = QgsJsonExporter()
    json_features = json_exporter.exportFeatures(_feature_iterator)

    return json_features


def _has_features(json_featurecollection: str) -> bool:
    """Returns True if the featurecollection has features

    :param json_featurecollection: FeatureCollection GeoJSON string

    :returns: True if the featurecollection contains features; otherwise, False
    """
    featurecollection = json.loads(json_featurecollection)

    return len(featurecollection["features"]) > 0


class AddOverlayCommand(AbstractCommand):
    """
    Class for Add Overlay Command
    """
    def __init__(self, iface, streetsmart):
        """
        Constructor
        """
        super().__init__(iface, streetsmart)
        super().set_disabled()
        self.is_checked = False
        self.streetsmart.buttonstate.panorama_viewer_opened.connect(
            self.set_enabled)
        self.streetsmart.buttonstate.panorama_viewer_closed.connect(
            self.on_panorama_viewer_closed)
        self.streetsmart.buttonstate.cone_moved.connect(self.on_cone_moved)

    @log(logging.DEBUG)
    def on_panorama_viewer_closed(self):
        """ Called when panorama viewer is closed - uncheck toggle and disable button """
        # Uncheck the toggle if it was checked
        if self.is_checked:
            self.is_checked = False
            action = self.action
            if action:
                action.setChecked(False)
        # Disable the button
        self.set_disabled()

    @log(logging.DEBUG)
    def on_cone_moved(self):
        """ Resends the overlays when the cone is moved """
        if self.is_checked:
            self.sendMessageToRemoveOverlay()
            self.__send_overlay()

    @staticmethod
    def icon_path():
        """
        Path for the icon
        """
        return resource_icon('street_smart_add_overlay.svg')

    def text(self):
        """
        Text for the command to show
        """
        return super().tr("Add Overlay layers to Panorama Viewer")

    def parent(self):
        """
        Parent
        """
        return self.iface.mainWindow()

    @log(logging.DEBUG)
    def __send_overlay(self):
        """ Creates json for the features on all visible layers"""
        try:

            if not self.is_checked:
                self.sendMessageToRemoveOverlay()
                return

            search_radius = Settings.getInstance().get_overlay_search_radius()
            cone = self.streetsmart.buttonstate.previous_cone

            # Cone can be None if panorama view has no valid recordings
            if not cone or not cone.cone:
                return

            cone_point = cone.cone.getPoint(0)
            cone_srs = cone.srs
            for visible_layer in _loop_toc(self.iface.mapCanvas().scale()):
                layer_srs = visible_layer.sourceCrs()
                layer_srs_id = layer_srs.authid()
                layer_map_units = layer_srs.mapUnits()
                transformed_cone_point = transform_point(cone_point, cone_srs,
                                                        layer_srs_id)
                transformed_search_radius = convert_distance(search_radius, 0,
                                                            layer_map_units)
                json_features = _get_features_as_json(visible_layer,
                                                    transformed_cone_point,
                                                    transformed_search_radius)
                #QgsMessageLog.logMessage(str(transformed_cone_point), "transformed_cone_point")
                #QgsMessageLog.logMessage(str(transformed_search_radius), "transformed_search_radius")
                if json_features:
                    json_features = _transform_coordinates(json_features,
                                                        layer_srs_id,
                                                        cone_srs.authid())
                    # 0.01 seems a good value.
                    # Shapely is a 2D library, simplify does not work on a 3D object.
                    # Remove simplify entirely
                    # tolerance = convert_distance(0.01, 0, layer_map_units)
                    # json_features = _simplify_featuregeometry(json_features,
                    #                                           tolerance)

                    sld_text = _get_sld_for_layer(visible_layer)
                    if sld_text is None:
                        sld_text = ''

                    self.sendMessageToAddOverlay(json_features,
                                                visible_layer.name(),
                                                cone_srs.authid(), sld_text,
                                                'FF0000')
        except Exception as error:  # pylint: disable=broad-except
            logger.exception("Adding the overlay failed")
            QMessageBox.warning(
                None, "Street Smart",
                "Could not add the overlay to the viewer:\n{}".format(error))

    def __set_action_state(self):
        """ Toggles the state of the action """
        action = self.action
        if action:
            action.setCheckable(True)
            action.setChecked(not self.is_checked)
            self.is_checked = not self.is_checked

    def callback(self):
        """ Code to execute when command is clicked

        Previous_cone must be set.
        """
        visible_layer = _loop_toc(self.iface.mapCanvas().scale())
        cone = self.streetsmart.buttonstate.previous_cone

        # Check if panorama viewer is started
        if cone is None or cone.cone is None:
            QMessageBox.information(
                None,
                "Panorama Viewer Not Started",
                "Please start the Panorama Viewer first by clicking on a point in the map."
            )
            return

        # Check if there are visible vector layers
        if len(visible_layer) <= 0:
            QMessageBox.information(
                None,
                "No Vector Layers",
                "There are no visible vector layers to add to the panorama viewer.\n\n"
                "Please make sure you have vector layers visible in the Layers panel."
            )
            return

        # All checks passed - toggle the overlay state
        self.__set_action_state()
        self.__send_overlay()

    def sendMessageToRemoveOverlay(self):
        """ Send remove overlay to viewer
        """
        msg = ("removeoverlay")
        self.streetsmart.sendToViewer(msg)

    def sendMessageToAddOverlay(self, json_features: str, layer_name: str,
                                srs: str, sld_text: str, color: str):
        """
        Send overlay message to Panorama Viewer

        One JSON object per message. The fields used to be joined with "/",
        with every "/" in the data turned into "__" and back again: any "__"
        already in an attribute or style came out as "/", and a layer name
        containing "/" broke the message altogether. json.dumps escapes
        newlines, so the message stays on one line.
        """
        payload = {
            "geojson": remove_newline(json_features),
            "name": layer_name,
            "srs": srs,
            "sld": remove_newline(sld_text),
            "color": color,
        }
        self.streetsmart.sendToViewer("overlay|" + json.dumps(payload) + '\n')
