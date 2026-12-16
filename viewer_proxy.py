# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2026 Cyclomedia Technology B.V.
#
# Added in 2026 for the Qt6 / QGIS 4 port; see CHANGES.md.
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

"""Proxy configuration for the standalone Street Smart browser processes.

QGIS owns the proxy settings, but the panorama and OAuth windows run in a
different process and use a different network stack.  The parent serializes
the effective QGIS proxy as command-line switches; this module applies those
switches to WebView2 on Windows and WKWebView on macOS.
"""
import logging
import os
import sys
from urllib.parse import urlsplit


def add_proxy_arguments(parser):
    """Adds the viewer's common proxy command-line arguments to ``parser``."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--no-proxy-server", action="store_true",
                       help="do not use a proxy server")
    group.add_argument("--proxy-auto-detect", action="store_true",
                       help="use the operating system proxy configuration")
    group.add_argument("--proxy-server", help="explicit HTTP/SOCKS proxy")
    group.add_argument("--proxy-pac-url", help="proxy auto-config URL")
    parser.add_argument("--proxy-bypass-list", default="localhost",
                        help="semicolon-separated proxy exclusions")


def proxy_server_parts(server):
    """Returns ``(scheme, host, port)`` for a Chromium-style proxy value."""
    if not server:
        return "", "", 0
    value = server.strip()
    parsed = urlsplit(value if "://" in value else "http://" + value)
    try:
        port = parsed.port or (1080 if parsed.scheme.startswith("socks")
                               else 80)
    except ValueError:
        return parsed.scheme.lower(), parsed.hostname or "", 0
    return parsed.scheme.lower(), parsed.hostname or "", port


def proxy_bypass_entries(value):
    """Normalizes the semicolon-separated Chromium proxy bypass list."""
    if not value:
        return []
    return [entry.strip() for entry in value.split(";") if entry.strip()]


def _chromium_switches(args):
    switches = []
    if getattr(args, "no_proxy_server", False):
        switches.append("--no-proxy-server")
    if getattr(args, "proxy_auto_detect", False):
        switches.append("--proxy-auto-detect")
    if getattr(args, "proxy_server", None):
        switches.append("--proxy-server={}".format(args.proxy_server))
    if getattr(args, "proxy_pac_url", None):
        switches.append("--proxy-pac-url={}".format(args.proxy_pac_url))
    if getattr(args, "proxy_bypass_list", None):
        switches.append("--proxy-bypass-list={}".format(
            args.proxy_bypass_list))
    return switches


def _apply_webview2_proxy(args):
    switches = _chromium_switches(args)
    if not switches:
        return
    existing = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
    merged = (existing + " " if existing else "") + " ".join(switches)
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = merged
    logging.info("WebView2 browser arguments: %s", merged)


def _apply_wkwebview_proxy(args):
    """Applies an explicit QGIS proxy to WKWebView's persistent data store."""
    server = getattr(args, "proxy_server", None)
    if not server:
        if getattr(args, "no_proxy_server", False):
            logging.info("WKWebView has no per-view direct-only mode; using "
                         "the macOS system proxy policy")
        return

    scheme, host, port = proxy_server_parts(server)
    if not host or not port:
        logging.error("Invalid WKWebView proxy server %r", server)
        return
    try:
        import Network  # pylint: disable=import-outside-toplevel
        import WebKit  # pylint: disable=import-outside-toplevel
    except ImportError:
        logging.exception("macOS proxy support requires "
                          "pyobjc-framework-Network")
        return

    store = WebKit.WKWebsiteDataStore.defaultDataStore()
    setter = getattr(store, "setProxyConfigurations_", None)
    if setter is None:
        logging.warning("This macOS WebKit version cannot apply the explicit "
                        "QGIS proxy; using the system proxy policy")
        return

    endpoint = Network.nw_endpoint_create_host(
        host.encode("utf-8"), str(port).encode("ascii"))
    if scheme.startswith("socks"):
        config = Network.nw_proxy_config_create_socksv5(endpoint)
    else:
        config = Network.nw_proxy_config_create_http_connect(endpoint, None)
    Network.nw_proxy_config_set_failover_allowed(config, False)
    for domain in proxy_bypass_entries(
            getattr(args, "proxy_bypass_list", "")):
        Network.nw_proxy_config_add_excluded_domain(
            config, domain.encode("utf-8"))
    setter([config])
    logging.info("WKWebView proxy: %s://%s:%s (bypass: %s)",
                 scheme, host, port,
                 getattr(args, "proxy_bypass_list", ""))


def apply_webview_proxy(args):
    """Applies parsed proxy arguments before pywebview creates its backend."""
    if sys.platform == "win32":
        _apply_webview2_proxy(args)
    elif sys.platform == "darwin":
        _apply_wkwebview_proxy(args)
    else:
        switches = _chromium_switches(args)
        if switches:
            logging.info("Proxy switches %s are not supported by this "
                         "pywebview backend", switches)


def apply_qt_proxy(args):
    """Applies parsed proxy arguments to QtWebEngine's network context."""
    from PyQt6.QtNetwork import (QNetworkProxy,  # pylint: disable=import-outside-toplevel
                                 QNetworkProxyFactory)

    if getattr(args, "no_proxy_server", False):
        QNetworkProxy.setApplicationProxy(
            QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        return
    if getattr(args, "proxy_auto_detect", False):
        QNetworkProxyFactory.setUseSystemConfiguration(True)
        return
    server = getattr(args, "proxy_server", None)
    if not server:
        return
    scheme, host, port = proxy_server_parts(server)
    if not host or not port:
        logging.error("Invalid QtWebEngine proxy server %r", server)
        return
    proxy_type = (QNetworkProxy.ProxyType.Socks5Proxy
                  if scheme.startswith("socks")
                  else QNetworkProxy.ProxyType.HttpProxy)
    QNetworkProxy.setApplicationProxy(
        QNetworkProxy(proxy_type, host, port))
    logging.info("QtWebEngine proxy: %s://%s:%s", scheme, host, port)
