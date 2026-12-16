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

"""The base class every toolbar command implements.

Split out of street_smart.py in 4.2; street_smart re-exports it.
"""
import logging
import os
from abc import abstractmethod, ABCMeta

from qgis.PyQt.QtCore import QCoreApplication  # pylint: disable=import-error
from qgis.PyQt.QtWidgets import QMessageBox  # pylint: disable=import-error

try:
    from . import oauth
    from .settings import Settings
except ImportError:
    # Absolute-import fallback is for standalone use only (sphinx).
    # Inside the QGIS package it would mask the real error.
    if __package__:
        raise
    import oauth
    from settings import Settings

logger = logging.getLogger(__name__)


PLUGINDIRECTORY = os.path.dirname(os.path.abspath(__file__))
RESOURCESDIRECTORY = os.path.join(PLUGINDIRECTORY, "resources")


def resource_icon(filename):
    """Returns the path of an icon to be shown on the toolbar.

    :param filename: name of the svg file in the resources directory
    """
    return os.path.join(RESOURCESDIRECTORY, filename)



class AbstractCommand(metaclass=ABCMeta):
    """Definition of the interface a command must have."""
    def __init__(self, iface, streetsmart):
        '''
        Constructor
        '''
        self.iface = iface
        self.__streetsmart = streetsmart
        self.__enabled = True

    @property
    def action(self):
        """Returns the Qt action for this command."""
        return self.streetsmart.get_action_for_command(self)

    @property
    def streetsmart(self):
        """Returns the Street Smart reference."""
        return self.__streetsmart

    @property
    def enabled(self):
        """Return true if the command is enabled."""
        return self.__enabled

    @enabled.setter
    def enabled(self, value):
        self.__enabled = value

    def __set_enabled(self, enabled):
        """Sets the enabled flag for a command."""
        action = self.streetsmart.get_action_for_command(self)
        if action:
            action.setEnabled(enabled)
        self.__enabled = enabled

    def set_enabled(self):
        """Sets a command to enabled."""
        self.__set_enabled(True)

    def set_disabled(self):
        """Sets a command to disabled."""
        self.__set_enabled(False)

    def unload(self):
        """Releases what the command holds on to outside the plugin.

        Called from StreetSmart.unload(); commands that connect to QGIS
        signals or install map tools override this.
        """

    def show_set_settings_message_box(self):
        """Alerts that authentication is missing, then opens the settings."""
        QMessageBox.information(None, self.tr('Street Smart'),
                                self.tr('Please set up authentication'),
                                QMessageBox.StandardButton.Ok)
        self.open_settings_dialog()

    def open_settings_dialog(self):
        """Opens the plugin's settings dialog on the Login tab."""
        # Imported here, not at module level: the commands package imports
        # this module, so a module-level import would be circular.
        try:
            from .commands.manage_settings_command import SettingsDialog
        except ImportError:
            if __package__:
                raise
            from commands.manage_settings_command import SettingsDialog
        SettingsDialog(Settings.getInstance(), self.streetsmart).exec()

    def require_authentication(self):
        """Returns True if the plugin can authenticate; alerts if it cannot.

        Every entry point that needs Cyclomedia credentials goes through here,
        so the user always gets the same explanation and lands in the dialog
        that fixes it, instead of a WFS layer that silently loads nothing or a
        viewer that shows a Street Smart error page.
        """
        if self.are_usersettings_available():
            return True
        self.show_set_settings_message_box()
        return False

    @staticmethod
    def are_usersettings_available():
        """Returns true if the plugin has credentials to authenticate with.

        With OAuth that means a stored session -- an access token, or a
        refresh token that can mint one without user interaction. Without
        OAuth it means both a username and a password; the password alone was
        accepted before, which let a half-filled login through.
        """
        settings = Settings.getInstance().settings
        if settings[Settings.USE_OAUTH].value:
            return oauth.is_authenticated()
        return bool(settings[Settings.USERNAME].value
                    and settings[Settings.PASSWORD].value)

    @staticmethod
    def tr(message):
        """Returns the message

        A stupid way to have pyupdate5 get the message. All string in a
        function called tr() or translate() are found.
        """
        return QCoreApplication.translate('StreetSmart', message)

    @staticmethod
    @abstractmethod
    def icon_path():
        """Returns the path of the icon to shown on the toolbar."""

    @abstractmethod
    def text(self):
        """Returns the tooltip text to be shown when hoovering the toolbar."""

    @abstractmethod
    def parent(self):
        """Parent of the action."""

    @abstractmethod
    def callback(self):
        """Method to be executed when the action is clicked."""
