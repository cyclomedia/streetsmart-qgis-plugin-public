# Modification notice

Street Smart for QGIS is free software released under the GNU General Public
License, version 3 (see [LICENSE](LICENSE)).

This distribution is a **modified version** of the Street Smart QGIS plugin.
Section 5(a) of the GPL requires modified versions to carry prominent notices
stating that they were changed, and the date of each change. Those changes are
listed below; per-file notices in the source repeat the year and point here.

---

## 4.2.2 — 2026-12-30

**Display units.** Settings > Configuration has a new "Display units" option:
the default unit of the selected SRS, meter or feet. It sets the units the
panorama viewer shows measurements in, through the Street Smart API's
`Settings.setUnitPreference`, and also applies to a viewer that is already
open.

## 4.2.1 — 2026-12-17

**Plugin repository metadata.** `metadata.txt` no longer carries the
deprecated `supportsQt6` flag; QGIS 4 support is declared by
`qgisMaximumVersion=4.99.99` alone, as the QGIS plugin repository requires.
The contact address is now info@cyclomedia.com.

**Security scan hygiene.** Three lines the QGIS plugin repository's Bandit
scan reported as findings were changed. None of them was an actual
vulnerability. The name of the viewer channel's environment-variable constant
is now `CHANNEL_AUTH_ENV` (the variable itself is still
`STREETSMART_CHANNEL_TOKEN`). The OAuth token type `"Bearer"` is now a named
constant. The macOS viewer launcher in the user's Application Support folder
is made executable for its owner only (`0o700` instead of `0o755`).

**macOS Dock name.** With a python.org Python the viewer was labelled
"Python" in the Dock instead of "Street Smart". The launcher copied into the
generated `Street Smart.app` was re-signed in place, where `codesign` treats
it as the bundle's main executable and signs the whole bundle, which fails
on the bundle's `pyvenv.cfg`. The unsigned copy was then killed at start,
and the plugin fell back to plain Python. The copy is now signed outside the
bundle and then moved in, and is re-signed only when the base Python's
launcher changes.

## 4.2.0 — 2026-11-12

**Linux viewer on machines without a GPU.** The panorama viewer stayed white
on virtual machines without 3D acceleration and other systems that only have
a software OpenGL renderer (Mesa llvmpipe). Chromium blocklists WebGL there,
and its frame hand-over to Qt (dma-buf) cannot work without a GPU. The viewer
now detects a software renderer at startup and adds `--ignore-gpu-blocklist
--disable-gpu-compositing` automatically. Machines with a real GPU, Windows
and macOS are unaffected.

**OAuth client id.** Installs that saved the client id used up to 4.0.0
(`b3365053-…`) are moved to the current one (`5e2fcee5-…`) once; such users
are asked to sign in again. Custom client ids are left alone.

**Clean-up.** One version number everywhere (About tab, Help tooltip, macOS
viewer bundle — all read from `metadata.txt`); remaining Dutch messages
translated; a hard-coded Windows QGIS path removed from the measurement code;
debug `print()` calls in the QGIS-side code replaced by logging; the "Something
happenend" overlay message now shows the actual error; added `package.py` to
build the plugin zip on any platform.

**Toolbar buttons.** Buttons are now greyed out until they can be used: "Select
Cyclorama point" until a CycloMedia Recording layer is in the project (however
it got there), "Add Overlay" and "Start Measure" while no panorama viewer is
open.

**Map and cone.** The map no longer re-centres and redraws on every turn of the
panorama; it re-centres only when the viewer moves to a different recording,
and the cone updates without re-rendering every layer.

**Settings.** Saving now writes only the settings that changed, and never
QGIS's own proxy and language keys. The "Use
default" checkboxes store true/false and load back correctly. The viewer
follows QGIS's actual UI language on Linux and macOS too, and the plugin no
longer fails to load when QGIS has no language saved. The Advanced
Configuration precision filter is saved across restarts and its query is
grouped correctly (it let expired recordings back in).

