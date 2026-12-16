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

'''
Measure Module
'''
import json

# pylint: disable=import-error, wrong-import-position
from qgis.core import (   # noqa: E402, F401
                       QgsCoordinateTransform,
                       QgsFields,
                       QgsGeometry,
                       Qgis)
from qgis.core import (QgsFeature,  # noqa: E402, F401
                       QgsWkbTypes,
                       QgsMapLayer)
from qgis.PyQt.QtWidgets import QMessageBox, QCheckBox  # noqa: E402
# pylint: enable= wrong-import-position
try:
    from .logger import Logger
    from .settings import Settings
except ImportError:
    # Absolute-import fallback is for standalone use only
    # (viewer subprocess, sphinx). Inside the QGIS package it
    # would fail with a misleading 'No module named ...' that
    # masks the real missing module -- re-raise the original.
    if __package__:
        raise
    from logger import Logger
    from settings import Settings

logger = Logger(__name__).get()  # pylint: disable=invalid-name


class CreateMeasurement():
    '''
    Class for Create Measure Command
    '''
    def __init__(self, iface):
        '''
        Constructor
        '''
        self.iface = iface
        # Debounced so drawing several mismatched measurements in a row
        # doesn't stack the message bar; re-armed the next time a
        # measurement actually saves.
        self._geometry_mismatch_warned = False

    def _get_active_layer(self) -> QgsMapLayer:
        ''' Get active layer '''
        logger.debug("Active layer: %s", self.iface.activeLayer())
        logger.debug("Active layer name: %s", self.iface.activeLayer().name())
        return self.iface.activeLayer()

    @staticmethod
    def _create_new_feature(vectorlayer):
        ''' Create an empty Feature '''
        return QgsFeature(vectorlayer.fields())

    @staticmethod
    def _save_feature_with_undo(vectorlayer, feature):
        ''' Save Feature with undo '''
        vectorlayer.beginEditCommand("Create Feature")
        if not vectorlayer.addFeature(feature):
            logger.debug("addFeature failed; edit command destroyed")
            vectorlayer.destroyEditCommand()
        else:
            vectorlayer.endEditCommand()

    @staticmethod
    def _update_featuregeometry_with_undo(vectorlayer, fid, geometry):
        ''' Update Feature with undo '''
        vectorlayer.beginEditCommand("Update Measurement")
        logger.debug("change geometry for feature %s", fid)
        if not vectorlayer.changeGeometry(fid, geometry,
                                          skipDefaultValue=False):
            logger.debug("changeGeometry failed; edit command destroyed")
            vectorlayer.destroyEditCommand()
        else:
            vectorlayer.endEditCommand()

    def _refresh(self, layer):
        ''' Refresh layer '''
        if self.iface.mapCanvas().isCachingEnabled():
            layer.triggerRepaint()
        else:
            self.iface.mapCanvas().refresh()

    def _create_feature_with_geometry(self, active_layer, geometry):
        ''' Create a feature for the given layer with the given geometry '''
        feature = self._create_new_feature(active_layer)
        feature.setGeometry(geometry)

        return feature

    @staticmethod
    def _adapt_geometry_to_layer(layer, geometry):
        ''' Returns (geometry in the layer's type, True if Z was dropped).

        Street Smart always measures in 3D. A layer without a Z dimension
        accepts such a geometry into the edit buffer and then refuses it on
        commit ("Could not commit changes to layer ..."), so the height is
        dropped for 2D layers and kept for layers that have Z. A single
        geometry is promoted for a multi type layer for the same reason.
        '''
        layer_type = layer.wkbType()
        adapted = QgsGeometry(geometry)
        z_dropped = False

        if (QgsWkbTypes.hasZ(adapted.wkbType())
                and not QgsWkbTypes.hasZ(layer_type)):
            # Via get(), not QgsGeometry.dropZValue(): that shortcut exists in
            # QGIS 3 but was removed in QGIS 4, where dropZValue() lives on
            # the underlying QgsAbstractGeometry only. get() is present in
            # both and detaches, so the caller's geometry is untouched.
            adapted.get().dropZValue()
            z_dropped = True
            logger.info("Layer %s has no Z dimension: the measured height is "
                        "not stored", layer.name())

        if (QgsWkbTypes.isMultiType(layer_type)
                and not QgsWkbTypes.isMultiType(adapted.wkbType())):
            adapted.convertToMultiType()

        return adapted, z_dropped

    def _warn_z_dropped(self, layer):
        ''' Tells the user once that the measured height was not stored.

        Dismissable for good: someone digitising into a 2D layer would
        otherwise meet this on every single measurement.
        '''
        settings = Settings.getInstance()
        if settings.settings[Settings.SUPPRESS_Z_WARNING].value:
            return

        box = QMessageBox(self.iface.mainWindow() if self.iface else None)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Street Smart")
        box.setText("The measured height was not stored.")
        box.setInformativeText(
            "Layer '{}' has no Z dimension, so only the x and y coordinates "
            "of this measurement were saved. Use a layer with Z to keep the "
            "height.".format(layer.name()))
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        checkbox = QCheckBox("Do not show this again")
        box.setCheckBox(checkbox)
        box.exec()

        if checkbox.isChecked():
            settings.update_setting(Settings.SUPPRESS_Z_WARNING, True)
            settings.save()

    def update_feature(self, feature, new_geometry):
        ''' Change the geometry of an existing feature '''
        active_layer = self._get_active_layer()
        new_geometry, z_dropped = self._adapt_geometry_to_layer(active_layer,
                                                                new_geometry)
        self._update_featuregeometry_with_undo(active_layer, feature.id(),
                                               new_geometry)
        if z_dropped:
            self._warn_z_dropped(active_layer)
        self._refresh(active_layer)

    @staticmethod
    def _length_3d(geometry):
        ''' Returns the length of a line geometry, taking Z into account.

        QgsGeometry.length() is planar. The viewer's Height tool returns a
        perfectly vertical line - both vertices share x and y - so its planar
        length is exactly 0 and it would be discarded as degenerate.
        '''
        vertices = list(geometry.vertices())
        return sum(vertices[i].distance3D(vertices[i + 1])
                   for i in range(len(vertices) - 1))

    @staticmethod
    def __geometry_is_valid_for_current_layer(feature_geometry,
                                              layer_geometry_type):
        ''' Returns true if geometry types correspond and the geometry
        is valid.
        '''

        if not feature_geometry:
            logger.debug("No geometry")
            return False

        if feature_geometry.type() == layer_geometry_type:
            if layer_geometry_type == 0:  # POINT
                return True
            if layer_geometry_type == 1:  # POLYLINE
                length = feature_geometry.length()
                if length <= 0:
                    # A Height measurement is vertical: no planar length,
                    # but a valid 3D line.
                    length = CreateMeasurement._length_3d(feature_geometry)
                return length > 0
            if layer_geometry_type == 2:  # POLYGON
                return feature_geometry.area() > 0

        logger.debug("Geometry type %s does not match layer geometry type %s",
                     feature_geometry.type(), layer_geometry_type)
        return False

    def create_feature(self, geometry):
        ''' Create a feature with the given geometry '''
        logger.debug("Start Create Feature")
        active_layer = self._get_active_layer()
        layer_geometry_type = active_layer.geometryType()

        if not self.__geometry_is_valid_for_current_layer(geometry,
                                                          layer_geometry_type):
            logger.debug("No valid geometry for the selected layer")
            # Only warn when the shape drawn so far could never become the
            # layer's type (e.g. a polygon over a point/line layer). A
            # *lower*-dimensional shape than the layer -- a bare point, or a
            # two-vertex line -- is a polygon or line still being drawn: the
            # viewer reports each in-progress vertex using whatever GeoJSON
            # type currently fits it (Point, then LineString, then finally
            # Polygon once closed), so that is normal, not a mismatch.
            if geometry and geometry.type() > layer_geometry_type:
                self._warn_geometry_mismatch(active_layer, layer_geometry_type)
            return None
        self._geometry_mismatch_warned = False

        geometry, z_dropped = self._adapt_geometry_to_layer(active_layer,
                                                            geometry)

        feature = self._create_feature_with_geometry(active_layer, geometry)
        self._save_feature_with_undo(active_layer, feature)
        self._refresh(active_layer)
        if z_dropped:
            self._warn_z_dropped(active_layer)

        return feature

    def _warn_geometry_mismatch(self, layer, layer_geometry_type):
        ''' Tells the user once that a measurement was not saved because it
        does not match the active layer's geometry type.

        Debounced like _warn_z_dropped: drawing repeatedly against the wrong
        layer would otherwise stack a message bar entry per attempt.
        '''
        if self._geometry_mismatch_warned or not self.iface:
            return
        self._geometry_mismatch_warned = True
        type_name = QgsWkbTypes.geometryDisplayString(layer_geometry_type)
        self.iface.messageBar().pushMessage(
            "Street Smart",
            "Measurement not saved: it does not match layer '{}' ({} "
            "expected). Select a matching layer, or start a new "
            "measurement of the right type.".format(layer.name(), type_name),
            level=Qgis.Warning, duration=8)


