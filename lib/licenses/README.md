# Third-party runtime & license notices

`lib/` only carries large, rarely-updated external programs that are awkward to
ship inside the OTA firmware payload (for example the Python runtime and the
bundled Chromium kernel). Small assets that change with the application —
board sounds and the eSpeak NG speech engine — now ship inside
`firmware/resources/audio/` so OTA updates deliver them with the firmware.

The license texts and provenance notes for those moved assets remain here as
required by their licenses:

- `espeak-ng/` — [eSpeak NG](https://github.com/espeak-ng/espeak-ng) 1.52.0
  (GPL-3.0-or-later): `LICENSE` and `README.md` (prebuilt Linux binaries from
  [rhasspy/piper 2023.11.14-2](https://github.com/rhasspy/piper/releases/tag/2023.11.14-2)).
  Runtime files live in `firmware/resources/audio/espeak-ng/`.
- `lichess-sfx/` — Lichess board sound effects
  ([lichess-org/lila](https://github.com/lichess-org/lila), author
  [Enigmahack](https://github.com/Enigmahack), AGPL-3.0-or-later):
  `LICENSE-lila.txt` and `README.md`. Runtime WAV files live in
  `firmware/resources/audio/sfx/`.
- `python-chess/` — [python-chess](https://github.com/niklasf/python-chess)
  (GPL-3.0-or-later): `LICENSE.txt`. The pure-Python `chess` package is
  bundled under `lib/python/site-packages/chess/` and the interpreter's
  site-packages in release packages.
