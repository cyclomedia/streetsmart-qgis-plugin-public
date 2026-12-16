# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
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

"""The loading window shown while the panorama viewer starts.

A borderless window with the Cyclomedia logo, a progress bar and a
percentage, centred over QGIS. It only appears when a viewer *process* is
started, not when an open viewer moves to another location.

The bar jumps at the real start-up milestones the viewer reports and creeps
forward slowly between them, so it never looks frozen but never claims a
milestone that has not happened:

    started (viewer process launched)          10 %  -> creeps to 34 %
    windowloaded (browser page is up)           35 %  -> creeps to 64 %
    initialized (Street Smart API signed in)    65 %  -> creeps to 95 %
    first cone (panorama is on screen)         100 %, then the window closes

It closes on its own if the viewer stops, the process dies, or nothing
arrives within TIMEOUT_S; ``on_failed`` then lets the plugin react.
"""
import os
import time

from qgis.PyQt.QtCore import (QCoreApplication, Qt,  # pylint: disable=import-error
                          QTimer)
from qgis.PyQt.QtGui import QPixmap  # pylint: disable=import-error
from qgis.PyQt.QtWidgets import (  # pylint: disable=import-error
    QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget)

LOGO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "resources", "loading_logo.png")

# Cyclomedia brand colours, taken from the logo.
_NAVY = "#0A2D5F"
_GREEN = "#03B386"

# Milestone -> (value reached, ceiling to creep towards until the next one).
STAGES = {
    "started": (10, 34),
    "windowloaded": (35, 64),
    "initialized": (65, 95),
}
def _tr(message):
    """Translates in the plugin's single translation context."""
    return QCoreApplication.translate("StreetSmart", message)


TIMEOUT_S = 60
# After sign-in, a panorama may never arrive because there simply is no
# recording at the clicked spot (the viewer says so itself). Then the window
# just closes, without reporting a failure.
NO_PANORAMA_GRACE_S = 15
_TICK_MS = 100
_LOGO_WIDTH = 260


class LoadingSplash(QWidget):
    """Logo, progress bar and percentage while the viewer loads."""

    def __init__(self, parent=None, is_alive=None, on_failed=None):
        """
        :param parent: QGIS main window, to centre over (may be None)
        :param is_alive: callable, False once the viewer process has died
        :param on_failed: callable(reason) when loading did not finish
        """
        flags = (Qt.WindowType.SplashScreen
                 | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowStaysOnTopHint)
        super().__init__(parent, flags)
        self._anchor = parent
        self._is_alive = is_alive or (lambda: True)
        self._on_failed = on_failed
        self._value = 0.0
        self._ceiling = 0.0
        self._started_at = 0.0
        self._initialized_at = None
        self._finishing = False

        # Square, opaque window on purpose: rounded corners need a
        # translucent window, which shows black corners on Linux desktops
        # without a compositor.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        panel = QFrame(self)
        panel.setObjectName("panel")
        panel.setStyleSheet(
            "#panel { background: white; border: 1px solid #D6DCE5; }")

        logo = QLabel(panel)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = QPixmap(LOGO_PATH)
        if not pixmap.isNull():
            ratio = self.devicePixelRatioF() or 1.0
            pixmap = pixmap.scaledToWidth(
                int(_LOGO_WIDTH * ratio),
                Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(ratio)
            logo.setPixmap(pixmap)

        self._bar = QProgressBar(panel)
        self._bar.setRange(0, 100)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(6)
        self._bar.setStyleSheet(
            "QProgressBar { background: #E6EBF2; border: none;"
            " border-radius: 3px; }"
            "QProgressBar::chunk { background: %s; border-radius: 3px; }"
            % _GREEN)

        self._percent = QLabel("0%", panel)
        self._percent.setMinimumWidth(40)
        self._percent.setAlignment(Qt.AlignmentFlag.AlignRight
                                   | Qt.AlignmentFlag.AlignVCenter)
        self._percent.setStyleSheet(
            "color: %s; font-weight: 600; background: transparent;" % _NAVY)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(10)
        progress_row.addWidget(self._bar, 1)
        progress_row.addWidget(self._percent)

        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(36, 28, 36, 24)
        panel_layout.setSpacing(22)
        panel_layout.addWidget(logo)
        panel_layout.addLayout(progress_row)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        self.setFixedWidth(_LOGO_WIDTH + 72)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    # -- public API -------------------------------------------------------
    def start(self):
        """Shows the window at the "started" milestone."""
        self._finishing = False
        self._value = 0.0
        self._ceiling = 0.0
        self._started_at = time.monotonic()
        self._initialized_at = None
        self.advance("started")
        self.adjustSize()
        self._centre()
        self.show()
        self.raise_()
        self._timer.start(_TICK_MS)

    @property
    def active(self):
        """True while the window is showing and not yet finishing."""
        return self.isVisible() and not self._finishing

    def advance(self, stage):
        """Jumps to a milestone; never moves the bar backwards."""
        if self._finishing or stage not in STAGES:
            return
        value, ceiling = STAGES[stage]
        if stage == "initialized" and self._initialized_at is None:
            self._initialized_at = time.monotonic()
        self._value = max(self._value, float(value))
        self._ceiling = max(self._ceiling, float(ceiling))
        self._show_value()

    def finish(self):
        """The panorama is on screen: fill the bar, then close."""
        if self._finishing or not self.isVisible():
            return
        self._finishing = True
        self._value = 100.0
        self._show_value()
        QTimer.singleShot(350, self._close)

    def cancel(self):
        """Closes immediately, without reporting a failure."""
        self._finishing = True
        self._close()

    # -- internals --------------------------------------------------------
    def _tick(self):
        if self._finishing:
            return
        if not self._is_alive():
            self._fail(_tr("The panorama viewer stopped while it was "
                           "starting."))
            return
        now = time.monotonic()
        if (self._initialized_at is not None
                and now - self._initialized_at > NO_PANORAMA_GRACE_S):
            self.cancel()
            return
        if self._initialized_at is None and now - self._started_at > TIMEOUT_S:
            # Translated before formatting, so the text matches the catalogue.
            self._fail(_tr("The panorama viewer did not finish loading "
                           "within {} seconds.").format(TIMEOUT_S))
            return
        # Ease towards the ceiling: fast at first, ever slower, never there.
        self._value += (self._ceiling - self._value) * 0.04
        self._show_value()

    def _show_value(self):
        shown = int(self._value)
        self._bar.setValue(shown)
        self._percent.setText("{}%".format(shown))

    def _fail(self, reason):
        self._finishing = True
        self._close()
        if self._on_failed is not None:
            self._on_failed(reason)

    def _close(self):
        self._timer.stop()
        self.hide()

    def _centre(self):
        anchor = self._anchor
        if anchor is not None and anchor.isVisible():
            centre = anchor.frameGeometry().center()
        else:
            screen = self.screen()
            if screen is None:
                return
            centre = screen.availableGeometry().center()
        geometry = self.frameGeometry()
        geometry.moveCenter(centre)
        self.move(geometry.topLeft())
