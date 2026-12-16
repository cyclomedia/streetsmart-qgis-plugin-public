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

""" Module handles commands """
import hmac
import os
import socketserver
import time
import logging
from threading import Thread

if __package__.strip() == "":
    from logger import log  # pylint: disable=import-error
    from settings import Settings  # pylint: disable=import-error
else:
    from .logger import log
    from .settings import Settings

inner_queue = None
HOST = "localhost"
received = None

# The QGIS <-> viewer command channel is plain TCP on localhost, so any
# program on the machine -- including other users' on a shared Citrix/RDS or
# Linux host -- could connect and, say, redirect the sign-in to itself
# ("serveron|<port>") or replace the stored tokens ("oauthuser|..."). QGIS
# therefore creates a random secret per viewer start and hands it to the
# viewer in this environment variable (readable only by the same user, unlike
# the command line). Every line on the channel, both ways, starts with
# "<secret>|"; a server with a secret drops lines without it.
CHANNEL_TOKEN_ENV = "STREETSMART_CHANNEL_TOKEN"


def channel_token():
    """The channel secret this (viewer) process was started with, or None."""
    return os.environ.get(CHANNEL_TOKEN_ENV) or None


def sign(message, token):
    """Prefixes a channel message with the secret (unchanged if none)."""
    return "{}|{}".format(token, message) if token else message


def _verify(line, token):
    """Returns the message without its secret, or None if it is not ours."""
    if not token:
        return line
    prefix, separator, message = line.partition("|")
    if separator and hmac.compare_digest(prefix.encode(), token.encode()):
        return message
    return None


class ThreadedTCPServer(socketserver.ThreadingMixIn,
                        socketserver.TCPServer):
    """ Multi-threaded TCP server """
    def __init__(self, server_address, RequestHandlerClass,
                 bind_and_activate=True, token=None):
        self.halted = False
        self.token = token
        socketserver.TCPServer.__init__(self, server_address,
                                        RequestHandlerClass, bind_and_activate)

    @log(logging.ERROR, print_args=True)
    def handle_error(self, request, client_address):
        pass

    @log(logging.ERROR)
    def handle_timeout(self):
        pass

    def set_halted(self):
        """ Set server status """
        self.halted = True

    def is_halted(self):
        """ Gets the server status """
        return self.halted


class CommandHandler(socketserver.StreamRequestHandler):
    """Class handles a command"""

    @staticmethod
    @log(logging.DEBUG)
    def __create_command_from_input(data):
        """Create a command from the received data.

        Neither the arguments nor the return value are logged: this parses
        both directions of the command channel, and payloads like
        "windowloaded"/"initapi" carry the user's settings (password, API
        key) while "oauthuser" carries live OAuth tokens.
        """
        line = data.split('|', 1)  # payload may itself be JSON with '|' in it

        if len(line) > 1:
            return_value = (line[0], line[1])
        else:
            return_value = (line[0], None)

        return return_value

    def handle(self):
        """ Handles command """
        global received

        # Read verbatim. This used to turn every "\/" into "__", half of an
        # escaping scheme for overlays that corrupted data; overlays are JSON
        # now (AddOverlayCommand.sendMessageToAddOverlay).
        data = self.rfile.readline().strip().decode(errors="replace")
        data = _verify(data, self.server.token)
        if data is None:
            # Never log the content: it is someone else's, possibly a probe.
            logging.getLogger(__name__).warning(
                "Ignored a command-channel message without the secret from "
                "%s", self.client_address[0])
            return
        inner_queue.put(self.__create_command_from_input(data))

        received = data


class CommandGetter(Thread):
    """ Handles """
    @staticmethod
    def __start_server(port, token):
        """Start (not logged: the arguments include the channel secret)"""
        server = ThreadedTCPServer((HOST, port), CommandHandler, token=token)
        return (server, server.server_address)

    def __init__(self, message_queue, port=0, token=None):
        """ Init with queue and port

        token: the channel secret; messages without it are dropped. None
        accepts everything (only for tests and standalone use).
        """
        Thread.__init__(self)
        global inner_queue
        inner_queue = message_queue
        self.server, self.server_address = self.__start_server(port, token)
        self.port = self.server_address[1]
        self.fetch_interval = Settings.getInstance().get_timer_interval()

    @log(logging.DEBUG)
    def run(self):
        """ Start listing for commands """
        server_thread = Thread(target=self.server.serve_forever)
        server_thread.daemon = True
        server_thread.start()
        fetch_interval = self.fetch_interval
        while (server_thread.is_alive() and self.server is not None
               and not self.server.is_halted()):
            time.sleep(fetch_interval)
            global received  # pylint: disable=global-statement
            if received == "stop":
                received = None
                self.shutdown()
                break

    def shutdown(self):
        """Shuts the server down

        Do not log this method. Viewer freezes when logged."""
        if self.server is not None:
            self.server.set_halted()
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    import queue
    getter = CommandGetter(9999, queue.Queue())
    getter.start()

    getter.join()
