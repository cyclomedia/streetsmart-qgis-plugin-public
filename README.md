# streetsmart-qgis-plugin

QGIS plugin for Cyclomedia's Street Smart.

Originally developed by Merkator B.V.
(https://github.com/merkatorgis/streetsmart-qgis-plugin); version 4.0.0 is
Cyclomedia Technology B.V.'s port to Qt6 / QGIS 4.

Supports QGIS 3.44 LTR and QGIS 4.x on Windows, macOS and Linux.

## Building the plugin zip

```
python package.py            # writes street_smart.zip next to this file
python package.py out.zip    # or to a path of your choice
```

The zip contains only what clients need (no `.git`, caches, port notes or
test tooling) and installs via **Plugins > Manage and Install Plugins >
Install from ZIP**. Works on Windows, macOS and Linux with any Python 3.

## Linux notes

- The panorama viewer uses PyQt6 QtWebEngine, also with QGIS 3.44 LTR (a
  Qt5 build). On Ubuntu/Debian install `python3-pyqt6.qtwebengine` if the
  viewer reports that the engine is missing.
- On machines without a working GPU (virtual machines without 3D
  acceleration, remote desktops), the viewer detects the software renderer
  (llvmpipe) and switches Chromium to a compatible mode automatically. The
  viewer log (`streetsmart_panorama_viewer_qt_output.log`, see below) shows
  the result on its `software GL check` line.
- For diagnostics, a `viewer_env` file in the plugin folder (one `KEY=VALUE`
  per line) is applied to the viewer process; `STREETSMART_CHROMIUM_FLAGS`
  there replaces the default Chromium switches, including the automatic
  fallback. Never ship that file to clients.

## Where the plugin keeps its files

Per user, outside the plugin folder (so they survive plugin upgrades):

| | Windows | macOS | Linux |
|---|---|---|---|
| Base folder | `%LOCALAPPDATA%\streetsmart-qgis` | `~/Library/Application Support/streetsmart-qgis` | `~/.local/share/streetsmart-qgis` |

- `logs/` — `streetsmart.log` (plugin), `streetsmart_debug.log` (everything),
  `streetsmart_panorama_viewer_*_output.log` (viewer),
  `streetsmart_oauth_login_output.log` (login window). Send these with a
  support request.
- `qt_profile/`, `webview_profile/` — the viewer's browser profile (cookies,
  cache). Deleting it is safe; the sign-in itself is kept in the QGIS
  settings.

## Licensing

Free software under the GNU General Public License, version 3 — see
[LICENSE](LICENSE).

- [CHANGES.md](CHANGES.md) — modification notice: version 4.0.0 and later are modified
  versions of 3.3.1, ported to Qt6 / QGIS 4 in 2026.
- [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) — licences of the bundled
  JavaScript libraries, and what is deliberately *not* redistributed.
- [NOTICE.md](NOTICE.md) — the Cyclomedia and Street Smart trademarks and
  branding assets, which the GPL does not cover.

## For developers

- [ARCHITECTURE.md](ARCHITECTURE.md) — how the plugin works, platform notes,
  known gaps. Not shipped in the zip.
- Tests: run `tests/run_tests.py` with QGIS's Python (on Windows
  `"C:\Program Files\QGIS 4.2.3\bin\python-qgis.bat" tests\run_tests.py`,
  and for 3.44 LTR
  `"C:\Program Files\QGIS 3.44.15\bin\python-qgis-ltr.bat" tests\run_tests.py`).
  Run it on both before a release.
  It builds the zip, extracts it and tests exactly what clients receive;
  `--offline` skips the one test that contacts the Cyclomedia identity server.
