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

""" Street Smart Settings """
import copy
import logging
import os


try:
    from .logger import log, register_secret
except ImportError:
    # Absolute-import fallback is for standalone use only
    # (viewer subprocess, sphinx). Inside the QGIS package it
    # would fail with a misleading 'No module named ...' that
    # masks the real missing module -- re-raise the original.
    if __package__:
        raise
    from logger import log, register_secret


SETTING_GROUP = "streetsmart"

# The current Street Smart OAuth client id (public client; safe to ship).
DEFAULT_CLIENT_ID = "5e2fcee5-b87f-4198-9ef9-0866d958cfa1"

# Client ids that older plugin versions used as their default. The settings
# dialog saved whatever was in the field, so installs that ever pressed OK
# kept the old id even after the default changed. Settings.__init__ replaces
# an exact match with DEFAULT_CLIENT_ID once; a custom id is left alone.
LEGACY_CLIENT_IDS = frozenset({"b3365053-e032-4d4e-b997-a47f3e1972fc"})

# Session keys issued for the old client id. They cannot be refreshed with
# the new one, so they are cleared together with the id: the user is asked
# to sign in again instead of hitting a failing refresh.
_OAUTH_SESSION_KEYS = ("oauth_access_token", "oauth_refresh_token",
                       "oauth_id_token", "oauth_expires_at", "oauth_scope",
                       "oauth_session_state", "oauth_profile")

# Setting keys whose values must never reach the log. Registered with the
# logger as they are read, so the redaction filter scrubs them from every code
# path that later formats them -- including the initapi|{json} command, which
# carries username and password over the wire.
SECRET_ATTRIBUTES = frozenset({"password", "proxy_password", "api_key",
                               "username", "proxy_username",
                               "oauth_access_token", "oauth_refresh_token",
                               "oauth_id_token"})

try:
    # A helper process of a Qt5 QGIS (3.44 LTR) must not load QGIS: the
    # Linux viewer runs on PyQt6 (see utils.NO_QGIS_ENV).
    if os.environ.get("STREETSMART_NO_QGIS"):
        raise ImportError("QGIS bindings not loaded in this helper process")
    from qgis.core import QgsProject  # pylint: disable=import-error
    from qgis.core import QgsSettings
except ImportError:

    class QgsProject():
        """ Class for test purpose """
        # pylint: disable=missing-function-docstring
        def __init__(self):
            self.__entry_count_written = 0
            self.__entries = {}

        def __del__(self):
            del self.__entries
            del self.__entry_count_written

        @classmethod
        def instance(cls):
            return QgsProject()

        def writeEntry(self, group, key, value):
            if group not in self.__entries:
                self.__entries[group] = {}
            self.__entries[group][key] = value
            self.__entry_count_written = self.__entry_count_written + 1

        def readEntry(self, group, key, default):
            result = default
            type_conversion_ok = True
            if (group in self.__entries
                and key in self.__entries[group]):
                    result = self.__entries[group][key]

            return (result, type_conversion_ok)

        def entry_count_written(self):
            return self.__entry_count_written

    class QgsSettings():
        """Class for test purpose"""
        def setValue(self, setting, value):
            """Sets value of a setting

            Meant for testing purpose"""

        def value(self, setting, default):
            """Gets value of a setting

            Meant for testing purpose"""


class Setting():
    """ Setting class """
    def __init__(self, group, default, value):
        self.__group = group
        self.__value = value
        self.__default = default

    def __str__(self):
        return "{} {} {}".format(self.group, self.value, self.default)

    def __repr__(self):
        return self.__str__()

    @property
    def group(self):
        """ Group to which the user parameter belongs """
        return self.__group

    @property
    def default(self):
        """ Default value of the user parameter """
        return self.__default

    @property
    def value(self):
        """ Current value of the user parameter """
        return self.__value