class GeometryParser():
    ''' Geometry methods '''
    def create_geometry_from_array(self, geometry_type, geometry_array):
        ''' Create a geometry from the WKT '''

        wkt = self.create_wkt(geometry_type, geometry_array)
        geometry = QgsGeometry.fromWkt(wkt)
        return geometry

    @staticmethod
    def create_point_as_string(coordinate):
        ''' rt '''
        return " ".join(map(str, coordinate))

    def create_point_as_wkt(self, coordinate):
        ''' rt '''
        # pylint: disable=invalid-name
        p = self.create_point_as_string(coordinate)
        return "POINT ({})".format(p)

    def create_linestring_as_string(self, coordinates):
        ''' xxx '''
        point_list = [self.create_point_as_string(c) for c in coordinates]
        return "({})".format(",".join(point_list))

    def create_linestring_as_wkt(self, coordinates):
        ''' xxx '''
        return "LINESTRING {}".format(
            self.create_linestring_as_string(coordinates))

    def create_polygon_as_wkt(self, coordinates):
        ''' cc '''
        linestrings = [self.create_linestring_as_string(line)
                       for line in coordinates]
        return "POLYGON ({})".format(",".join(linestrings))

    def create_wkt(self, geometry_type, point_collection):
        ''' x '''
        if point_collection is None:
            return None

        geometry_type = geometry_type.upper()
        if geometry_type == 'POINT':
            return self.create_point_as_wkt(point_collection)

        if geometry_type == 'LINESTRING':
            return self.create_linestring_as_wkt(point_collection)

        if geometry_type == 'POLYGON':
            return self.create_polygon_as_wkt(point_collection)

        logger.error("%s is an invalid geometrytype", geometry_type)
        return None


