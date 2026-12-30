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

''' Handles the Window loaded message '''
import json
import logging

try:
    from . import oauth
    from .settings import qgis_ui_locale
except ImportError:
    # Absolute-import fallback is for standalone use only
    # (viewer subprocess, sphinx). Inside the QGIS package it
    # would fail with a misleading 'No module named ...' that
    # masks the real missing module -- re-raise the original.
    if __package__:
        raise
    import oauth
    from settings import qgis_ui_locale


class WindowLoadedHandler():  # pylint: disable=too-few-public-methods
    ''' Cone Handler '''

    def __init__(self, streetsmart, settings):
        self.streetsmart = streetsmart
        self.settings = settings

    def __get_locale(self):
        """Returns a changed version of the QGIS locale

        Returned value is understood by Street Smart
        """
        # The language QGIS runs in. The LANGUAGE setting it used to read was
        # QGIS's locale key with the wrong letter case, which on Linux and
        # macOS always gave the default (and None crashed .startswith).
        locale = qgis_ui_locale()
        if not locale.startswith("en"):
            locale = locale[0:2]
        if locale not in self.settings.get_streetsmart_locales():
            locale = self.settings.get_default_streetsmart_locale()
        return locale.replace("_", "-")

    def handle(self, _):
        """ Handle Window Loaded command

        Sends the settings for the Street Smart api to the browser window
        """
        qgis_settings = self.settings.settings
        settings = {}
        userSettings = {}

        # Check if OAuth is enabled
        use_oauth = qgis_settings[self.settings.USE_OAUTH].value

        if use_oauth:
            # For OAuth, only send API key and client ID, NOT username/password
            userSettings["apiKey"] = qgis_settings[self.settings.API_KEY].value
            userSettings["useOAuth"] = True
            # Via oauth.client_id(), not the raw setting value: an empty
            # client id means "use the default" (oauth.py's login flow
            # already falls back this way), and the viewer fails with
            # init::NO_CLIENT_ID if it is seeded with an empty string instead.
            client_id = oauth.client_id()
            userSettings["clientId"] = client_id
            # The live session currently owned by QGIS. The page seeds it into
            # the storage the API's oidc client reads; StreetSmartApi.init()
            # spends its refresh token, then immediately returns the rotated
            # replacement through oauthuser. None means "let the API sign in
            # from the browser profile's session cookie instead".
            oauth_user = oauth.viewer_session()
            if oauth_user is None:
                logging.warning("No OAuth session to hand to the viewer; it "
                                "will fall back to the browser session")
            userSettings["oauthUser"] = oauth_user
            userSettings["oauthStorageKey"] = oauth.oidc_storage_key(client_id)
        else:
            # For basic authentication, send username and password
            userSettings["username"] = qgis_settings[self.settings.USERNAME].value
            userSettings["password"] = qgis_settings[self.settings.PASSWORD].value
            userSettings["apiKey"] = qgis_settings[self.settings.API_KEY].value
            userSettings["useOAuth"] = False

        settings["userSettings"] = userSettings

        addressSettings = {}
        addressSettings["locale"] = "en"
        addressSettings["database"] = "Nokia"
        settings["addressSettings"] = addressSettings

        configSettings = {}
        project_srs = self.streetsmart.iface.mapCanvas().mapSettings().destinationCrs().authid()
        configSettings["srs"] = project_srs  # qgis_settings[self.settings.STREETSMART_SRS].value

        locale = self.__get_locale()

        configSettings["locale"] = locale
        configSettings["displayUnits"] = qgis_settings[
            self.settings.DISPLAY_UNITS].value

        # Use default values if None is set (when "use default" checkbox is checked)
        config_url = qgis_settings[self.settings.CONFIGURATION_URL].value
        if config_url is None:
            config_url = qgis_settings[self.settings.CONFIGURATION_URL].default
        configSettings["configUrl"] = config_url

        streetsmart_url = qgis_settings[self.settings.STREETSMART_LOCATION].value
        if streetsmart_url is None:
            streetsmart_url = qgis_settings[self.settings.STREETSMART_LOCATION].default
        configSettings["streetsmartApiUrl"] = streetsmart_url

        settings["configSettings"] = configSettings

        message_load = json.dumps(settings)

        # Use initapi_direct for OAuth (direct loading), initapi for basic auth (localhost)
        if use_oauth:
            self.streetsmart.sendToViewer("initapi_direct|{}".format(message_load))
        else:
            self.streetsmart.sendToViewer("initapi|{}".format(message_load))