class Settings:
    """ Settings class """
    # Constants
    USERNAME = "username"
    PASSWORD = "password"  # nosec B105 - settings key name, not a credential # pragma: allowlist secret
    API_KEY = "api_key"     # pragma: allowlist secret
    USE_OAUTH = "use_oauth"
    CLIENT_ID = "client_id"
    # OAuth session, written by the login in the settings dialog (oauth.py).
    # Not part of ALL: these are not user-editable settings, they are the
    # stored result of a login and the settings dialog must not snapshot and
    # write them back.
    OAUTH_ACCESS_TOKEN = "oauth_access_token"  # nosec B105 - settings key name # pragma: allowlist secret
    OAUTH_REFRESH_TOKEN = "oauth_refresh_token"  # nosec B105 - settings key name # pragma: allowlist secret
    OAUTH_ID_TOKEN = "oauth_id_token"  # nosec B105 - settings key name # pragma: allowlist secret
    OAUTH_EXPIRES_AT = "oauth_expires_at"
    OAUTH_SCOPE = "oauth_scope"
    OAUTH_SESSION_STATE = "oauth_session_state"
    OAUTH_PROFILE = "oauth_profile"
    LANGUAGE = "language"
    USE_DEFAULT_CONFIGURATION_URL = "use_default_configuration_url"
    CONFIGURATION_URL = "configuration_url"
    USE_DEFAULT_STREETSMART_LOCATION = "use_default_streetmart_location"
    STREETSMART_LOCATION = "streetmart_location"
    STREETSMART_SRS = "streetmart_srs"
    USE_DEFAULT_RECORDING_WFS_LOCATION = "use_default_recording_wfs_location"
    RECORDING_WFS_LOCATION = "recording_wfs_location"
    USE_PROXY_SERVER = "use_proxy_server"
    PROXY_SERVER_TYPE = "proxy_server_type"
    PROXY_EXCLUDED_URLS = "proxy_excluded_urls"
    PROXY_NO_PROXY_URLS = "proxy_no_proxy_urls"
    PROXY_ADDRESS = "proxy_address"
    PROXY_PORT = "proxy_port"
    BYPASS_PROXY_FOR_LOCAL_ADDRESSES = "bypass_proxy_for_local_addresses"
    USE_DEFAULT_PROXY_CREDENTIALS = "use_default_proxy_credentials"
    PROXY_USERNAME = "proxy_username"
    PROXY_PASSWORD = "proxy_password"  # nosec B105 - settings key name, not a credential # pragma: allowlist secret
    PROXY_DOMAIN = "proxy_domain"
    # Not part of ALL: a dismiss-flag set from the measurement warning
    # dialog, not a user-editable field in the settings dialog.
    SUPPRESS_Z_WARNING = "suppress_z_warning"
    # Advanced Configuration > "Filter on location". These three used to be
    # the integer 0 each, i.e. one and the same key, so they overwrote each
    # other and were never stored. None means "no precision filter".
    LATITUDE_PRECISION = "latitude_precision"
    LONGITUDE_PRECISION = "longitude_precision"
    HEIGHT_PRECISION = "height_precision"
    # Units the viewer shows measurements in. The values are the Street Smart
    # API's own (StreetSmartApi.Settings.UNIT_PREFERENCE).
    DISPLAY_UNITS = "display_units"
    DISPLAY_UNITS_DEFAULT = "default"  # the unit of the viewer's SRS
    DISPLAY_UNITS_METER = "m"
    DISPLAY_UNITS_FEET = "ft"
    ALL = [
        USERNAME, PASSWORD, API_KEY, USE_OAUTH, CLIENT_ID, LANGUAGE, USE_DEFAULT_CONFIGURATION_URL,
        CONFIGURATION_URL, USE_DEFAULT_STREETSMART_LOCATION,
        STREETSMART_LOCATION, USE_DEFAULT_RECORDING_WFS_LOCATION,
        RECORDING_WFS_LOCATION, USE_PROXY_SERVER, PROXY_SERVER_TYPE,
        PROXY_EXCLUDED_URLS, PROXY_NO_PROXY_URLS, PROXY_ADDRESS, PROXY_PORT,
        BYPASS_PROXY_FOR_LOCAL_ADDRESSES, USE_DEFAULT_PROXY_CREDENTIALS,
        PROXY_USERNAME, PROXY_PASSWORD, PROXY_DOMAIN,LATITUDE_PRECISION,
        LONGITUDE_PRECISION,HEIGHT_PRECISION, DISPLAY_UNITS,
    ]
    _parameter_to_defaults = {
        # pylint: disable=line-too-long
        USERNAME: ["username", "login", None],
        PASSWORD: ["password", "login", None],
        API_KEY: ["api_key", "login", "6vEZuXUl6PQRiPkp-XwROvENWPk56fA5-_wNKHEVSrQFifU5ebcd-PUFqfABOnAZ"], # pragma: allowlist secret
        USE_OAUTH: ["use_oauth", "login", True],
        CLIENT_ID: ["client_id", "login", DEFAULT_CLIENT_ID],
        OAUTH_ACCESS_TOKEN: ["oauth_access_token", "login", None],
        OAUTH_REFRESH_TOKEN: ["oauth_refresh_token", "login", None],
        OAUTH_ID_TOKEN: ["oauth_id_token", "login", None],
        OAUTH_EXPIRES_AT: ["oauth_expires_at", "login", None],
        OAUTH_SCOPE: ["oauth_scope", "login", None],
        OAUTH_SESSION_STATE: ["oauth_session_state", "login", None],
        OAUTH_PROFILE: ["oauth_profile", "login", None],
        LANGUAGE: ["language", "login", "en-us"],
        USE_DEFAULT_CONFIGURATION_URL: ["use_default_configuration_url", "login", True],  # noqa: E501
        CONFIGURATION_URL: ["configuration_url", "login", 'https://atlasapi.cyclomedia.com/api/configuration'],
        USE_DEFAULT_STREETSMART_LOCATION: ["use_default_streetmart_location", "login", True],  # noqa: E501
        STREETSMART_LOCATION: ["streetmart_location", "login", "https://streetsmart.cyclomedia.com/api/v26.3/StreetSmartApi.js"], #v25.7 v22.12  v23.2.0  v22.14 #v22.14 #22.20.2 https://streetsmart.cyclomedia.com/api/v22.20/api.html
        STREETSMART_SRS: ["streetmart_srs", "login", 'EPSG:28992'], # https://streetsmart.cyclomedia.com/api/v23.3/StreetSmartApi.js
        USE_DEFAULT_RECORDING_WFS_LOCATION: ["use_default_recording_wfs_location", "login", True],
        RECORDING_WFS_LOCATION: ["recording_wfs_location", "login", "https://atlasapi.cyclomedia.com/api/recording/wfs"], #https://atlasapi.cyclomedia.com/staging/recording/wfs?SERVICE=WFS&request=GetCapabilities  https://atlas.cyclomedia.com/recordings/wfs
        USE_PROXY_SERVER: ["use_proxy_server", "login", False],
        PROXY_SERVER_TYPE: ["proxy_server_type", "login", None],
        PROXY_EXCLUDED_URLS: ["proxy_excluded_urls", "login", None],
        PROXY_NO_PROXY_URLS: ["proxy_no_proxy_urls", "login", None],
        PROXY_ADDRESS: ["proxy_address", "login", None],
        PROXY_PORT: ["proxy_port", "login", None],
        BYPASS_PROXY_FOR_LOCAL_ADDRESSES: ["bypass_proxy_for_local_addresses", "login", False],  # noqa: E501
        USE_DEFAULT_PROXY_CREDENTIALS: ["use_default_proxy_credentials", "login", True],  # noqa: E501
        PROXY_USERNAME: ["proxy_username", "login", None],
        PROXY_PASSWORD: ["proxy_password", "login", None],
        PROXY_DOMAIN: ["proxy_domain", "login", None],
        SUPPRESS_Z_WARNING: ["suppress_z_warning", "measure", False],
        LATITUDE_PRECISION: ["latitude_precision", "login", None],
        LONGITUDE_PRECISION: ["longitude_precision", "login", None],
        HEIGHT_PRECISION: ["height_precision", "login", None],
        DISPLAY_UNITS: ["display_units", "measure", DISPLAY_UNITS_DEFAULT],
    }

    __instance = None
    @staticmethod
    def getInstance():
        """ Static access method. """
        if Settings.__instance is None:
            Settings(QgsSettings())
        return Settings.__instance

    @staticmethod
    def delInstance():
        """ Delete instance

        Only used in test cases where singleton is not desirable
        """
        Settings.__instance = None

    def __del__(self):
        del self.__project
        del self.__settings
        del self.__is_dirty

        Settings.__instance = None

    def __get_or_default_value(self, settings, group, attribute, default):
        """ Create a Setting for the parameter """
        current_value = self.__get_setting(settings, attribute, default)
        return Setting(group, default, current_value)

    def __init_settings(self, qt_setting):
        """ Create a Setting for all user parameters """
        settings = {}
        for key in Settings._parameter_to_defaults:
            group = Settings._parameter_to_defaults[key][1]
            default = Settings._parameter_to_defaults[key][2]
            setting = self.__get_or_default_value(qt_setting,
                                                  group, key, default)
            settings[key] = setting

        return settings

    @log(print_args=True)
    def __init__(self, project=None):
        """ Virtually private constructor. """
        if Settings.__instance is not None:
            raise RuntimeError("This class is a singleton!")

        self.__project = project
        _migrate_legacy_client_id(project)
        _remove_orphaned_keys(project)
        self.__settings = self.__init_settings(project)
        self.__is_dirty = False
        # Values changed through update_setting() and not saved yet. save()
        # writes these and nothing else.
        self.__pending = {}

        Settings.__instance = self

    def restore_defaults(self):
        """ Restore default settings """
        for key in self.__settings:
            self.__settings[key].value = self.__settings[key].default

    @property
    def project(self):
        """ Return QgsProject

        For test purposes
        """
        return self.__project

    def update_setting(self, attribute, new_value):
        """ Update a Setting """
        old_setting = self.__settings[attribute]
        self.__settings[attribute] = Setting(old_setting.group,
                                             old_setting.default, new_value)
        self.__pending[attribute] = new_value
        self.__is_dirty = True

    @property
    def settings(self):
        """ Returns a copy of the settings """
        # Read the settings from the project. As the project can be changed,
        # the settings are possibly not the correct ones.
        self.__settings = self.__init_settings(self.__project)
        return copy.deepcopy(self.__settings)

    @property
    def is_dirty(self):
        """ is dirty """
        return self.__is_dirty

    @staticmethod
    def __get_setting(setting, attribute, default_value):
        """ Read setting """
        value = setting.value(_create_setting_key(attribute),
                              str(default_value))

        # Register before returning: this function is wrapped by @log with
        # print_return=True, so the value is logged the moment it is returned.
        # Registering here means the redaction filter already knows about it.
        if attribute in SECRET_ATTRIBUTES:
            register_secret(value)

        if isinstance(value, str):
            if value.lower() == 'none':
                value = None
            elif value.lower() == 'false':
                value = False
            elif value.lower() == 'true':
                value = True

        # The "Use default" checkboxes used to store the raw Qt check state
        # (0 or 2) instead of a boolean. Read back as the string "0" that is
        # truthy, so an unticked box came back ticked. Normalise both the
        # old values and real booleans for every boolean setting.
        if isinstance(default_value, bool) and not isinstance(value, bool):
            value = str(value).strip().lower() in ("2", "1", "true")

        return value

    @staticmethod
    def __write_setting(setting, attribute, value):
        """Write a setting"""
        setting.setValue(_create_setting_key(attribute), value)

    def save(self):
        """Writes the settings changed since the last save, and only those.

        It used to write every setting, every time -- including the OAuth
        token refresh several times an hour -- and some of those are QGIS's
        own global keys (proxy host/user/password, UI locale), so a stale
        snapshot could overwrite the user's QGIS proxy configuration. Keys
        owned by QGIS are now never written by the plugin.
        """
        if not self.__is_dirty:
            logging.getLogger(__name__).debug(
                "Settings are not dirty -> do not save")
            return
        pending, self.__pending = self.__pending, {}
        for key, value in pending.items():
            if key in qgis_settings_mapping:
                logging.getLogger(__name__).warning(
                    "Not writing %s: it is a QGIS setting, not the plugin's",
                    key)
                continue
            self.__write_setting(self.__project, key, value)
        self.__is_dirty = False

    @staticmethod
    def getRecordingLayerName():
        """Returns the layername for the recordings layer."""
        return "CycloMedia Recording"

    
    @log(print_return=True)
    def getAtlasWFSFilter(self):
        """Returns the filter to apply to the Atlas recording WFS.

        Built from the saved "Filter on location" precision settings, so it
        survives a QGIS restart (it used to live in a class variable only).
        """
        settings = self.settings
        return build_atlas_wfs_filter(
            settings[Settings.LATITUDE_PRECISION].value,
            settings[Settings.LONGITUDE_PRECISION].value)

    @staticmethod
    def getAtlasSRSName():
        """ Returns the SRS to apply to the Atlas WFS """
        return "EPSG:4326"

    @staticmethod
    def get_cone_height():
        """ Size of the cone in screen meters """
        return 0.005

    @staticmethod
    def get_cone_angle():
        """
        Half of the angle between the two equal size legs of the triangle """
        return 45

    @staticmethod
    def get_timer_interval():
        """ Returns time between reading command queue in QGIS """
        return 0.1

    @staticmethod
    def get_overlay_search_radius():
        """Returns the radius in which features will be send to an overlay.

        This value is in meter and will be transformed to a value which
        corresponds to the projection which is used in the QGIS project."""
        return 60

    @staticmethod
    def get_log_filename():
        """ Returns the log filename """
        return "streetsmart.log"

    @staticmethod
    def get_streetsmart_locales():
        """Returns a list of supported languages in Street Smart"""
        return ['de', 'en_GB', 'en_US', 'fi', 'fr', 'nl', 'tr']

    @staticmethod
    def get_default_streetsmart_locale():
        """Returns the default locale"""
        return 'en_US'


