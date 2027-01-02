# Chess board sound pack (Lichess "sfx")

Sound effects come from the open-source Lichess project
([lichess-org/lila](https://github.com/lichess-org/lila), `public/sound/sfx/`,
author [Enigmahack](https://github.com/Enigmahack), license AGPLv3+ as listed
in lila's `COPYING.md` free-exceptions table): `Move`, `Capture`, `Check`,
`Checkmate`, `Victory`, `Defeat`, `Draw`, `GenericNotify`.

- `*.mp3` are the original downloaded assets.
- `*.wav` are local mono 44.1 kHz conversions used by `mindsports.audio` so
  they can be played with `pw-play`, `paplay`, `aplay`, or `ffplay`.
- `Checkmate` is stored by Lichess as a symlink to `Check`; a real audio copy
  is provided here. `start`/`select` UI cues use `GenericNotify`; `end` uses
  `Victory`.
- License: GNU AGPL v3 or later (see `LICENSE-lila.txt`), same as lila.