class MeasureHandler():  # pylint: disable=too-few-public-methods
    ''' Class handling the Measurements '''
    def __init__(self, iface, to_crs):
        self.__current_measurement_id = None
        self.__current_geometry = None
        self.__iface = iface
        self.__create_feature = CreateMeasurement(self.__iface)
        self.__feature = None

    def handle(self, measure):
        '''Handles a change in viewer measurement.'''
        logger.debug("Handle measure: %s", measure)
        try:
            measure = json.loads(measure)
        except json.JSONDecodeError:
            logger.exception("Error loading measurement json")
            return

        measure_feature = measure['features'][0]
        id_measurement = measure_feature['properties']['id']
        geometry_type_measurement = measure_feature['geometry']['type']
        geometry_measurement = measure_feature['geometry']['coordinates']
        geometry_parser = GeometryParser()
        current_geometry = geometry_parser.create_geometry_from_array(
            geometry_type_measurement, geometry_measurement)
        if self.__current_measurement_id == id_measurement:
            logger.debug("Same measurement id %s -> update feature",
                         id_measurement)
            self.__create_feature.update_feature(self.__feature,
                                                 current_geometry)
        else:
            logger.debug("New measurement id %s -> create feature",
                         id_measurement)
            self.__feature = self.__create_feature.create_feature(
                current_geometry)
            if self.__feature is None:
                return

        self.__current_measurement_id = id_measurement
        self.__current_geometry = current_geometry

    @property
    def current_measurement_id(self):
        ''' Current Measurement ID '''
        return self.__current_measurement_id

    @property
    def current_geometry(self):
        ''' Returns current geometry '''
        return self.__current_geometry