**Viewer messaging and stability.**
- Overlays are sent as JSON, so attribute values or styles containing `__`
  and layer names containing `/` arrive intact.
- Commands that arrive before the viewer is ready now run in order.
- The viewer page no longer adds another set of event handlers on every map
  click, which multiplied cone and measurement messages.
- QGIS no longer starts a new zero-delay polling loop and command server per
  viewer open.
- Improved how the viewer waits for its local web server.
- Unloading or reloading the plugin now removes the toolbar, stops its timers
  and server, and disconnects it from QGIS.

**Removed.** The developer-only "Synchronize Measurements" menu entry and the
legacy compiled icon file it used (`resources.py`).

**Loading window.** Opening the panorama viewer now shows the Cyclomedia logo
with a progress bar and percentage until the panorama is on screen. The bar
follows the viewer's real start-up steps (process started, page loaded,
signed in, panorama drawn). If the viewer dies or hangs while starting, the
window closes and QGIS says so.

**Faster viewer start.** The browser-engine check that ran before every
viewer open and every login (freezing QGIS for 1-3 seconds) now runs once in
the background when QGIS starts, and again only after a failed start.

**Browser profile location.** The viewer's and login window's browser profile
(cookies, cache) moved out of the plugin folder to the per-user data folder:
`%LOCALAPPDATA%\streetsmart-qgis` on Windows, `~/Library/Application
Support/streetsmart-qgis` on macOS, `~/.local/share/streetsmart-qgis` on
Linux. It survives plugin upgrades and works when the plugin is installed
read-only. The sign-in itself was already kept in the QGIS settings.

**Linux.** The "QtWebEngine missing" message now names the right package for
Ubuntu/Debian, Fedora and Arch.

**Reinstalling without restarting QGIS.** Removing and reinstalling (or
upgrading) the plugin in a running QGIS left the toolbar with only some of its
buttons until QGIS was restarted: QGIS handed the new plugin stale copies of
most command modules. The plugin now discards those before loading its
commands, so no restart is needed.

**Sign-in without Offline Access.** If "Offline Access" is unticked on the
identity server's permission page, the sign-in ends within the hour and does
not survive a QGIS restart. The plugin now says so right after signing in,
instead of leaving the user to find out later.

**Security.**
- The command channel between QGIS and the panorama viewer now uses a
  per-session secret.
- The plugin no longer switches all of QGIS's Python logging to DEBUG, only
  its own loggers.
- Log files moved from fixed names in the shared temp folder to the per-user
  `logs` folder (`%LOCALAPPDATA%\streetsmart-qgis\logs` on Windows,
  `~/Library/Application Support/streetsmart-qgis/logs` on macOS,
  `~/.local/share/streetsmart-qgis/logs` on Linux).
- Linux viewer: the QGIS bridge is only available to the main page, no longer
  to embedded third-party frames.

**Sign-in through QGIS's network settings.** Signing in, renewing the
session and looking up the account now go through QGIS's own network stack
instead of Python's `urllib`, so they use the proxy (including authenticated
proxies), SSL settings and company certificates configured in QGIS. Before,
sign-in could fail behind a corporate proxy or SSL inspection while the map
layers worked. QGIS keeps repainting while these requests wait, the answers
are never stored in QGIS's network cache, and a session renewal can no longer
be started twice at once.

**Credential handling.** The recording layer no longer carries credentials in
its data source; the plugin applies them to each request to the recording
service, as with OAuth. Projects created with earlier versions are updated
when opened.

**Internal clean-up (no change in behaviour or appearance).**
- Removed code nothing used: the hidden proxy and language parts of the
  settings dialog, an empty model class, leftovers of the former CEF browser.
- Removed the `script/` folder (copies of React, React DOM, OpenLayers and
  Lodash that no part of the plugin loaded) and unused images and a template
  file from `i18n/`; THIRD_PARTY_LICENSES.md now states that no third-party
  code is bundled, and the About tab and `metadata.txt` say the same.
