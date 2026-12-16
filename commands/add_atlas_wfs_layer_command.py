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

""" Add Atlas WFS layer to QGIS Project """
import logging
from qgis.core import (QgsProject,  # pylint: disable=import-error
                       QgsVectorLayer, QgsDataSourceUri,QgsVectorFileWriter, QgsApplication,QgsMessageLog)
from qgis.PyQt.QtGui import QColor  # pylint: disable=import-error
import os
from ..logger import Logger
from ..logger import log
from ..settings import Settings
from ..street_smart import AbstractCommand, resource_icon
from .. import oauth

RECORDING_LAYER_NAME = Settings.getInstance().getRecordingLayerName()

# Cyclomedia recording green. QGIS assigns a random colour to each new vector
# layer, so without this the recording dots come out a different colour every
# time the layer is added.
RECORDING_SYMBOL_COLOR = "#B1CA6E"


@log(logging.DEBUG)
def apply_authentication(ds_uri):
    """Prepares a WFS data source URI for the current Cyclomedia credentials.

    **No credentials go on the URI**, in either mode. The URI is what QGIS
    saves in the project file, so a username/password put there (as before
    4.2) ended up in plain text in every saved project, readable by anyone
    the project was shared with. Instead the network preprocessor in oauth.py
    adds them per request, only for the recording service: a bearer token
    with OAuth, HTTP Basic with username/password. (The WFS URI cannot carry
    a bearer token anyway -- QgsWFSDataSourceURI reads authcfg, username and
    password and nothing else.) A changed password or refreshed token then
    needs no layer surgery either.
    """
    # Refresh the thread-safe cache immediately before QGIS starts the
    # provider. This also covers credentials or a recording URL edited in the
    # current settings session.
    oauth.cache_network_session()
    # Layers built by older versions carry these; removed so the provider
    # uses the preprocessor's credentials and the project stops storing them.
    ds_uri.removeParam("username")
    ds_uri.removeParam("password")


def has_stored_credentials(layer):
    """True if a layer's data source still contains a username/password."""
    ds_uri = QgsDataSourceUri(layer.source())
    return bool(ds_uri.param("username") or ds_uri.param("password")
                or ds_uri.username() or ds_uri.password())


def remove_stored_credentials():
    """Strips credentials from recording layers that older versions saved.

    Run when a project is opened (and at plugin start for a project that is
    already open). The project is then marked modified, so the next save
    writes it without the password. Returns the number of layers cleaned.
    """
    cleaned = 0
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name() != RECORDING_LAYER_NAME:
            continue
        if not has_stored_credentials(layer):
            continue
        ds_uri = QgsDataSourceUri(layer.source())
        apply_authentication(ds_uri)
        ds_uri.setUsername("")
        ds_uri.setPassword("")
        layer.setDataSource(ds_uri.uri(), layer.name(), layer.providerType())
        cleaned += 1
        logging.getLogger(__name__).info(
            "Removed the stored username/password from the recording layer; "
            "save the project to drop them from the file (layer valid: %s)",
            layer.isValid())
    return cleaned


def refresh_recording_layer_authentication(only_invalid=False):
    """Rebuilds the recording layer's provider after the session changed.

    A WFS provider that was created without a usable token has already failed
    its capabilities request and will not retry on its own. ``only_invalid``
    is used after project restoration and routine token refreshes: healthy
    providers already pick up the current bearer token per request and should
    not be rebuilt. Login/logout still rebuild every recording provider because
    the authentication mode or identity may have changed.
    """
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name() != RECORDING_LAYER_NAME:
            continue
        if only_invalid and layer.isValid():
            continue
        ds_uri = QgsDataSourceUri(layer.source())
        apply_authentication(ds_uri)
        layer.setDataSource(ds_uri.uri(), layer.name(), layer.providerType())
        if layer.isValid():
            logging.getLogger(__name__).info(
                "Recording layer reloaded with current credentials")
        else:
            reason = layer.error().message() or "provider gave no reason"
            logging.warning("Recording layer is still invalid after reload: "
                            "%s", reason)


