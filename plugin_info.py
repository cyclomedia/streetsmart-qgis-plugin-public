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

"""Plugin identity read from metadata.txt -- the single source of truth.

Deliberately free of qgis imports so the viewer subprocesses can use it too.
"""
import configparser
import functools
import os

_METADATA = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "metadata.txt")


@functools.lru_cache(maxsize=1)
def _general():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(_METADATA, encoding="utf-8")
        return dict(parser["general"])
    except (configparser.Error, KeyError, OSError):
        return {}


def plugin_version():
    """Returns the plugin version from metadata.txt, e.g. '4.2.0'."""
    return _general().get("version", "").strip() or "unknown"