- Re-compressed a help screenshot without changing a pixel (921 KB to 753 KB).
- Split `street_smart.py` into `abstract_command.py`, `button_state.py`,
  `viewer_messaging.py` and `viewer_engine.py`; the code was moved, not
  rewritten, and `street_smart.py` still provides every name it did before.
- Stopped logging every settings read, cone update and overlay payload at
  function level, which made the debug log large.
- Moved the unit tests out of the plugin modules into `tests/`, together with
  the checks used to verify each change in 4.2; `tests/run_tests.py` runs
  them all against the built zip. The tests are not shipped.
- Replaced the developer diaries with `ARCHITECTURE.md` (not shipped).
- Corrected the macOS requirement in `metadata.txt`: the viewer needs Python
  3.10 or newer, not 3.9.

**QGIS 3.44 LTR supported again.** The plugin runs on QGIS 3.44 LTR, whose
normal installers use Qt5, as well as on QGIS 4.x (Qt6), from one code base.
The code that runs inside QGIS now loads Qt through QGIS's own `qgis.PyQt`
layer instead of PyQt6 directly. On QGIS 4 that layer is PyQt6 itself, so
nothing changes there. One Qt6-only expression in the settings dialog
(reading a checkbox state) was made portable; under Qt5 it would have closed
QGIS. Helper processes started by a Qt5 QGIS no longer load QGIS's Python
bindings, so the Linux viewer (PyQt6) never has QGIS's Qt5 loaded alongside
it. `metadata.txt` declares QGIS 3.44 to 4.x and `supportsQt6`. The Linux
viewer still uses PyQt6 QtWebEngine under QGIS 3.44 (there is no Qt5 version
of the viewer); Windows and macOS are unaffected, since their viewer does not
use Qt. The tests run on both QGIS versions, and a new test covers the cone,
overlay, measurement and settings-dialog code paths in a real QGIS.

**Translations.** Dutch and German are up to date again: new and changed
messages are translated, texts of removed features dropped, and the German
help tooltip no longer contains a Dutch word. The loading window's error
messages are now translatable. The GPL licence text itself (Agreement tab)
stays in its official English version.

**Licensing and naming.** Source files are licensed under the GNU General
Public License version 3. Copyright is held by Merkator B.V., who originally
developed the plugin, together with Cyclomedia Technology B.V. for versions
4.0.0 and above; the notices in the source files, the About tab, NOTICE.md,
README.md and `metadata.txt` say so. User-facing text uses the product name
"Street Smart" (plugin name, menu, settings, documentation and translations).

**Review follow-up.** Messages to the panorama viewer are logged by command
name only, and a failed viewer script call no longer logs part of the script.
Reloading the recording layer after a sign-in change is guarded, so an error
there is logged instead of reaching Qt (which closes QGIS 3.44). Add Overlay
and Start Measure are greyed out again when the viewer fails to start or the
browser engine is unavailable. The loading window no longer reports a viewer
as stopped while its process is still being started. Help pages corrected
(Python Package Index access on macOS, no proxy or height settings in the
dialog) and the 4.1.0 entry added to the release notes.

**Release 4.2.0.** Version set to 4.2.0 in `metadata.txt` (Plugin Manager
changelog added). The bundled help pages and `release_notes.md` updated for
this release: QGIS 3.44 LTR support, the Python 3.10 requirement on macOS,
PyQt6 Qt WebEngine on Linux, per-user log location, disabled toolbar buttons,
the loading window, measurement messages, and credential-free projects. The
"toolbar missing after installation" known issue was removed, as reinstalling
no longer needs a restart.

## 4.1.0 — 2026-09-16

A round of fixes and small features on top of the 4.0.0 port, carried out by
Cyclomedia Technology B.V. during 2026-09.

