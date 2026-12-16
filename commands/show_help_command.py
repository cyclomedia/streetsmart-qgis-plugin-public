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

""" Show Help for Street Smart plugin """
import os
import webbrowser
from pathlib import Path
from qgis.core import (QgsProject,  # pylint: disable=import-error
                       QgsVectorLayer, QgsDataSourceUri)
from qgis.PyQt.QtWidgets import (  # pylint: disable=no-name-in-module
    QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGroupBox, QLabel, QLineEdit, QMessageBox,
    QVBoxLayout, QTabWidget, QPushButton, QCheckBox, QTextEdit,
)
from qgis.PyQt.QtCore import (Qt, QUrl)

from ..logger import Logger
from ..settings import Settings
from ..plugin_info import plugin_version
from ..street_smart import AbstractCommand, resource_icon

logger = Logger(__name__).get()


class ShowHelpCommand(AbstractCommand):
    '''
    Class shows the help for the plugin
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
        return resource_icon('street_smart_help.svg')

    def text(self):
        '''
        Text for the command to show
        '''
        return (super()
                .tr(u'Show help\nVersion {}')
                .format(plugin_version()))



    def parent(self):
        '''
        Parent
        '''
        return self.iface.mainWindow()

    def callback(self):
        '''
        Code to execute when command is clicked
        '''
        cur_dir = os.path.dirname(os.path.abspath(__file__))
        parent_dir = os.path.dirname(cur_dir)
        html_file = Path(parent_dir) / "help" / "index.html"
        # as_uri() builds a correct file:// URL on every platform; the old
        # "file:///" + path produced file://// on POSIX.
        webbrowser.open_new(html_file.as_uri())
