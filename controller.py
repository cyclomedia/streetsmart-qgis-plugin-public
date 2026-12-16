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

""" Start logging machinery """
import json
import logging
import socketserver
import time
import threading

from .utils import start_python_script

logger = logging.getLogger(__name__)

DETACHED_PROCESS = 0x00000008
SERVER_RETRY_COUNT = 10
SERVER_TIMEOUT = 2
HOST = 'localhost'


class ThreadedTCPServer(socketserver.ThreadingTCPServer):
    ''' Multi-threaded TCP server '''
    def __init__(self, server_address, RequestHandlerClass,
                 bind_and_activate=True):
        socketserver.ThreadingTCPServer.__init__(self, server_address,
                                                 RequestHandlerClass,
                                                 bind_and_activate)
        self.child_process_id = None
        self.child_port_number = None
        self._request_handler_class = RequestHandlerClass


class RequestHandler(socketserver.StreamRequestHandler):
    ''' Handles command '''

    def __init__(self, request, client_address, tcp_server):
        super().__init__(request, client_address, tcp_server)
        self.server = tcp_server

    def handle(self):
        """ Saves the log port and the server pid

        """
        data = self.rfile.readline().strip().decode()
        data = json.loads(data)
        self.server.child_port_number = data["port"]
        self.server.child_process_id = data["pid"]


def bind_info_server():
    """Starts info server

    A port is requested at the OS
    """
    return ThreadedTCPServer((HOST, 0), RequestHandler)


class WaitFor(threading.Thread):
    def __init__(self, log_server):
        super().__init__()
        self.log_server = log_server
        self.return_value = None

    def run(self):
        self.log_server.timeout = SERVER_TIMEOUT
        child_process_id = None
        child_port_number = None

        for _ in range(SERVER_RETRY_COUNT):
            logger.debug("Wait for log server to start")
            self.log_server.handle_request()
            if (self.log_server.child_process_id is not None
                    and self.log_server.child_port_number is not None):
                child_process_id = self.log_server.child_process_id
                child_port_number = self.log_server.child_port_number
                logger.debug("Found numbers")
                break

        self.return_value = (child_process_id, child_port_number)
        return (child_process_id, child_port_number)


def wait_for_log_server(log_server):
    """ Wait for server to return port and process

    Server runs in a new process
    """
    log_server.timeout = SERVER_TIMEOUT
    child_process_id = None
    child_port_number = None

    for _ in range(SERVER_RETRY_COUNT):
        logger.debug("Wait for log server to start")
        log_server.handle_request()
        if (log_server.child_process_id is not None
                and log_server.child_port_number is not None):
            child_process_id = log_server.child_process_id
            child_port_number = log_server.child_port_number
            logger.debug("Found numbers")
            break

    return (child_process_id, child_port_number)


def start_process(filename, args=None):
    """ start a process """
    return start_python_script(filename, args, True, False)


def start_log_server(info_port):
    """Starts the log server and returns its Popen.

    The caller must keep this. Dropping it lets Python garbage-collect the
    handle while the process runs on -- which produces "ResourceWarning:
    subprocess N is still running" and leaves a listener behind after every
    QGIS session.
    """
    logger.debug("Start log server with info port %s", info_port)
    proc = start_process("listener_log.py", [str(info_port)])
    logger.debug("Log server started %s", proc)
    return proc


def start_children(log_port, count):
    """ Start a number of child processes which will log to the server """
    return_value = []
    for _ in range(count):
        return_value.append(start_process("sender.py", [str(log_port)]))
    return return_value


def initialize_servers():
    """Starts the log listener.

    Returns (pid, log port, Popen). The Popen is the reliable handle on the
    listener; the pid only arrives if the handshake succeeds, and is stale
    from then on.
    """
    info_server = bind_info_server()
    logger.debug("Info server bound to %s", info_server.server_address)
    info_server_port = info_server.server_address[1]
    proc = start_log_server(info_server_port)
    log_pid, server_log_port = wait_for_log_server(info_server)
    return (log_pid, server_log_port, proc)


if __name__ == '__main__':
    LOG_PID, SERVER_LOG_PORT, LOG_PROC = initialize_servers()

    # Start several child loggers
    CHILD_LOGGERS = start_children(SERVER_LOG_PORT, 3)

    # Wait till child loggers are closed
    while len(CHILD_LOGGERS) > 0:
        for child in CHILD_LOGGERS[:]:
            if child.poll() is not None:
                CHILD_LOGGERS.remove(child)
        time.sleep(1)
