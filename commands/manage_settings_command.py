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

''' Module to manage street smart settings '''
import os
import logging
from qgis.PyQt.QtWidgets import (  # pylint: disable=no-name-in-module
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTabWidget, QTextEdit, QVBoxLayout,
)
from qgis.PyQt.QtCore import (  # pylint: disable=import-error
    QCoreApplication,
    Qt,
)
from ..logger import Logger
from ..logger import log
from ..street_smart import AbstractCommand, resource_icon
from ..settings import Settings
from ..plugin_info import plugin_version
from .. import oauth

logger = Logger(__name__).get()


class ManageSettingsCommand(AbstractCommand):
    '''
    Class for Manage Settings Command
    '''
    def __init__(self, iface, streetsmart):
        '''
        Constructor
        '''
        super().__init__(iface, streetsmart)

    @staticmethod
    def icon_path():
        '''
        Path for the icon
        '''
        return resource_icon('street_smart_settings.svg')

    def text(self):
        '''
        Text for the command to show
        '''
        return super().tr('Settings Street Smart Plugin')

    def callback(self):
        '''
        Code to execute when command is clicked
        '''
        # The dialog gets the plugin instance because the OAuth login needs it
        # to start the login window subprocess.
        dialog = SettingsDialog(Settings.getInstance(), self.streetsmart)
        dialog.exec()

    def parent(self):
        '''
        Parent
        '''
        return self.iface.mainWindow()


def tr(message: str) -> str:
    return QCoreApplication.translate('StreetSmart', message)


def _is_checked(state) -> bool:
    """QCheckBox.stateChanged emits the check state as an int (0, 1 or 2).

    Settings must store a real boolean: the raw 0 came back from the .ini
    file as the string "0", which is truthy.

    Qt.CheckState.Checked is a Python enum (with .value) on PyQt6 and a plain
    int on PyQt5 (QGIS 3.44 LTR); both compare as 2.
    """
    checked = Qt.CheckState.Checked
    return int(state) == int(getattr(checked, "value", checked))


