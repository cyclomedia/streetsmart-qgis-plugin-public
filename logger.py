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

"""
Logging class
"""
import json
import logging
import os
import re
import struct
import tempfile
from logging.handlers import SocketHandler
from functools import wraps


FORMAT_STRING = '%(asctime)s %(levelname)s:%(name)s %(message)s'
CONSOLE_FORMAT_STRING = '%(message)s'

# Secret values to scrub from every log record.
#
# Credentials reach the log through several unrelated paths -- the settings
# getter logs each value it reads, the settings dict is logged whole, and the
# "initapi|{json}" command carries username and password and is logged verbatim
# by the command plumbing at three more points. Redacting any single call site
# leaves the others, so scrubbing happens centrally at the handler instead.
#
# Matching is by value, not by key name, so it works regardless of which code
# path formatted the message or what shape it was in.
_SECRETS = set()

# By-value matching cannot cover secrets this process has never read: the
# OAuth tokens the viewer renews arrive over the wire as JSON and are logged
# by the command plumbing on receipt, before anything gets a chance to
# register them. Those fields are therefore scrubbed by name as well.
_SECRET_JSON_FIELDS = re.compile(
    r'"(access_token|refresh_token|id_token|password)"\s*:\s*"[^"]*"')


def register_secret(value):
    """Registers a value to be redacted from all subsequent log output."""
    if isinstance(value, str) and len(value) >= 4:
        _SECRETS.add(value)


