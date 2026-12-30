# Street Smart QGIS Plugin — Release Notes

## Version 4.2.2 (30 December 2026)

- New **Display units** option under **Settings > Configuration**: show
  measurements in the panorama viewer in meter, feet, or the default unit of
  the selected SRS. A change also applies to a viewer that is already open.

## Version 4.2.1 (17 December 2026)

Maintenance release for publication in the QGIS plugin repository.

- macOS: the panorama viewer and sign-in window are labelled "Street Smart"
  in the Dock and menu bar instead of "Python" with a python.org
  Python.
- Plugin metadata: updated contact address; QGIS 4 compatibility is now
  declared through `qgisMaximumVersion` only (the deprecated `supportsQt6`
  flag was removed).
- The macOS viewer launcher is now executable by its owner only.

## Version 4.2.0 (12 November 2026)

### Compatibility

- Supports QGIS 3.44 LTR and QGIS 4.x from a single plugin package.
- Tested with QGIS 3.44 LTR and QGIS 4.2 on Windows, macOS, and Ubuntu Linux
  26.04 LTS.
- macOS: the viewer needs a non-QGIS Python 3.10 or newer (python.org or
  Homebrew). Apple's built-in Python 3.9 is not sufficient.
- Linux: the viewer needs PyQt6 Qt WebEngine (Ubuntu/Debian:
  `python3-pyqt6.qtwebengine`), also with QGIS 3.44 LTR.

### Highlights

- Support for QGIS 3.44 LTR and QGIS 4.x.
- A loading window with a progress bar is shown while the panorama viewer
  starts.
- Toolbar buttons are disabled until they can be used.
- Improved viewer rendering on Linux systems and virtual machines without GPU
  acceleration.
- Faster viewer start and fewer map redraws while looking around in a
  panorama.
- Reinstalling or upgrading the plugin no longer requires a QGIS restart.

### Security and privacy

- Credentials are applied at request time and are not saved in QGIS project
  files.
- Enhanced security for communication between QGIS and the panorama viewer.
- Logs and viewer data are stored in a per-user location.

### Authentication and network

- Sign-in and session renewal use the QGIS network settings, including
  proxies, SSL settings, and company certificates.
- The plugin warns right after sign-in when offline access was not granted.
- Installations that used the OAuth Client ID of version 4.0.0 or earlier are
  moved to the current Client ID; these users sign in once more.
- Plugin settings are stored independently of the QGIS proxy configuration.

### Fixes

- Improved reliability of overlays and viewer interaction.
- The Advanced Configuration precision filter is retained across restarts and
  applied consistently.
- Dutch and German translations and the bundled help pages are updated.

### Upgrade notes

1. Install the release ZIP through **Plugins → Manage and Install Plugins →
   Install from ZIP**. No QGIS restart is needed.
2. If prompted, sign in again in the plugin settings.
3. Open and save existing projects that contain a Street Smart recording layer
   once, so they use the updated layer configuration.

### Known limitations

- The standalone panorama viewer and OAuth login windows do not yet support
  proxies that require a username and password.

## Version 4.1.0 (16 September 2026)

### Highlights

- Updated the Street Smart API integration to version 26.3, with a new
  default OAuth Client ID.
- Measurements on layers without a Z (height) dimension are saved without
  their height, with a one-time notice.
- Height-tool measurements are saved as vertical lines.
- A message is shown when a measurement cannot be saved, for example when
  **Start Measure** is not active or the shape does not match the layer's
  geometry type.
- New Street Smart toolbar icons.
- Improved handling of sensitive information in log files, and stability
  improvements for command handling and logging.

## Version 4.0.0 (1 August 2026)

This release completes the move to QGIS 4 and Qt6 and makes the Street Smart
plugin available on all three major desktop platforms.

### Compatibility

- Tested with QGIS 4.2.0 and the Qt6 build of QGIS 3.44.
- Tested on Windows, macOS, and Ubuntu Linux 26.04 LTS.
- Requires a Cyclomedia account with access to Street Smart.
- QGIS 3.44 installations must use the Qt6 build; Qt5 builds are not supported.

### Highlights

- Replaced the retired CEF-based panorama window with platform-appropriate,
  actively maintained browser engines:
  - WebView2 on Windows.
  - WKWebView on macOS.
  - QtWebEngine on Linux.
- Added OAuth login directly in the plugin settings. The stored session is
  shared with both the panorama viewer and the Atlas Recording WFS
  layer. Username/password authentication remains available.
- Added automatic background preparation of the viewer dependency so QGIS does
  not freeze during first-time setup.
- Added native Street Smart application naming and icons for the panorama and
  OAuth login windows on Windows, macOS, and Linux.
- The panorama viewer and OAuth login now follow the effective QGIS proxy
  configuration. HTTP and SOCKS5 proxies are handed to the appropriate native
  browser engine on Windows, macOS, and Linux.
- Removed the `cefpython3`, `geojson`, and `shapely` runtime dependencies.
- Updated the Street Smart API integration to version 25.7.
- Preserved overlays, panorama navigation, Atlas Recording WFS access,
  measurements, digitizing, proxy configuration, and custom endpoint support.

### Platform notes

- **Windows:** Uses the Microsoft Edge WebView2 Runtime included with supported
  Windows installations.
- **macOS:** Creates a private viewer environment on first use. A non-QGIS
  Python 3.9 or newer installation from Homebrew, python.org, or Apple Command
  Line Tools must be available. Viewer windows run through a lightweight local
  Street Smart app wrapper so the Dock shows the Cyclomedia icon and Street
  Smart name instead of Python.
- **Linux:** Uses QtWebEngine. Older NVIDIA drivers and virtual machines without
  working GPU acceleration may require software-rendering configuration; see
  the Known Issues page in the bundled help.

### Authentication changes

- OAuth login now starts from **Street Smart → Settings Street Smart Plugin →
  Login**. Enable OAuth and choose **Login using OAuth**.
- When the consent screen appears, select **Allow offline access** so the
  session can survive viewer and QGIS restarts.
- OAuth now authenticates the Atlas Recording WFS layer as well as the viewer.
- Expired OAuth access tokens are refreshed during plugin startup, and a saved
  Atlas Recording WFS provider that failed during project restoration is
  repaired automatically.
- Temporary network or proxy failures during startup no longer discard an
  otherwise recoverable OAuth refresh token.
- Signing out clears the plugin session used by both services.

### Upgrade notes

1. Install or upgrade the plugin through the QGIS Plugin Manager.
2. Restart QGIS if the Street Smart toolbar is not shown immediately.
3. Open the plugin settings and sign in again if prompted.
4. On macOS, allow the first-time viewer setup to finish before opening a
   panorama.

### Known limitations

- On Linux systems with older NVIDIA drivers, or in virtual machines without
  GPU acceleration, the panorama window may be blank until software rendering
  is enabled.
- Access tokens are stored in QGIS settings, consistent with the plugin's
  existing credential storage.
- Authenticated proxy credentials are not passed to the standalone viewer.
  Unauthenticated HTTP and SOCKS5 proxies are supported; authenticated proxies
  require engine-specific credential handling in a future release.

For help, visit [Cyclomedia Street Smart Support](https://www.cyclomedia.com/en-us/support).
