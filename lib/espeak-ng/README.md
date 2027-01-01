# eSpeak NG (bundled speech engine)

- Engine: [eSpeak NG](https://github.com/espeak-ng/espeak-ng) 1.52.0
  (binary + `libespeak-ng.so.1.52.0.1` + `espeak-ng-data`).
- Source of the prebuilt Linux x86_64 binaries: the official release bundle
  `piper_linux_x86_64.tar.gz` from
  [rhasspy/piper 2023.11.14-2](https://github.com/rhasspy/piper/releases/tag/2023.11.14-2),
  which packages eSpeak NG for phonemization. Only the eSpeak NG executable,
  its shared library and voice data are kept here.
- Usage: `ESPEAK_DATA_PATH=<this dir> LD_LIBRARY_PATH=<this dir> ./espeak-ng -v cmn ...`.
- License: GNU GPL v3 or later (see `LICENSE`). MindSportsStudio launches
  `espeak-ng` as a separate process for Chinese move announcements.