# Settings that are QGIS's own global keys. The plugin reads them but never
# writes them (see Settings.save). "locale/userLocale" is case sensitive in
# the .ini files used on Linux and macOS; it was spelt "userlocale" here.
qgis_settings_mapping = {
    Settings.LANGUAGE: "locale/userLocale",
    Settings.USE_PROXY_SERVER: "proxy/proxyEnabled",
    Settings.PROXY_SERVER_TYPE: "proxy/proxyType",
    Settings.PROXY_EXCLUDED_URLS: "proxy/proxyExcludedUrls",
    Settings.PROXY_NO_PROXY_URLS: "proxy/noProxyUrls",
    Settings.PROXY_ADDRESS: "proxy/proxyHost",
    Settings.PROXY_PORT: "proxy/proxyPort",
    Settings.PROXY_USERNAME: "proxy/proxyUser",
    Settings.PROXY_PASSWORD: "proxy/proxyPassword", # pragma: allowlist secret
}


def qgis_ui_locale():
    """Returns the language QGIS itself runs in, e.g. "nl_NL"; never None.

    QgsApplication.locale() honours the "override system locale" option; the
    raw locale/userLocale key does not, and is missing on a fresh install
    (which crashed the plugin at load). Falls back to "en_US".
    """
    try:
        from qgis.core import QgsApplication  # pylint: disable=import-error
        locale = QgsApplication.locale()
        if locale:
            return str(locale)
    except Exception:  # pylint: disable=broad-except
        pass
    try:
        from qgis.PyQt.QtCore import QLocale  # pylint: disable=import-error
        return QLocale().name() or "en_US"
    except Exception:  # pylint: disable=broad-except
        return "en_US"


