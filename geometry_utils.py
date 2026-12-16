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

"""Some functions"""
import logging

# Optional: only feature simplification needs it, and not every QGIS ships
# it (the Flathub flatpak does not). Without it overlays are sent
# unsimplified -- more vertices over the wire, no functional difference.
try:
    from shapely.geometry import (shape, mapping)
except ImportError:
    shape = mapping = None
from qgis.core import (  # pylint: disable=import-error
    QgsProject, QgsCoordinateTransform, QgsCoordinateReferenceSystem)
from .logger import (Logger, log)

logger = Logger(__name__).get()


def _get_transformer(from_srs, to_srs):
    """Returns coordinate transformer for the srs's"""
    if isinstance(from_srs, str):
        from_srs = QgsCoordinateReferenceSystem(from_srs)
    if isinstance(to_srs, str):
        to_srs = QgsCoordinateReferenceSystem(to_srs)
    project = QgsProject.instance()
    transform = QgsCoordinateTransform(from_srs, to_srs, project)
    return transform


def transform_coordinate(x, y, from_srs, to_srs):
    """Transform coordinate to crs"""
    transform = _get_transformer(from_srs, to_srs)
    transformed = transform.transform(x, y)
    return transformed


def transform_point(point, from_srs, to_srs):
    """Transform point to crs"""
    transform = _get_transformer(from_srs, to_srs)
    transformed = transform.transform(point)
    return transformed


def _transform_json_coordinate(coordinate, from_srs, to_srs):
    """Transforms a single coordinate"""
    point = transform_coordinate(coordinate[0], coordinate[1], from_srs, to_srs)
    return [point.x(), point.y()]


def _transform_json_coordinates(coordinates, from_srs, to_srs):
    """Transforms a list of coordinates"""
    if (isinstance(coordinates, list) and coordinates[0] and not
            isinstance(coordinates[0], list)):
        # coordinates is a coordinate
        return _transform_json_coordinate(coordinates, from_srs, to_srs)

    return [_transform_json_coordinates(sub_coordinates, from_srs, to_srs)
            for sub_coordinates in coordinates]


def _transform_json_geometry(feature, from_srs, to_srs):
    """Transform the geometry"""
    coords = feature['geometry']['coordinates']
    geom = _transform_json_coordinates(coords, from_srs, to_srs)
    feature['geometry']['coordinates'] = geom


def _transform_json_bbox(feature, from_srs, to_srs):
    """Transform the bounding box"""
    coords = feature['bbox']
    lower = _transform_json_coordinates(coords[:2], from_srs, to_srs)
    upper = _transform_json_coordinates(coords[2:], from_srs, to_srs)
    feature['bbox'] = lower + upper


def _transform_json_feature(feature, from_srs, to_srs):
    """Transforms a feature"""
    _transform_json_geometry(feature, from_srs, to_srs)
    _transform_json_bbox(feature, from_srs, to_srs)
    return feature


def transform_json_feature_collection(fc, from_srs, to_srs):
    """Transforms a featurecollection"""
    if isinstance(from_srs, str):
        from_srs = QgsCoordinateReferenceSystem(from_srs)
    if isinstance(to_srs, str):
        to_srs = QgsCoordinateReferenceSystem(to_srs)

    if not from_srs.isValid() or not to_srs.isValid():
        return fc

    if from_srs.authid() == to_srs.authid():
        return fc

    features = [_transform_json_feature(feature, from_srs, to_srs)
                for feature in fc['features']]
    fc['features'] = features
    return fc


def _simplify_feature(feature, tolerance):
    """Transforms a feature"""
    if shape is None:
        return feature
    geom = feature['geometry']
    geom = shape(geom)
    simplified_geom = geom.simplify(tolerance, preserve_topology=False)
    feature['geometry'] = mapping(simplified_geom)
    return feature


def simplify_json_feature_collection(fc, tolerance):
    """Transforms a featurecollection"""
    if tolerance and shape is None:
        logging.getLogger(__name__).info(
            "shapely not available; sending overlays unsimplified")
    if tolerance:
        features = [_simplify_feature(feature, tolerance)
                    for feature in fc['features']]
        fc['features'] = features

    return fc