class _RedactSecretsFilter(logging.Filter):
    """Replaces registered secret values in formatted log messages."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:  # pylint: disable=broad-except
            return True
        redacted = message
        # register_secret runs on the GUI thread while background
    
        for secret in tuple(_SECRETS):
            if secret in redacted:
                redacted = redacted.replace(secret, "<redacted>")
        redacted = _SECRET_JSON_FIELDS.sub(r'"\1": "<redacted>"', redacted)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


_REDACT_FILTER = _RedactSecretsFilter()


def set_socket_port(port):
    """Adds a sockethandler to the root logger"""
    _add_sockethandler_if_necessary(port)


def get_logger_name(func):
    """Creates logger name"""
    if hasattr(func, "__class__"):
        class_name = func.__class__.__name__
    else:
        class_name = None

    module = func.__module__

    if class_name and class_name != "function":
        name = (module + "." + class_name + "." + func.__qualname__)
    else:
        name = (module + "." + func.__qualname__)

    return name


def log(level=logging.INFO, message=None, print_args=False,
        print_return=False):
    """Decorator log function """
    def logfunction(func):
        """ Decorator logs function enter and exit """
        @wraps(func)
        def fn_wrapper(*args, **kwargs):
            name = get_logger_name(func)
            logger = logging.getLogger(name)

            if func.__name__:
                logger.log(level, "Entering %s", func.__name__)
            else:
                logger.log(level, "Entering an unknown function")

            if message is not None:
                logger.log(level, message)

            if print_args:
                if args:
                    logger.log(level, "Positional parameters %s", args)
                if kwargs:
                    logger.log(level, "Named parameters %s", kwargs)

            return_value = func(*args, **kwargs)

            if print_return:
                logger.log(level, "Return value: %s", return_value)

            if func.__name__:
                logger.log(level, "Exiting %s", func.__name__)
            else:
                logger.log(level, "Leaving an unknown function")


            return return_value

        return fn_wrapper
    return logfunction


def _create_file_handler(file_name):
    """ Create file handler """
    file_handler = logging.FileHandler(file_name, mode='w')
    formatter = logging.Formatter(FORMAT_STRING)
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)
    return file_handler


def _create_console_handler():
    """ Create Console Handler """
    handler = logging.StreamHandler()
    formatter = logging.Formatter(CONSOLE_FORMAT_STRING)
    handler.setFormatter(formatter)
    handler.setLevel(logging.DEBUG)
    return handler


class JsonSocketHandler(SocketHandler):
    """SocketHandler that serializes log records as JSON instead of pickle.

    Pickle deserialization allows arbitrary code execution, so the log
    listener must never unpickle socket data (Bandit B301). JSON carries
    the same record dict safely. Must stay in sync with the JSON
    deserialization in listener_log.py.
    """

    def makePickle(self, record):
        if record.exc_info:
            # Side effect: caches the formatted traceback in record.exc_text
            self.format(record)
        d = dict(record.__dict__)
        d['msg'] = record.getMessage()
        d['args'] = None
        d['exc_info'] = None
        d.pop('message', None)
        data = json.dumps(d, default=str).encode('utf-8')
        return struct.pack('>L', len(data)) + data


def _create_socket_handler(port):
    """ Create Socket Handler """
    handler = JsonSocketHandler("localhost", port)
    handler.setLevel(logging.DEBUG)
    # it writes to disk via listener_log.py, and _add_sockethandler_if_necessary does not filter.
    
    handler.addFilter(_REDACT_FILTER)
    return handler


# Only the handlers this module attached, so unloading can detach exactly
# those and leave any other plugin's alone.
_own_handlers = []


def remove_handlers():
    """Detaches and closes the handlers this module added.

    Not logging.shutdown(): that closes every handler in the process --
    other plugins' included -- without detaching them, so the root logger
    still looks configured on the next load, nothing new gets added, and the
    plugin ends up logging into a closed socket for the rest of the session.
    """
    while _own_handlers:
        handler = _own_handlers.pop()
        logging.root.removeHandler(handler)
        try:
            handler.close()
        except (OSError, ValueError):
            pass


def _add_handlers(logger, port=None, file_name=None):
    """Adds handlers."""
    added = []
    if port is None:
        if file_name:
            added.append(_create_file_handler(file_name))
        added.append(_create_console_handler())
    if port is not None:
        added.append(_create_socket_handler(port))

    for handler in added:
        logger.addHandler(handler)
        _own_handlers.append(handler)

    # Must go on the handlers, not on the logger. A logger's filters only apply
    # to records created through that logger; records propagated up from child
    # loggers (settings.*, command_handler.*, ...) skip ancestor filters
    # entirely and are only seen by ancestor *handlers*. Nearly all credential
    # leakage comes from child loggers, so filtering the root logger would
    # catch almost none of it.
    for handler in logger.handlers:
        if _REDACT_FILTER not in handler.filters:
            handler.addFilter(_REDACT_FILTER)


def _add_sockethandler_if_necessary(port=None):
    """Adds sockethandler if there is no sockethandler already."""
    for handler in logging.root.handlers:
        if isinstance(handler, SocketHandler):
            break
    else:
        if port is not None:
            handler = _create_socket_handler(port)
            logging.root.addHandler(handler)
            _own_handlers.append(handler)


def _add_handlers_if_necessary(port, filename):
    """Adds handlers to the root logger."""
    if not logging.root.handlers:
        _add_handlers(logging.root, port, filename)
    else:
        _add_sockethandler_if_necessary(port)


# Top-level package of this module: "street_smart" inside QGIS, "" when this
# file runs in one of the plugin's own subprocesses (viewer, login window,
# log listener), where it is imported as the top-level module "logger".
_PACKAGE = __name__.rpartition(".")[0]


def _enable_debug_level():
    """Lets the plugin's own DEBUG records through.

    Inside QGIS, only on the plugin's package logger: setting the root
    logger to DEBUG (as this used to) switched every logger in QGIS's Python
    -- other plugins, urllib3, ... -- to DEBUG, slowing QGIS down and
    filling the plugin's log with their output. In the plugin's own
    subprocesses the root logger is theirs alone, so it stays as before.
    """
    if _PACKAGE:
        logging.getLogger(_PACKAGE).setLevel(logging.DEBUG)
    else:
        logging.root.setLevel(logging.DEBUG)


class Logger():  # pylint: disable=too-few-public-methods
    """Logger Class"""

    def __init__(self, name, port=None, level=logging.DEBUG,
                 filename=None):
        _add_handlers_if_necessary(port, filename)
        _enable_debug_level()
        logger = logging.getLogger(name)
        logger.setLevel(level)

        self._logger = logger

    def get(self):
        """ Return the logger """
        return self._logger