class AddAtlasWFSLayerCommand(AbstractCommand):
    '''
    Class for Add WFS Layer Command
    '''
    def __init__(self, iface, streetsmart):
        '''
        Constructor
        '''
        super().__init__(iface, streetsmart)
        port = streetsmart.log_port
        self.logger = Logger(__name__, port).get()

    @staticmethod
    def icon_path():
        '''
        Path for the icon
        '''
        return resource_icon('street_smart_add_wfs.svg')

    def text(self):
        '''
        Text for the command to show
        '''
        return super().tr(u'Add Atlas Recording WFS')

    def parent(self):
        '''
        Parent
        '''
        return self.iface.mainWindow()

    def callback(self):
        '''
        Code to execute when command is clicked
        '''
        if not self.require_authentication():
            return

        self.add_wfs_layer()
        self.streetsmart.buttonstate.atlas_added = True

    @log()
    def add_wfs_layer(self):
        '''add'''
        recording_uri = self.create_wfs_definition()

        self._add_layer_to_legend(recording_uri)

    def _add_layer_to_legend(self, recording_uri):
        '''add'''

        for lyr in QgsProject.instance().mapLayers().values():
            if lyr.name() == "CycloMedia Recording":
                QgsProject.instance().removeMapLayers([lyr.id()]) 

        root = QgsProject.instance().layerTreeRoot()
        rec_layer = QgsVectorLayer(recording_uri.uri(),
                                   RECORDING_LAYER_NAME, "WFS")
        if rec_layer.isValid():
            self.logger.info("Atlas recording WFS layer authenticated")
        else:
            reason = rec_layer.error().message() or "provider gave no reason"
            self.logger.error("Atlas recording WFS layer is invalid: %s",
                              reason)
        rec_layer.setScaleBasedVisibility(True)
        rec_layer.setMinimumScale(5000)
        AddAtlasWFSLayerCommand._apply_recording_style(rec_layer)
        QgsProject.instance().addMapLayer(rec_layer, False)
        root.insertLayer(0, rec_layer)

    @staticmethod
    def _apply_recording_style(layer):
        """Gives the recording layer its brand colour.

        Only the colour is set; marker shape, size and outline keep QGIS's
        defaults. Guarded throughout because an invalid layer (bad credentials,
        service down) has no renderer, and a renderer that is not
        single-symbol has no symbol() accessor.
        """
        try:
            renderer = layer.renderer()
            if renderer is None or not hasattr(renderer, "symbol"):
                return
            symbol = renderer.symbol()
            if symbol is None:
                return
            symbol.setColor(QColor(RECORDING_SYMBOL_COLOR))
            layer.triggerRepaint()
        except Exception:  # pylint: disable=broad-except
            # Styling must never prevent the layer from being added.
            logging.exception("Could not apply recording layer style")

  



    @staticmethod
    @log(logging.DEBUG, print_return=True)
    def __get_settings():
        """Returns the plugin settings."""
        return_value = Settings.getInstance().settings
        return return_value



    @log(logging.DEBUG, print_return=True)
    def create_wfs_definition(self):
        ''' Create definition for the Atlas Recording WFS '''
        settings = self.__get_settings()
        uri = settings[Settings.RECORDING_WFS_LOCATION].value
        get_filter_parameters = Settings.getInstance().getAtlasWFSFilter()
        if not get_filter_parameters:
            get_filter_parameters = "expiredAt is null"
        ds_uri = QgsDataSourceUri(uri)
        ds_uri.setParam('url', uri)
        ds_uri.setParam('typename', 'atlas:Recording')
        ds_uri.setParam('srsname', Settings.getInstance().getAtlasSRSName())
        apply_authentication(ds_uri)
        # ds_uri.setParam("authcfg", Settings.getInstance().getAuthcfg())
        ds_uri.setParam("filter", get_filter_parameters)
        ds_uri.setParam('restrictToRequestBBOX', '1')
        ds_uri.setParam('InvertAxisOrientation', '1')
        ds_uri.setParam('version', '1.1.0')
        # Atlas Recording features carry Z (recording elevation), but the WFS
        # DescribeFeatureType advertises a plain 2D Point. Without this, QGIS
        # builds a Point layer and then warns on the incoming PointZ geometry:
        #   "Received feature geometry has Z values but the layer type (Point)
        #    does not. Please check the WFS connection setting 'Force initial
        #    GetFeature'."
        # Forcing an initial GetFeature makes QGIS derive the geometry type
        # from a real feature instead of the schema.
        #
        # NB: this parameter is parsed as param.toUpper() == "TRUE" — unlike
        # restrictToRequestBBOX above, which is parsed as toInt() == 1. Passing
        # '1' here is silently ignored. See qgswfsdatasourceuri.cpp.
        ds_uri.setParam('forceInitialGetFeature', 'true')

        return ds_uri