class SettingsDialog(QDialog):  # pylint: disable=too-few-public-methods
    ''' Manage settings GUI '''
    def __init__(self, settings, streetsmart=None):
        super(SettingsDialog, self).__init__()
        self.setWindowTitle(tr("Manage Settings"))

        self._settings = settings
        self._streetsmart = streetsmart
        self._old_settings = self.__get_settings(settings)
        self._new_settings = {}
        self.__oauth_login_button = None
        self.__oauth_logout_button = None
        self.__oauth_status_label = None
        self.__configuration_url_widget = None
        self.__streetsmart_location_widget = None
        self.__streetsmart_recordings_wfs_location_widget = None

        self.setMinimumWidth(600)
        mainLayout = QVBoxLayout()
        mainLayout.addWidget(self.__create_tab_widget())
        mainLayout.addWidget(self.__create_button_box())
        self.setLayout(mainLayout)

    def __create_button_box(self):
        """ Creates the buttons for the user interface """
        buttonBox = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                     | QDialogButtonBox.StandardButton.Cancel)
        buttonBox.accepted.connect(self._accept_settings)
        buttonBox.rejected.connect(self._reject_settings)

        return buttonBox

    def __create_tab_widget(self):
        ''' Create Tab '''
        tabs = QTabWidget()
        tabs.addTab(self._create_login_tab(), tr("Login"))
        #tabs.addTab(self._create_language_tab(), tr("Language"))
        tabs.addTab(self.__create_configuration_tab(), tr("Configuration"))
        tabs.addTab(self.__create_advance_configuration_tab(), tr("Advanced Configuration"))
        tabs.addTab(self._create_about_tab(), tr("About"))
        tabs.addTab(self._create_agreement_tab(), tr("Agreement"))

        return tabs

    @staticmethod
    def __get_settings(settings):
        ''' Save Settings '''
        result = {}
        for key in Settings.ALL:
            result[key] = settings.settings[key].value

        return result

    def __save_settings(self):
        ''' Save the changed settings '''
        for key in self._new_settings:
            if self._new_settings[key] != self._old_settings[key]:

                logger.debug("Update setting %s", key)
                self._settings.update_setting(key, self._new_settings[key])
        self._settings.save()
        # The recording layer reads its credentials per request from this
        # cache (oauth.cache_network_session), not from the layer itself, so
        # a changed username/password takes effect right away.
        oauth.cache_network_session()
        if self._streetsmart is not None:
            self._streetsmart.repair_recording_layer_authentication()
            self.__send_display_units()

    def __send_display_units(self):
        ''' Applies changed display units to a viewer that is already open '''
        units = self._new_settings.get(Settings.DISPLAY_UNITS)
        if (units is not None
                and units != self._old_settings[Settings.DISPLAY_UNITS]
                and self._streetsmart.panorama_viewer_visible):
            self._streetsmart.sendToViewer("displayunits|{}\n".format(units))

    def _create_login_tab(self):
        ''' Login '''
        username = self._old_settings[Settings.USERNAME]
        password = self._old_settings[Settings.PASSWORD]
        use_oauth = self._old_settings[Settings.USE_OAUTH]
        client_id = self._old_settings[Settings.CLIENT_ID]

        groupbox = QGroupBox(tr("Login"))
        layout = QFormLayout()

        # OAuth checkbox
        oauth_chk = QCheckBox()
        oauth_chk.setChecked(use_oauth)
        oauth_chk.stateChanged.connect(self.__use_oauth_changed)
        layout.addRow(QLabel(tr("Use OAuth Authentication:")), oauth_chk)
        self.__use_oauth_widget = oauth_chk

        # Client ID field (for OAuth)
        client_id_edit = QLineEdit(client_id if client_id else "")
        client_id_edit.textChanged.connect(self.__client_id_changed)
        layout.addRow(QLabel(tr("OAuth Client ID:")), client_id_edit)
        self.__client_id_widget = client_id_edit

        # OAuth login. Authentication happens here, in QGIS, and not in the
        # panorama viewer: the viewer's OS-native webview cannot host the
        # login popup at all (ARCHITECTURE.md, sign-in), and doing it once here
        # gives the WFS layer a token too.
        self.__oauth_status_label = QLabel()
        layout.addRow(QLabel(tr("OAuth status:")), self.__oauth_status_label)

        login_button = QPushButton(tr("Login using OAuth"))
        login_button.clicked.connect(self.__oauth_login_clicked)
        self.__oauth_login_button = login_button
        logout_button = QPushButton(tr("Log out"))
        logout_button.clicked.connect(self.__oauth_logout_clicked)
        self.__oauth_logout_button = logout_button
        button_row = QHBoxLayout()
        button_row.addWidget(login_button)
        button_row.addWidget(logout_button)
        button_row.addStretch()
        layout.addRow(QLabel(""), button_row)
        self.__update_oauth_status()

        # Username field (for basic auth)
        e = QLineEdit(username)
        e.textChanged.connect(self.__username_changed)
        layout.addRow(QLabel(tr("Username:")), e)
        self.__username_widget = e

        # Password field (for basic auth)
        pwd_edit = QLineEdit(password)
        pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
        pwd_edit.textChanged.connect(self.__password_changed)
        layout.addRow(QLabel(tr("Password:")), pwd_edit)
        self.__password_widget = pwd_edit

        # Enable/disable fields based on OAuth setting
        self.__update_auth_fields_state(use_oauth)

        groupbox.setLayout(layout)
        return groupbox

    def __username_changed(self, text):
        ''' h '''
        self._new_settings[Settings.USERNAME] = text

    def __password_changed(self, text):
        ''' h '''
        self._new_settings[Settings.PASSWORD] = text

    def __use_oauth_changed(self, state):
        ''' OAuth checkbox changed '''
        use_oauth = state == 2  # stateChanged emits int; Qt.CheckState.Checked.value == 2
        self._new_settings[Settings.USE_OAUTH] = use_oauth
        self.__update_auth_fields_state(use_oauth)
        logger.debug("Use OAuth: %s", use_oauth)

    def __client_id_changed(self, text):
        ''' Client ID changed '''
        self._new_settings[Settings.CLIENT_ID] = text

    def __update_auth_fields_state(self, use_oauth):
        ''' Enable/disable authentication fields based on OAuth setting '''
        # When OAuth is enabled, disable username/password fields
        if hasattr(self, '_SettingsDialog__username_widget'):
            self.__username_widget.setEnabled(not use_oauth)
        if hasattr(self, '_SettingsDialog__password_widget'):
            self.__password_widget.setEnabled(not use_oauth)
        # Client ID is only needed for OAuth
        if hasattr(self, '_SettingsDialog__client_id_widget'):
            self.__client_id_widget.setEnabled(use_oauth)
        if self.__oauth_login_button is not None:
            self.__oauth_login_button.setEnabled(use_oauth)
        self.__update_oauth_status()

    # -- OAuth login --------------------------------------------------------
    def __update_oauth_status(self):
        ''' Shows who is signed in, if anybody '''
        if self.__oauth_status_label is None:
            return
        authenticated = oauth.is_authenticated()
        if authenticated:
            who = oauth.account_label() or tr("a Cyclomedia account")
            self.__oauth_status_label.setText(tr("Signed in as ") + who)
        else:
            self.__oauth_status_label.setText(tr("Not signed in"))
        if self.__oauth_logout_button is not None:
            self.__oauth_logout_button.setEnabled(authenticated)

    def __set_oauth_busy(self, busy):
        ''' Reflects a login in progress in the UI '''
        if self.__oauth_login_button is None:
            return
        self.__oauth_login_button.setEnabled(not busy)
        self.__oauth_login_button.setText(
            tr("Waiting for the login window...") if busy
            else tr("Login using OAuth"))

    def __oauth_login_clicked(self):
        ''' Starts the interactive OAuth login '''
        if self._streetsmart is None:
            QMessageBox.warning(
                self, tr('Street Smart'),
                tr("The login can only be started from the Street Smart "
                   "settings action."),
                QMessageBox.StandardButton.Ok)
            return

        client_id = self.__client_id_widget.text().strip()
        if not client_id:
            QMessageBox.warning(
                self, tr('Street Smart'),
                tr("Fill in the OAuth Client ID before logging in."),
                QMessageBox.StandardButton.Ok)
            return

        # Persist "use OAuth" and the client id before the login starts: the
        # login window, the viewer and the WFS layer all read them back from
        # the settings, and a session stored for a client id that was never
        # saved would not be usable by any of them.
        self.__persist_oauth_settings(client_id)
        self.__set_oauth_busy(True)
        self._streetsmart.start_oauth_login(self.__oauth_login_finished)

    def __persist_oauth_settings(self, client_id):
        ''' Saves the OAuth settings the login depends on '''
        self._settings.update_setting(Settings.USE_OAUTH, True)
        self._settings.update_setting(Settings.CLIENT_ID, client_id)
        self._settings.save()
        # Keep the dialog's own bookkeeping in step, so leaving it with OK
        # does not ask "are you sure?" about a change that is already saved.
        self._old_settings[Settings.USE_OAUTH] = True
        self._old_settings[Settings.CLIENT_ID] = client_id
        self._new_settings.pop(Settings.USE_OAUTH, None)
        self._new_settings.pop(Settings.CLIENT_ID, None)
        if not self.__use_oauth_widget.isChecked():
            self.__use_oauth_widget.setChecked(True)

    def __oauth_login_finished(self, succeeded, message):
        ''' Reports the outcome of the login '''
        self.__set_oauth_busy(False)
        self.__update_oauth_status()
        if succeeded and not oauth.has_offline_access():
            # Offline Access was unticked on the consent page: this session
            # ends within the hour and does not survive a QGIS restart.
            QMessageBox.warning(
                self, tr('Street Smart'),
                tr("Signed in as ") + (message or tr("a Cyclomedia account"))
                + tr(", but without Offline Access.\n\n"
                     "This sign-in will expire within an hour and after "
                     "restarting QGIS. Please log out, log in again and tick "
                     "\"Offline Access\" on the permission page."),
                QMessageBox.StandardButton.Ok)
        elif succeeded:
            QMessageBox.information(
                self, tr('Street Smart'),
                tr("Signed in as ") + (message or tr("a Cyclomedia account")),
                QMessageBox.StandardButton.Ok)
        elif message:
            QMessageBox.warning(self, tr('Street Smart'),
                                tr("Login failed: ") + message,
                                QMessageBox.StandardButton.Ok)
        # An empty message means the user closed the login window; that needs
        # no dialog of its own.

    def __oauth_logout_clicked(self):
        ''' Forgets the stored OAuth session '''
        oauth.clear()
        self.__update_oauth_status()
        QMessageBox.information(
            self, tr('Street Smart'),
            tr("You are signed out. The panorama viewer and the recording "
               "layer need a new login."),
            QMessageBox.StandardButton.Ok)

    @staticmethod
    def __set_widget_enable_state(widget, enable):
        """ Sets the enabled state for a widget """
        widget.setEnabled(enable)

    def __create_configuration_box(self):
        """ Returns streetsmart configuration groupbox """

        def __configuration_url_changed(text):
            ''' h '''
            self._new_settings[Settings.CONFIGURATION_URL] = text
            logger.debug(f"Configuration URL in box changed: f{text}")

        @log(logging.DEBUG, print_args=True)
        def __use_default_url_changed(state):
            ''' Default url changed '''
            logger.debug(f"Use Default Configuration Checkbox State changed {state}")
            checked = _is_checked(state)
            self._new_settings[Settings.USE_DEFAULT_CONFIGURATION_URL] = checked
            if checked:
                self._new_settings[Settings.CONFIGURATION_URL] = None
            self.__set_widget_enable_state(self.__configuration_url_widget,
                                           not checked)

        config_groupbox = QGroupBox(tr("Config URL"))
        layout = QFormLayout()
        chk = QCheckBox()
        chk.stateChanged.connect(__use_default_url_changed)
        le = QLineEdit()
        le.textChanged.connect(__configuration_url_changed)
        self.__configuration_url_widget = le
        layout.addRow(chk, QLabel(tr("Use default")))
        layout.addRow(QLabel(tr("Location")), le)
        config_groupbox.setLayout(layout)

        # Set Initial Values
        use_default_configuration_url = self._old_settings[Settings.USE_DEFAULT_CONFIGURATION_URL]  # pylint: disable=line-too-long
        configuration_url = self._old_settings[Settings.CONFIGURATION_URL]
        if use_default_configuration_url:
            chk.setCheckState(Qt.CheckState.Checked)
            le.setText("")
        else:
            chk.setCheckState(Qt.CheckState.Unchecked)
            le.setText(configuration_url)

        return config_groupbox

    def __create_api_location_box(self):
        """ Returns streetsmart location configuration groupbox """

        def __use_default_location_changed(state):
            ''' Default streetsmart location checkbox changed '''
            checked = _is_checked(state)
            self._new_settings[Settings.USE_DEFAULT_STREETSMART_LOCATION] = checked
            if checked:
                self._new_settings[Settings.STREETSMART_LOCATION] = None
            self.__set_widget_enable_state(self.__streetsmart_location_widget,
                                           not checked)

        def __location_url_changed(text):
            ''' h '''
            self._new_settings[Settings.STREETSMART_LOCATION] = text

        streetsmart_groupbox = QGroupBox(tr("Street Smart URL"))
        layout = QFormLayout()
        chk = QCheckBox()
        chk.stateChanged.connect(__use_default_location_changed)
        le = QLineEdit()
        le.textChanged.connect(__location_url_changed)
        self.__streetsmart_location_widget = le
        layout.addRow(chk, QLabel(tr("Use default")))
        layout.addRow(QLabel(tr("Location")), le)
        streetsmart_groupbox.setLayout(layout)

        # Set Initial Values
        use_default_streetsmart_loc = self._old_settings[Settings.USE_DEFAULT_STREETSMART_LOCATION]  # pylint: disable=line-too-long
        streetsmart_location = self._old_settings[Settings.STREETSMART_LOCATION]
        if use_default_streetsmart_loc:
            chk.setCheckState(Qt.CheckState.Checked)
            le.setText("")
        else:
            chk.setCheckState(Qt.CheckState.Unchecked)
            le.setText(streetsmart_location)

        return streetsmart_groupbox

    def __create_recording_location_box(self):
        """ Returns recordings wgfs location configuration groupbox """

        def __use_default_recordings_wfs_location_changed(state):
            ''' Default recordings wfs location checkbox changed '''
            checked = _is_checked(state)
            self._new_settings[Settings.USE_DEFAULT_RECORDING_WFS_LOCATION] = checked
            if checked:
                self._new_settings[Settings.RECORDING_WFS_LOCATION] = None
            self.__set_widget_enable_state(self.__streetsmart_recordings_wfs_location_widget,
                                           not checked)

        def __recordings_wfs_location_url_changed(text):
            ''' h '''
            self._new_settings[Settings.RECORDING_WFS_LOCATION] = text

        recording_wfs_groupbox = QGroupBox(tr("Recordings WFS URL"))
        layout = QFormLayout()
        chk = QCheckBox()
        chk.stateChanged.connect(__use_default_recordings_wfs_location_changed)
        le = QLineEdit()
        le.textChanged.connect(__recordings_wfs_location_url_changed)
        self.__streetsmart_recordings_wfs_location_widget = le
        layout.addRow(chk, QLabel(tr("Use default")))
        layout.addRow(QLabel(tr("Location")), le)
        recording_wfs_groupbox.setLayout(layout)

        # Set Initial Values
        use_default_recordings_wfs_loc = self._old_settings[Settings.USE_DEFAULT_RECORDING_WFS_LOCATION]  # pylint: disable=line-too-long
        recordings_wfs_location = self._old_settings[Settings.RECORDING_WFS_LOCATION]
        if use_default_recordings_wfs_loc:
            chk.setCheckState(Qt.CheckState.Checked)
            le.setText("")
        else:
            chk.setCheckState(Qt.CheckState.Unchecked)
            le.setText(recordings_wfs_location)

        return recording_wfs_groupbox

    def __create_display_units_box(self):
        """ Returns the groupbox with the units measurements are shown in """
        groupbox = QGroupBox(tr("Display units"))
        layout = QVBoxLayout()
        combo = QComboBox()
        combo.setObjectName("display_units")
        combo.addItem(tr("Default unit from selected SRS"),
                      Settings.DISPLAY_UNITS_DEFAULT)
        combo.addItem(tr("Meter"), Settings.DISPLAY_UNITS_METER)
        combo.addItem(tr("Feet"), Settings.DISPLAY_UNITS_FEET)
        # An unknown saved value shows as the default (index 0).
        combo.setCurrentIndex(max(0, combo.findData(
            self._old_settings[Settings.DISPLAY_UNITS])))

        def display_units_changed(_index):
            self._new_settings[Settings.DISPLAY_UNITS] = combo.currentData()

        combo.currentIndexChanged.connect(display_units_changed)
        layout.addWidget(combo)
        groupbox.setLayout(layout)
        return groupbox

    def __create_configuration_tab(self):
        ''' Configuration '''
        main_groupbox = QGroupBox(tr("Configuration"))
        main_layout = QVBoxLayout()

        main_layout.addWidget(self.__create_display_units_box())
        main_layout.addWidget(self.__create_configuration_box())
        main_layout.addWidget(self.__create_api_location_box())
        main_layout.addWidget(self.__create_recording_location_box())
        # No proxy box: the plugin uses QGIS's own proxy settings
        # (Settings > Options > Network) for everything.

        main_groupbox.setLayout(main_layout)
        return main_groupbox

    def __create_filter_on_XYZ_location_box(self):
        """Returns the "Filter on location" groupbox.

        Rebuilt in 4.2: the precision values are now saved (they used to
        share one settings key and were lost on restart) and the filter
        they produce is grouped correctly, see build_atlas_wfs_filter().
        Height precision is not offered: the Atlas API refuses a filter with
        more than three terms, so it was never applied.
        """
        groupbox = QGroupBox(tr("Filter on location"))
        layout = QFormLayout()

        latitude = self._old_settings[Settings.LATITUDE_PRECISION]
        longitude = self._old_settings[Settings.LONGITUDE_PRECISION]
        use_default = latitude is None or longitude is None

        def spinbox(value):
            box = QDoubleSpinBox()
            box.setDecimals(3)
            box.setSingleStep(0.1)
            box.setRange(0.0, 1000.0)
            try:
                box.setValue(float(value) if value is not None else 0.0)
            except (TypeError, ValueError):
                box.setValue(0.0)
            box.setEnabled(not use_default)
            return box

        default_chk = QCheckBox()
        latitude_box = spinbox(latitude)
        longitude_box = spinbox(longitude)
        default_chk.setChecked(use_default)

        def store_values():
            if default_chk.isChecked():
                self._new_settings[Settings.LATITUDE_PRECISION] = None
                self._new_settings[Settings.LONGITUDE_PRECISION] = None
            else:
                self._new_settings[Settings.LATITUDE_PRECISION] = \
                    latitude_box.value()
                self._new_settings[Settings.LONGITUDE_PRECISION] = \
                    longitude_box.value()

        def default_changed(state):
            checked = _is_checked(state)
            latitude_box.setEnabled(not checked)
            longitude_box.setEnabled(not checked)
            store_values()

        default_chk.stateChanged.connect(default_changed)
        latitude_box.valueChanged.connect(lambda _value: store_values())
        longitude_box.valueChanged.connect(lambda _value: store_values())

        layout.addRow(default_chk, QLabel(tr("Use default (no precision filter)")))
        layout.addRow(QLabel(tr("Latitude X")), latitude_box)
        layout.addRow(QLabel(tr("Longitude Y")), longitude_box)
        layout.addRow(QLabel(tr(
            "Applies when the recording layer is (re)added.")))
        groupbox.setLayout(layout)
        return groupbox

    def __create_advance_configuration_tab(self):
        ''' Advanced Configuration '''
        main_groupbox = QGroupBox(tr("Advanced Configuration"))
        main_layout = QVBoxLayout()
        main_layout.addWidget(self.__create_filter_on_XYZ_location_box())
        main_layout.addStretch()
        main_groupbox.setLayout(main_layout)
        return main_groupbox

    @staticmethod
    def _create_about_tab():
        ''' About '''
        about_html = "<p>Street Smart for QGIS</p>"
        about_html += "<p>Copyright &copy; 2019-2026 Merkator B.V.</p>"
        about_html += "<p>Copyright &copy; 2026 Cyclomedia Technology B.V.</p>"
        about_html += "<p>Version {}</p>".format(plugin_version())
        about_html += "<p>https://www.cyclomedia.com</p>"
        about_html += tr(
            "<p>Originally developed by Merkator B.V."
            " (https://github.com/merkatorgis/streetsmart-qgis-plugin).</p>")
        # GPLv3 section 5(a): a modified version must say so, and the
        # "Appropriate Legal Notices" of section 0 want the warranty
        # disclaimer and a pointer to the licence within reach. The full
        # licence text is the neighbouring Agreement tab.
        about_html += tr(
            "<p>Copyright in the plugin is held by <b>Merkator B.V.</b>, who"
            " originally developed it, together with <b>Cyclomedia Technology"
            " B.V.</b> for versions 4.0.0 and above.</p>"
            "<p>This program is free software, licensed under the GNU General"
            " Public License version 3; see the Agreement tab for the"
            " full licence. It comes with ABSOLUTELY NO WARRANTY.</p>"
            "<p>Bundled third-party components and their licences are listed in"
            " THIRD_PARTY_LICENSES.md. The Cyclomedia and Street Smart names and"
            " logos are trademarks and are not covered by that licence; see"
            " NOTICE.md.</p>")
        e = QTextEdit()
        e.setHtml(about_html)
        e.setReadOnly(True)
        return e

    @staticmethod
    def _create_agreement_tab():
        ''' Agreement '''
        current_path = os.path.dirname(os.path.abspath(__file__))
        parent_directory = os.path.dirname(current_path)
        agreement_file = os.path.join(parent_directory, "agreement.txt")
        with open(agreement_file, "r") as f:
            gpl_license_html = f.readlines()

        gpl_license_html = "".join(gpl_license_html)
        e = QTextEdit()
        e.setHtml(gpl_license_html)
        e.setReadOnly(True)
        return e

    def _is_dirty(self):
        ''' Returns true if there were changes made in the UI '''
        for key in self._new_settings:
            if key in self._old_settings:  # Should always be the case
                if self._old_settings[key] != self._new_settings[key]:
                    return True
        return False

    def _accept_settings(self):
        ''' Accept the changes in the settings '''
        if self._is_dirty():
            try:
                btn_reply = QMessageBox.question(self, tr('Manage Settings'),
                                                tr("Are you sure?"),
                                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                                QMessageBox.StandardButton.No)
                if btn_reply == QMessageBox.StandardButton.Yes:
                    if logger:
                        logger.debug("Save settings")
                    self.__save_settings()
            except Exception as ex:
                if logger:
                    logger.exception("Error occurred saving settings")
                QMessageBox.information(self, tr('Manage Settings'),
                                        tr("Something went wrong.") + str(ex),
                                        QMessageBox.StandardButton.Ok)
        else:
            QMessageBox.information(self, tr('Manage Settings'),
                                    tr("No changes need to be saved"),
                                    QMessageBox.StandardButton.Ok)
        super().accept()

    def _reject_settings(self):
        ''' Reject changes in the settings '''
        QMessageBox.information(self, tr('Manage Settings'),
                                tr("Settings will not be saved!"),
                                QMessageBox.StandardButton.Ok)
        super().reject()