**Street Smart API.** Bumped from v25.7 to v26.3 (the actual latest version;
v26.3.1 does not exist), with a new OAuth client id registered for the v26.3
redirect URI. The oidc-client internals this plugin's OAuth code depends on
(scope, the protocol-claims filter list, the account-id claim, the
no-access error string, the login/logout/direct-loading pages) were verified
byte-identical between the two versions before switching.

**Measurements.** Fixed two bugs where a measurement was silently lost: a
layer without a Z dimension rejected the whole feature on commit instead of
storing it without height, and the Height tool's vertical-line measurements
were discarded as degenerate (a perfectly vertical line has zero planar
length). Both now save correctly; a dismissible one-time message tells the
user when a layer's missing Z dimension caused the height to be dropped.

**User feedback.** Two previously-silent failure paths now show a message in
the QGIS message bar instead of nothing: drawing a measurement in the viewer
without first arming "Start Measure" in QGIS, and drawing a shape that
doesn't match the active layer's geometry type.

**Toolbar icons.** Replaced the generic QGIS-lookalike icon set (`mActionAdd`,
`mActionSelect`, etc.) with Street-Smart-branded icons for measure, add
recording WFS, add overlay, go to point, help and settings.

**Logging and stability.** Command payloads are summarised in the logs rather
than recorded verbatim; fixed parsing of payloads containing `|`; made the log
listener and plugin unload more robust; log clean-up is limited to this
plugin's own handlers.

**Small fixes.** An OAuth Client ID field left blank now falls back to the
default instead of being sent empty, which previously failed with
`init::NO_CLIENT_ID`.

## 4.0.0 — 2026-08-02

A port of version 3.3.1 to Qt6 / QGIS 4, carried out by Cyclomedia
Technology during 2026-07-31 … 2026-08-02. The changes below affect every part of the plugin's viewer and
authentication layers.

**Rendering engine.** The Chromium Embedded Framework viewer was removed
entirely, along with its runtime wheel downloader and DLL-copy installer.
`cefpython3` is no longer maintained upstream. The panorama viewer is now a standalone subprocess
hosting an OS-native web engine: WebView2 on Windows, WKWebView on macOS (via
a plugin-managed sidecar virtualenv), and QtWebEngine on Linux. The former
viewer, `panorama_viewer.py`, was kept as unreferenced reference code during
the port and has since been deleted; read it from git history at `3b6d851` if
it is ever needed.

**Platform support.** Windows, macOS and Linux, on QGIS 4.2 and the Qt6 build
of QGIS 3.44. Previously Windows only.

**Authentication.** Added OAuth 2.0 / OpenID Connect login (PKCE) as an action
in the plugin settings dialog, replacing in-viewer authentication. Tokens are
issued to, refreshed by and stored in QGIS; the panorama viewer receives a
seeded session, and the Atlas recording WFS layer is authenticated through a
request preprocessor on `QgsNetworkAccessManager`. Added a startup refresh and
repair path for OAuth WFS layers saved in a project. Username/password
authentication is unchanged in behaviour.

**Networking.** The panorama viewer and OAuth login window now inherit the
proxy QGIS is configured with, including SOCKS5, since they run outside the
QGIS network stack.

**Dependencies.** Removed the `shapely` and `geojson` runtime dependencies.
`pywebview` is prepared in the background on first load where the native
webview host is used.

**Branding.** Added native application identity and icons for the viewer and
login windows, so they no longer appear as "Python" in the Windows taskbar and
the macOS Dock. See [NOTICE.md](NOTICE.md) for the status of those assets.

**Licensing housekeeping.** Added GPLv3 notices to all source files (the
plugin previously carried a single GPLv2-or-later notice in `__init__.py`
while shipping the GPLv3 text); added [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)
with the verbatim MIT and BSD licences of the bundled JavaScript libraries; and
removed a disused credential-obfuscation code path together with its
`script/sc.json` data file.
