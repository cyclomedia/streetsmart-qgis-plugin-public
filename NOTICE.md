# Trademarks and branding assets

The software in this repository is licensed under the GNU General Public
License version 3 (see [LICENSE](LICENSE)). **That licence covers
copyright in the code and does not grant any trademark rights.** GPLv3
section 7(e) expressly permits trademark terms to be applied in addition to
the licence, and this notice sets out those terms.

## Copyright is not held by the trademark owner

Copyright in the plugin is held by **Merkator B.V.**, who originally developed
it, together with **Cyclomedia Technology B.V.** for versions 4.0.0 and above; see
[CHANGES.md](CHANGES.md). The trademarks and branding assets below belong to
Cyclomedia. The two do not travel together: code contributed by Merkator is
yours to use under the GPL, while the Street Smart branding is not.

## Trademarks

"Cyclomedia", "Street Smart", "Atlas" and the Cyclomedia and Street Smart
logos are trademarks of Cyclomedia Technology B.V.. Receiving this software under
the GPL gives you no permission to use those marks. In particular, if you
distribute a modified version of this plugin, you may not present it under the
Street Smart or Cyclomedia name or logo, or in a way that suggests Cyclomedia
produced or endorsed it, without Cyclomedia's written permission. Rename your
version and replace the branding assets listed below.

## Branding assets

The following files are Cyclomedia's artwork. They are supplied by Cyclomedia
Technology for use in this plugin, with permission, and are **not** licensed
under the GNU General Public License. All rights in them are reserved.

| Files | Use |
|---|---|
| `viewer_assets/street-smart.svg`, `street-smart-macos.svg` | Source artwork for the generated icon sets |
| `viewer_assets/street-smart-{16,32,64,128,256,512,1024}.png` | Linux window icon and icon-set sources |
| `viewer_assets/street-smart-macos-1024.png` | macOS Dock icon source (logomark on a padded squircle) |
| `viewer_assets/street-smart.ico` | Windows taskbar and window icon |
| `viewer_assets/street-smart.icns` | macOS application bundle icon |
| `help/_static/favicon.png` | Documentation favicon |
| `i18n/streetsmart.png`, `i18n/streetsmartIcon.png`, `i18n/streetsmartedited.png` | Plugin and toolbar icons |
| `resources/icon.png`, `resources/addRecordingWFS.png`, `resources/overlay.svg`, `resources/settings.svg`, compiled into `resources.py` | Plugin-specific toolbar icons (legacy, compiled set) |
| `resources/street_smart_*.svg` | Plugin-specific toolbar icons (current set, loaded directly by `resource_icon()`) |
| Screenshots under `help/_images/` | User documentation |

The other images compiled into `resources.py` — `mActionAdd.svg`,
`mActionAllEdits.svg`, `mActionDuplicateFeature.svg`, `mActionHelpContents.svg`,
`mActionOptions.svg`, `mActionRemove.svg`, `mActionSelect.svg` and
`mActionShowAllLayers.svg` — carry the names of QGIS's own core action icons
and are not Cyclomedia artwork. They are covered by QGIS's licence (GPLv2 or
later) rather than by this notice. Their provenance has not been re-verified
against the QGIS source tree; do that before relying on it. `mActionDuplicateFeature.svg`
is still used for the Synchronize Measurements action, which has no
Street-Smart-branded icon yet.

The original `resources/` source directory and `resources.qrc` were deleted in
commit `97dedb6`, leaving the compiled `resources.py` as the only copy of the
legacy set above. A `resources/` directory was reintroduced to carry the
current, loose-file `street_smart_*.svg` icon set: unlike the legacy set,
these are loaded directly by path (`resource_icon()`, in `street_smart.py`)
rather than through a compiled Qt resource, so there is no `.qrc` step to keep
in sync.

The Street Smart application identity applied by `viewer_branding.py` — the
window and process names, the Windows AppUserModelID, and the macOS bundle
display name — is part of the same branding and is subject to this notice.

## What this means in practice

- Using and modifying the plugin for yourself: unaffected.
- Redistributing it unchanged, as the Cyclomedia product: permitted as part of
  this distribution.
- Redistributing a modified version: the GPL requires you to pass on the code
  freedoms and to state your changes (see [CHANGES.md](CHANGES.md)); this
  notice requires you to drop the Cyclomedia branding unless you have written
  permission to keep it.
