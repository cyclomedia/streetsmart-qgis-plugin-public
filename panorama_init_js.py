# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2019-2026 Merkator B.V. <info@merkator.com>
# Copyright (C) 2026 Cyclomedia Technology B.V.
#
# Derived in 2026 from the original CEF viewer's page-script
# generator for the Qt6 / QGIS 4 port; see CHANGES.md.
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

"""Street Smart API initialisation JavaScript.

Extracted verbatim from the CEF viewer's PanoramaViewer.generate_init_javascript
so the Qt viewer can reuse it unchanged. It emits plain JavaScript and calls the
js_* globals that the bridge shim installs, so it is engine-agnostic.
"""
import json


def generate_init_javascript(settings):
    """Generate JavaScript code to initialize Street Smart API.

    This mimics the approach from the working example where JavaScript
    is injected after the page loads.

    Args:
        settings: Dict with userSettings, addressSettings, configSettings

    Returns:
        String containing JavaScript code
    """

    user_settings = settings.get('userSettings', {})
    address_settings = settings.get('addressSettings', {})
    config_settings = settings.get('configSettings', {})
    oauth_user = user_settings.get('oauthUser')
    oauth_storage_key = user_settings.get('oauthStorageKey') or ''

    # Prepare values for injected JavaScript (matching standalone example)
    login_oauth = bool(user_settings.get('useOAuth'))
    client_id = user_settings.get('clientId', '') or ''
    api_key = user_settings.get('apiKey', '') or ''
    username = user_settings.get('username', '') or ''
    password = user_settings.get('password', '') or ''
    srs_code = config_settings.get('srs', '') or ''
    locale = config_settings.get('locale', '') or ''
    config_url = config_settings.get('configUrl', '') or ''
    display_units = config_settings.get('displayUnits') or 'default'
    address_locale = address_settings.get('locale', 'en') or 'en'
    address_database = address_settings.get('database', 'Nokia') or 'Nokia'

    def js_string(value):
        return json.dumps(value if value is not None else "")

    if login_oauth:
        # No redirect URIs: the API derives them from its own location, and
        # those are the ones registered with the identity provider.
        #
        # loginOauthSilentOnly keeps init() from falling back to a login
        # popup. That fallback cannot work in the OS-native webview host
        # (window.open returns null there and the URL escapes to the system
        # browser), and it must not be needed: the session below is seeded
        # from the login in the settings dialog, which turns the API's
        # signinSilent into a refresh-token exchange.
        auth_lines = f"""
            loginOauth: true,
            clientId: {js_string(client_id)},
            doOAuthLogoutOnDestroy: false,
            loginOauthSilentOnly: true,
        """
    else:
        auth_lines = f"""
            loginOauth: false,
            username: {js_string(username)},
            password: {js_string(password)},
        """

    # The API swallows every sign-in failure: init() calls signinSilent(),
    # and its .catch() only console.logs the reason before carrying on to
    # initApp, which then fails with the unhelpful "initApp action called when
    # app is not logged in". The real reason -- refresh refused, account
    # without the accountid claim, no session cookie -- is in that one
    # console line, and no viewer host captures console output on every
    # platform. So the page forwards it to QGIS itself.
    if login_oauth:
        diagnostics_js = """
            (function () {
                if (window.__ssOauthDiagnostics) { return; }
                window.__ssOauthDiagnostics = true;
                var sent = 0;
                var report = function (text) {
                    try {
                        if (sent >= 40) { return; }   // never flood the wire
                        sent++;
                        // Tokens travel through these messages; a JWT is
                        // recognisable and has no business in a log file.
                        var safe = String(text)
                            .replace(/eyJ[A-Za-z0-9_.\\-]{20,}/g, '<token>')
                            .slice(0, 500);
                        if (typeof js_oauth_diagnostic === 'function') {
                            js_oauth_diagnostic(safe);
                        }
                    } catch (e) { /* nothing left to report with */ }
                };
                window.__ssOauthReport = report;
                var interesting = /signin|sign-in|oauth|logged in|login|token|account/i;
                ['log', 'warn', 'error'].forEach(function (level) {
                    var original = console[level];
                    console[level] = function () {
                        try {
                            var text = Array.prototype.map.call(arguments,
                                function (item) {
                                    if (item instanceof Error) {
                                        return item.message;
                                    }
                                    if (item && typeof item === 'object') {
                                        try { return JSON.stringify(item); }
                                        catch (e) { return String(item); }
                                    }
                                    return String(item);
                                }).join(' ');
                            if (interesting.test(text)) {
                                report(level + ': ' + text);
                            }
                        } catch (e) { /* never break the page for a log */ }
                        return original.apply(console, arguments);
                    };
                });
            })();
        """
    else:
        diagnostics_js = ""

    if login_oauth and oauth_storage_key and oauth_user:
        # Seeded into sessionStorage under oidc-client's own key
        # ("oidc." prefix + "user:<authority>:<client id>"), so
        # UserManager._loadUser() finds a user with a refresh token and
        # signinSilent() renews from it instead of opening a popup or
        # relying on a third-party cookie in a hidden iframe.
        #
        # The watcher hands rotated tokens back to QGIS: the identity server
        # invalidates a refresh token once it has been used, so after the
        # first renew in here, the copy QGIS keeps for the WFS layer is the
        # spent one unless it is told about the new one.
        account_claim = ("http://schemas.cyclomedia.com/ws/atlas/2013/12/"
                         "identity/claims/accountid")
        session_js = f"""
            var ssOauthKey = {js_string(oauth_storage_key)};
            var ssOauthUser = {json.dumps(json.dumps(oauth_user))};
            try {{
                window.sessionStorage.setItem(ssOauthKey, ssOauthUser);
                var ssSeeded = window.sessionStorage.getItem(ssOauthKey);
                var ssProfile = JSON.parse(ssOauthUser).profile || {{}};
                window.__ssOauthReport(
                    'seeded=' + (ssSeeded === ssOauthUser) +
                    ' key=' + ssOauthKey +
                    ' hasAccountClaim=' +
                    (ssProfile[{js_string(account_claim)}] !== undefined) +
                    ' sub=' + ssProfile.sub);
            }} catch (e) {{
                console.error('Could not seed the OAuth session:', e);
            }}
            if (!window.__ssOauthWatcher) {{
                window.__ssOauthWatcher = true;
                var ssOauthLast = ssOauthUser;
                window.__ssSyncOauthUser = function () {{
                    try {{
                        var current = window.sessionStorage.getItem(ssOauthKey);
                        if (current && current !== ssOauthLast) {{
                            ssOauthLast = current;
                            if (typeof js_oauth_user === 'function') {{
                                js_oauth_user(current);
                            }}
                        }}
                    }} catch (e) {{
                        console.error('OAuth session watcher failed:', e);
                    }}
                }};
                // Init itself rotates the token, so a 30-second first poll
                // loses the replacement whenever the window is closed soon
                // after opening. Promise callbacks below perform an immediate
                // sync; this short poll covers later automatic renewals.
                setInterval(window.__ssSyncOauthUser, 1000);
                window.addEventListener('pagehide',
                    window.__ssSyncOauthUser);
                window.addEventListener('beforeunload',
                    window.__ssSyncOauthUser);
            }}
        """
    else:
        session_js = ""

    js_code = f"""
        console.log('=== LoadHandler JavaScript START ===');
        console.log('Current URL:', window.location.href);
        console.log('typeof StreetSmartApi:', typeof StreetSmartApi);
        console.log('window.streetSmartInitialized:', window.streetSmartInitialized);

        // Safety check: Only initialize if StreetSmartApi is available
        // This prevents errors if this code runs in OAuth popup windows
        if (typeof StreetSmartApi === 'undefined') {{
            console.log('StreetSmartApi not available (probably OAuth popup), skipping initialization');
        }} else if (window.streetSmartInitialized === true) {{
            console.log('StreetSmartApi already initialized, skipping duplicate initialization');
        }} else {{
            // Mark that we're initializing to prevent duplicate init calls
            window.streetSmartInitialized = true;
            console.log('Set window.streetSmartInitialized = true');

{diagnostics_js}
{session_js}
            var domElement = document.createElement('div');
            domElement.setAttribute('id', 'streetsmart-api-container');
            domElement.setAttribute('style', 'width:100%;height:100%;position:absolute;top:0px;left:0px');
            document.body.appendChild(domElement);
            console.log('DOM element created and appended');

            var initOpts = {{
                targetElement: domElement,
{auth_lines}
                apiKey: {js_string(api_key)},
                srs: {js_string(srs_code)},
                locale: {js_string(locale)},
                addressSettings: {{
                    locale: {js_string(address_locale)},
                    database: {js_string(address_database)}
                }}
            }};

            console.log('About to call StreetSmartApi.init() - with OAuth it signs in silently from the seeded session, never a popup...');
            console.log('window.location.origin:', window.location.origin);
            console.log('window.location.href:', window.location.href);
            console.log('Calling StreetSmartApi.init()...');
            StreetSmartApi.init(initOpts).then(
                function() {{
                    if (window.__ssSyncOauthUser) {{
                        window.__ssSyncOauthUser();
                    }}
                    console.log('Api: init: success!');

                    // Units measurements are shown in: 'default' (the unit of
                    // the SRS), 'm' or 'ft'. An API version without this
                    // option, or a refused value, must not stop the viewer.
                    window.setDisplayUnits = function(units) {{
                        try {{
                            StreetSmartApi.Settings.setUnitPreference(units);
                        }} catch (e) {{
                            console.warn('Could not set the display units:', e);
                        }}
                    }};
                    window.setDisplayUnits({js_string(display_units)});

                    // Initialize overlay layers array
                    window.overlayLayers = [];

                    // Helper function to create cone string for viewer position
                    window.coneString = function(panoramaViewer) {{
                        // Safety check: panoramaViewer can be null during unmount
                        if (!panoramaViewer) {{
                            console.warn('coneString called with null panoramaViewer');
                            return null;
                        }}
                        try {{
                            var rotation = panoramaViewer.getOrientation().yaw;
                            var x = panoramaViewer.getRecording().xyz[0];
                            var y = panoramaViewer.getRecording().xyz[1];
                            var z = panoramaViewer.getRecording().xyz[2];
                            var id = panoramaViewer.getRecording().id;
                            var srs = panoramaViewer.getRecording().srs;
                            var r = panoramaViewer.getViewerColor()[0];
                            var g = panoramaViewer.getViewerColor()[1];
                            var b = panoramaViewer.getViewerColor()[2];
                            var a = panoramaViewer.getViewerColor()[3] * 255;
                            return [id, x, y, z, srs, rotation, r, g, b, a].toString();
                        }} catch (e) {{
                            console.warn('Error in coneString:', e);
                            return null;
                        }}
                    }};

                    // Initialize event handlers for panorama viewer.
                    // Called after every openPanorama. Each handler is
                    // registered once per object: with replace:true the API
                    // usually hands back the same viewer, and registering
                    // again on every map click made each view turn send one
                    // cone (and measurement) message per click so far.
                    window.__ssSendCone = function() {{
                        if (typeof js_cone === 'function' && window.panoramaViewer) {{
                            var coneData = window.coneString(window.panoramaViewer);
                            if (coneData) {{
                                js_cone(coneData);
                            }}
                        }}
                    }};
                    window.initEvents = function() {{
                        if (!window.__ssMeasureEventsSet) {{
                            window.__ssMeasureEventsSet = true;
                            console.log("Setting up measurement events");
                            StreetSmartApi.on(StreetSmartApi.Events.measurement.MEASUREMENT_CHANGED, function(e) {{
                                if (typeof js_measure === 'function') {{
                                    js_measure(JSON.stringify(e.detail.activeMeasurement));
                                }}
                            }});
                        }}

                        var viewer = window.panoramaViewer;
                        if (!viewer || viewer.__ssViewEventsSet) {{
                            return;
                        }}
                        viewer.__ssViewEventsSet = true;
                        console.log("Setting up view events");
                        viewer.on(StreetSmartApi.Events.panoramaViewer.VIEW_CHANGE,
                                  window.__ssSendCone)
                              .on(StreetSmartApi.Events.panoramaViewer.VIEW_LOAD_END,
                                  window.__ssSendCone);
                    }};

                    // Open panorama at specified point
                    window.openPanorama = function(point) {{
                        console.log('openPanorama called with:', point);
                        point = JSON.parse(point);
                        StreetSmartApi.open(point.point, {{
                            viewerType: [StreetSmartApi.ViewerType.PANORAMA],
                            srs: point.crs,
                            panoramaViewer: {{ replace: true }},
                        }}).then(
                            function(result) {{
                                if (result && result[0]) {{
                                    for (let i = 0; i < result.length; i++) {{
                                        console.log('Opened a panorama viewer through API!', result[i]);
                                        if(result[i].getType() === StreetSmartApi.ViewerType.PANORAMA) {{
                                            window.panoramaViewer = result[i];
                                            window.initEvents();
                                        }}
                                    }}
                                }}
                            }}
                        ).catch(
                            function(reason) {{
                                console.error('Error opening panorama viewer: ' + reason);
                            }}
                        );
                    }};

                    // Get current measurement (obsolete but kept for compatibility)
                    window.getMeasure = function() {{
                        console.log("getMeasure called");
                        var activeMeasure = StreetSmartApi.getActiveMeasurement(window.panoramaViewer);
                        console.log(activeMeasure);
                    }};

                    // Start measurement mode
                    window.startMeasure = function(geometryType) {{
                        var measurementtype = '';
                        if (geometryType == 'point') {{
                            measurementtype = StreetSmartApi.MeasurementGeometryType.POINT;
                        }} else if (geometryType == 'polyline') {{
                            measurementtype = StreetSmartApi.MeasurementGeometryType.LINESTRING;
                        }} else if (geometryType == 'polygon') {{
                            measurementtype = StreetSmartApi.MeasurementGeometryType.POLYGON;
                        }}

                        if (measurementtype == '') {{
                            StreetSmartApi.startMeasurementMode(window.panoramaViewer);
                        }} else {{
                            StreetSmartApi.startMeasurementMode(window.panoramaViewer, {{geometry: measurementtype}});
                        }}
                    }};

                    // Stop measurement mode
                    window.stopMeasure = function() {{
                        StreetSmartApi.stopMeasurementMode();
                    }};

                    // Remove all overlay layers
                    window.removeOverlay = function() {{
                        var len = window.overlayLayers.length;
                        for (var i = 0; i < len; i++) {{
                            StreetSmartApi.removeOverlay(window.overlayLayers[i].id);
                        }}
                        window.overlayLayers = [];
                    }};

                    // Add overlay layer
                    window.addOverlay = function(geojson, name, srs, sldText, color) {{
                        console.log("Adding overlay:", name);
                        var options = {{
                            "geojson": JSON.parse(geojson),
                            "visible": true,
                            "id": '',
                        }};
                        if (name !== undefined && name !== "") {{
                            options.name = name;
                        }}
                        if (srs !== undefined && srs !== "") {{
                            options.sourceSrs = srs;
                        }}
                        if (sldText !== undefined && sldText !== "") {{
                            options.sldXMLtext = sldText;
                        }}
                        if (color !== undefined && color !== "") {{
                            options.color = color;
                        }}
                        try {{
                            window.overlayLayers.push(StreetSmartApi.addOverlay(options));
                        }} catch (e) {{
                            console.error('Error adding overlay:', e);
                        }}
                    }};

                    // NB: window.open is deliberately NOT aliased to
                    // openPanorama here. It used to be, which replaced the
                    // browser's popup factory -- the very thing OAuth and any
                    // other API popup needs. The "open" command now calls
                    // openPanorama directly (command_handler.js_open).

                    // Notify Python that initialization is complete
                    if (typeof js_initialized === 'function') {{
                        js_initialized();
                    }}
                }},
                function(err) {{
                    // Silent sign-in can successfully rotate the token before
                    // a later, unrelated initialization step fails.
                    if (window.__ssSyncOauthUser) {{
                        window.__ssSyncOauthUser();
                    }}
                    console.error('Api: init: failed. Error: ', err);
                    // Reset flag on failure so user can try again
                    window.streetSmartInitialized = false;
                    if (window.__ssOauthReport) {{
                        window.__ssOauthReport('init failed: ' + err);
                    }}
                    var advice = String(err).indexOf('not logged in') >= 0
                        ? '\\n\\nThe Street Smart API would not accept the '
                          + 'login. Open the Street Smart settings and log in '
                          + 'again; the QGIS log has the reason.'
                        : '';
                    alert('Api Init Failed: ' + err + advice);
                }}
            );
        }}
    """

    return js_code
