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

""" Handles the commands to the Street Smart browser """

import json
import logging
from logger import Logger  # pylint: disable=import-error
from logger import log  # pylint: disable=import-error

# The viewer's browser adapter (_QtBrowserAdapter / the webview adapter):
# anything with ExecuteFunction(name, *args) and CloseBrowser(force).
browser = None
panorama_viewer_instance = None


@log(level=logging.INFO)
def js_init(args):
    """ Calls the browser to initialize the Street Smart api
    args is a json string
    """
    try:
        settings = json.loads(args)
        userSettings = settings["userSettings"]
        addressSettings = settings["addressSettings"]
        configSettings = settings["configSettings"]
        browser.ExecuteFunction("initApi", userSettings,
                                    addressSettings, configSettings)
    except:
        logging.exception("Calling initApi in the viewer failed")


@log(level=logging.INFO)
def js_init_direct(args):
    """ Initializes Street Smart API using LoadHandler approach (direct page loading)
    This is used when loading the Cyclomedia-hosted page directly for OAuth support.
    args is a json string with settings
    """
    try:
        if panorama_viewer_instance:
            print("Calling set_init_settings for LoadHandler approach")
            panorama_viewer_instance.set_init_settings(args)
        else:
            logging.error("panorama_viewer_instance is None, cannot use direct init")
    except Exception as e:
        logging.exception("Error in js_init_direct: %s", e)


@log(level=logging.DEBUG)
def js_open(args):
    ''' Calls the javascript function to open a coordinate

    openPanorama, not open: the init JavaScript no longer overwrites
    window.open with it, because that disabled the browser's popup factory
    (which OAuth needs).
    '''
    print("Execute javascript openPanorama with ", args)
    browser.ExecuteFunction("openPanorama", args)


@log(level=logging.DEBUG)
def js_addoverlay(args):
    """ Adds an overlay to the Street Smart browser

    args is a JSON object with geojson, name, srs, sld and color (see
    AddOverlayCommand.sendMessageToAddOverlay).
    """
    overlay = json.loads(args)
    geojson = overlay.get("geojson") or ""
    name = overlay.get("name") or ""
    srs = overlay.get("srs") or ""
    sldText = overlay.get("sld") or ""
    color = overlay.get("color") or ""
    print("Execute addoverlay for layer {!r} ({} characters of GeoJSON)".format(
        name, len(geojson)))
    browser.ExecuteFunction(
        "addOverlay", geojson, name, srs, sldText, color)


@log(level=logging.DEBUG)
def js_removeoverlay(_):
    """ Send command to remove all overlay layers """
    browser.ExecuteFunction("removeOverlay")


@log(level=logging.DEBUG)
def js_restartmeasure(args):
    """ Calls the browser to stop and start a measurement
    args in ['point', 'polyline', 'polygon']
    """
    browser.ExecuteFunction("stopMeasure")
    browser.ExecuteFunction("startMeasure", args)


@log(level=logging.DEBUG)
def js_startmeasure(args):
    """ Calls the browser to start a measurement
    args in ['point', 'polyline', 'polygon']
    """
    browser.ExecuteFunction("startMeasure", args)


@log(level=logging.DEBUG)
def js_stopmeasure(args):
    """ Calls the browser to stop a measurement """
    browser.ExecuteFunction("stopMeasure")


@log(level=logging.DEBUG)
def js_getmeasure(args):
    """ Calls the browser for measurement """
    browser.ExecuteFunction("getMeasure")


@log(level=logging.DEBUG)
def js_displayunits(args):
    """ Changes the units measurements are shown in
    args in ['default', 'm', 'ft']
    """
    browser.ExecuteFunction("setDisplayUnits", args)


@log(level=logging.INFO)
def stopviewer(args):
    """Closes the browser"""
    browser.CloseBrowser(False)


js_commands = {
    "initapi": js_init,
    "initapi_direct": js_init_direct,
    "open": js_open,
    "overlay": js_addoverlay,
    "removeoverlay": js_removeoverlay,
    "startmeasure": js_startmeasure,
    "restartmeasure": js_restartmeasure,
    "stopmeasure": js_stopmeasure,
    "getmeasure": js_getmeasure,
    "displayunits": js_displayunits,
    "stopviewer": stopviewer,
}


class CommandHandler():
    ''' Dispatches the commands for the viewer '''
    @log(level=logging.INFO)
    def __init__(self, browser_adapter, log_port=0, pv_instance=None):
        global browser, panorama_viewer_instance
        browser = browser_adapter
        panorama_viewer_instance = pv_instance
        if log_port != 0:
            Logger(__name__, log_port).get()


    @staticmethod
    @log(level=logging.INFO)
    def execute(command):
        """ Calls the corresponding function for the given command

        The arguments are not logged: the payload of "initapi"/"initapi_direct"
        is the user settings, and those include the password and API key.
        """
        if command[0] in js_commands:
            js_commands[command[0]](command[1])
        else:
            logging.debug("Keyword %s not found", command[0])
