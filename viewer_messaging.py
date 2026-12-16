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

"""Sends one message to the panorama viewer over the command channel.

Split out of street_smart.py in 4.2; street_smart re-exports it.
"""
import logging
import socket
import time
from threading import Thread

HOST = "localhost"

logger = logging.getLogger(__name__)


class SendMessage(Thread):
    """ Send a Message """
    def __init__(self, state, msg, command=None):
        # Daemon: a message sent while the viewer port is unknown must not
        # keep the QGIS process alive at exit.
        Thread.__init__(self, daemon=True)
        self.__state = state
        self.__msg = msg
        self.__command = command

    def __command_name(self):
        """The command alone, for logging.

        The message itself is never logged: it carries the channel secret and
        arguments that can hold the password or OAuth tokens.
        """
        return self.__command or "<message>"

    def run(self):
        logger.debug("SendMessage instance started")
        count = 0
        while self.__state.panorama_viewer_server_port == 0:
            count = count + 1
            time.sleep(0.1)
            if count > 300:
                # The viewer either never started or already stopped (the
                # port is zeroed on "stop"). Waiting forever leaked one
                # spinning thread per message sent around viewer shutdown.
                logger.debug("Viewer port never arrived; dropping %s",
                             self.__command_name())
                return

        logger.debug("Got pv port %s",
                     self.__state.panorama_viewer_server_port)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                logger.debug("Send %s to port %d", self.__command_name(),
                             self.__state.panorama_viewer_server_port)
                sock.connect((HOST, self.__state.panorama_viewer_server_port))
                sock.sendall(bytes(self.__msg, "utf-8"))

            logger.debug("Should have send message %s", self.__command_name())
        except OSError:
            logger.exception("Sending the message to the viewer failed")