def build_atlas_wfs_filter(latitude_precision, longitude_precision):
    """Returns the recording WFS filter for the precision settings.

    The precision part is grouped: "A AND B OR C" means "(A AND B) OR C",
    which brought expired recordings back in.
    """
    base = "expiredAt is null"
    if latitude_precision is None or longitude_precision is None:
        return base
    try:
        latitude = float(latitude_precision)
        longitude = float(longitude_precision)
    except (TypeError, ValueError):
        return base
    # The Atlas API refuses requests with more than three filter terms, so
    # height precision is not part of it.
    return ("{} AND (latitudePrecision > {} OR longitudePrecision > {})"
            .format(base, latitude, longitude))


def _migrate_legacy_client_id(qt_settings):
    """Replaces a saved legacy OAuth client id with DEFAULT_CLIENT_ID.

    Runs once per QGIS session (from the Settings constructor); after the
    first run the saved value is no longer a legacy id, so it is a no-op.
    Never raises: a failure here must not stop the plugin from loading.
    """
    if qt_settings is None or not hasattr(qt_settings, "value"):
        return
    try:
        prefix = SETTING_GROUP + "/"
        saved = qt_settings.value(prefix + "client_id", None)
        if not isinstance(saved, str) or saved.strip() not in LEGACY_CLIENT_IDS:
            return
        qt_settings.setValue(prefix + "client_id", DEFAULT_CLIENT_ID)
        for key in _OAUTH_SESSION_KEYS:
            qt_settings.remove(prefix + key)
        logging.getLogger(__name__).info(
            "Replaced the legacy OAuth client id with the current one; "
            "the user needs to sign in again.")
    except Exception:  # pylint: disable=broad-except
        logging.getLogger(__name__).exception(
            "Could not migrate the legacy OAuth client id")


def _remove_orphaned_keys(qt_settings):
    """Deletes "streetsmart/0", written by older versions.

    The three precision settings all used the key 0 (see
    Settings.LATITUDE_PRECISION); its value was a jumble of the three and is
    not worth migrating. Never raises.
    """
    if qt_settings is None or not hasattr(qt_settings, "remove"):
        return
    try:
        if qt_settings.contains(SETTING_GROUP + "/0"):
            qt_settings.remove(SETTING_GROUP + "/0")
    except Exception:  # pylint: disable=broad-except
        logging.getLogger(__name__).debug("Could not remove streetsmart/0")


def _create_setting_key(attribute):
    """Creates a qualified setting key"""
    default = "{}/{}".format(SETTING_GROUP, attribute)
    return qgis_settings_mapping.get(attribute, default)
