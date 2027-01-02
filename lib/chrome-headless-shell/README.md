# Bundled headless Chromium (Linux x86_64)

This directory ships the headless Chromium kernel directly with
MindSportsStudio. It is extracted unmodified from Linux distribution packages;
the application does not download a browser at startup.

## Provenance

| Component | Distribution package | Version | Source |
| --- | --- | --- | --- |
| `linux64/chromium-headless-shell` and `headless_*.pak` | Debian 12 (bookworm) `chromium-headless-shell` (`amd64`) | `156.0.8078.159-1~deb12u1` | `https://security.debian.org/debian-security/pool/updates/main/c/chromium/chromium-headless-shell_156.0.8078.159-1~deb12u1_amd64.deb` |
| `icudtl.dat`, `v8_context_snapshot.bin`, `snapshot_blob.bin`, `resources.pak`, `chrome_*_percent.pak`, `locales/en-US.pak`, `libEGL.so`, `libGLESv2.so`, `libvulkan.so.1`, `libvk_swiftshader.so`, `vk_swiftshader_icd.json` | Debian 12 (bookworm) `chromium-common` (`amd64`) | `156.0.8078.159-1~deb12u1` | `https://security.debian.org/debian-security/pool/updates/main/c/chromium/chromium-common_156.0.8078.159-1~deb12u1_amd64.deb` |
| `libdav1d.so.6*` | Debian 12 (bookworm) `libdav1d6` (`amd64`) | `1.0.0-2+deb12u1` | `https://security.debian.org/debian-security/pool/updates/main/d/dav1d/libdav1d6_1.0.0-2+deb12u1_amd64.deb` |
| `libjpeg.so.62*` | Debian 12 (bookworm) `libjpeg62-turbo` (`amd64`) | `2.1.5-4` | `https://deb.debian.org/debian/pool/main/libj/libjpeg-turbo/libjpeg62-turbo_2.1.5-4_amd64.deb` |
| `libopenh264.so.7*` | Ubuntu 24.04 (noble) `libopenh264-7` (`amd64`) | `2.4.1+dfsg-1` | Ubuntu noble universe repository |
| `libharfbuzz-subset.so.0*` | Ubuntu 24.04 (noble) `libharfbuzz-subset0` (`amd64`) | `8.3.0-2ubuntu0.1` | Ubuntu noble-updates repository |
| `libminizip.so.1*` | Ubuntu 24.04 (noble) `libminizip1t64` (`amd64`) | `1:1.3.dfsg-3.1ubuntu2.3` | Ubuntu noble-updates repository |

Package archive SHA-256 checksums:

```text
d0ee51914f283114d0fcf8a821578304f8166c7d5f9a2d31960774c77eb1427d  chromium-headless-shell_156.0.8078.159-1~deb12u1_amd64.deb
415cb102cdc4e7b1f1fd3ae89a6209b01213da781998c5b1989f59f2b89f0bb9  chromium-common_156.0.8078.159-1~deb12u1_amd64.deb
197f08108242177aeae4c04aac11825c39b7d18598191ab769f910687ccb387f  libdav1d6_1.0.0-2+deb12u1_amd64.deb
5504299ad0e3c0a9ca9f962a68a650a040db52f9f416a109e74df48d55601d3f  libjpeg62-turbo_2.1.5-4_amd64.deb
1042d48b6827906ae689ec18db944c689beca9eb563d23b4fa8f06ce80cb9a45  libopenh264-7_2.4.1+dfsg-1_amd64.deb
b83fbc9d668987ce60d616d021928641f4480771fb639b0a0551d5026605ec2c  libharfbuzz-subset0_8.3.0-2ubuntu0.1_amd64.deb
fa66459d315c8b015121cf52e6b8525f304317c4983a725ed76e0ef0b47f2a07  libminizip1t64_1%3a1.3.dfsg-3.1ubuntu2.3_amd64.deb
```

The shared libraries are bundled beside the executable so the app runs on
modern Linux hosts without requiring those exact library packages to be
installed. `mindsports.browser.launch_chromium()` prepends this directory to
`LD_LIBRARY_PATH` for the Chromium process only.

## Licenses

The unmodified copyright/license texts from each distribution package are
included in `licenses/`:

- `licenses/chromium-headless-shell.copyright` and
  `licenses/chromium-common.copyright`: Chromium is distributed under
  **BSD-3-Clause** (The Chromium Authors), together with the third-party
  licenses enumerated in those Debian copyright files (including ungoogled
  patches and bundled libraries).
- `licenses/libdav1d6.copyright`: **BSD-2-Clause** and other licenses listed
  in the file.
- `licenses/libjpeg62-turbo.copyright`: IJG/BSD-style (`BSD-BY-LC-NE`) and
  other licenses listed in the file.
- `licenses/libharfbuzz-subset0.copyright`: **MIT** and other licenses listed
  in the file.
- `licenses/libminizip1t64.copyright`: **Zlib** and other licenses listed in
  the file.
- `licenses/libopenh264-7.copyright`: **BSD-2-Clause** and other licenses
  listed in the file.

This Linux x86_64 build is the project's upstream Chromium build for the
bundled kernel; it is not Google Chrome and is not covered by Google's Chrome
Terms of Service.
