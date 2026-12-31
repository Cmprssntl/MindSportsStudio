# AGENTS.md

Guidance for coding agents working in this repository.

## Project

**MindSportsStudio** — a desktop platform integrating many mind sports (chess,
bridge, …). The architecture framework is implemented and runnable; `demo`
and a full `chess` plugin (career ranked/casual + sandbox, Stockfish 19 and
custom UCI engines, move annotations + background analysis) exist. `bridge` is
not migrated yet.

Distributed as source (only the daemon may be packaged as a binary). Keep the
distribution layout clean and resolve every path through
`program/mindsports/paths.py`; never hard-code relative `renderer/dist`,
`vendor`, `engines` or home-directory paths.

## Distribution layout

```
program/    first-party source: mindsports/ (Python) + renderer/ (TS/Vite source)
resources/  read-only runtime assets: renderer/ (built bundle), chess/, vendor/
            (chrome-headless-shell/<platform>/, stockfish/)
lang/       editable translation JSON (lang/<BCP47>.json, served at /lang/<file>)
data/       writable portable data by default: runtime/ (lock/JSON/logs/profile),
            engines/, chess_profiles.json, chess_active_game.json, settings.json;
            .gitignored except .gitkeep
bin/        packaged daemon executable (MindSportsStudioDaemon[.exe]); run.sh prefers it
scripts/    build/install helpers
tests/      test suite
```

- `MINDSPORTS_ROOT` overrides the distribution root; `run.sh` exports it plus
  `PYTHONPATH=<root>/program` and runs `python3 -m mindsports`.
- `MINDSPORTS_DATA_DIR` defaults to `<root>/data` if writable, else OS data dir.
- `MINDSPORTS_RUNTIME_DIR` defaults to `<data>/runtime`.
- `MINDSPORTS_PYTHON` is the interpreter used by a packaged daemon to launch
  `mindsports.boot`; `paths.runtime_environment()` injects `MINDSPORTS_ROOT` and
  `program/` into child `PYTHONPATH`.
- Built renderer goes to `resources/renderer/` (`program/renderer/vite.config.ts`
  `outDir: ../../resources/renderer`), never back into `program/`.
- Lang files are user-debuggable and read-only to code; add new translations as
  `lang/<BCP47>.json` with consistent key sets.

## Commands

```bash
# Build renderer -> resources/renderer (node_modules lives in program/renderer)
./scripts/build_renderer.sh

# Verify project-vendored distro Chromium + license metadata (no network)
python3 scripts/verify_browser.py --check

# Run full app (auto-builds renderer if missing; browser is already vendored)
./run.sh                           # = python3 -m mindsports with env set

# Tests (self-bootstrap program/ into sys.path and PYTHONPATH)
python3 -m unittest discover -s tests -v

# Individual modes for debugging
PYTHONPATH=program python3 -m mindsports.backend --runtime-dir /tmp/mss
PYTHONPATH=program python3 -m mindsports.boot --runtime-dir /tmp/mss [--no-chromium]
PYTHONPATH=program python3 -m mindsports.frontend --backend-url http://127.0.0.1:PORT
```

Python side is stdlib-only by design; do not add runtime deps without good reason.
Renderer is TypeScript + Vite, vanilla TS (no React). `pyproject.toml` maps
packages from `program/` (`package-dir = {"" = "program"}`).

## Architecture invariants

1. **Process chain:** `mindsports.daemon` (owns `daemon.lock` via `flock` + PID
   metadata) spawns `mindsports.boot` in a new session. Boot spawns
   `mindsports.backend` (port 0, writes `backend.json`), launches Chromium with
   `--remote-debugging-port=<port>` and waits for `/json/list` page target,
   then spawns `mindsports.frontend`, which attaches to that CDP target and
   emits `ready`. Boot then emits `ready` on stdout.
   - **Frontend display:** for the bundled headless shell, boot passes
     `--show-window`; `mindsports/frontend/window.py` opens a Tk window and
     renders CDP `Page.startScreencast` PNG frames (`tk.PhotoImage`), forwards
     mouse/key events via CDP Input, syncs viewport on resize with
     `Emulation.setDeviceMetricsOverride`, and auto-accepts `confirm()` dialogs.
     `mindsports/cdp.py` is a stdlib masked WebSocket + CDP client. Full
     Chromium mode keeps the monitor-only frontend. Tests / headless runs can set
     `MINDSPORTS_NO_FRONTEND_WINDOW=1`.
   - **Bundled kernel default:** Linux x86_64 `chromium-headless-shell` from
     Debian 12 (bookworm) `chromium-headless-shell 156.0.8078.159-1~deb12u1`,
     shipped directly at `resources/vendor/chrome-headless-shell/linux64/` with
     its `chromium-common` resources, bundled runtime shared libraries and
     `licenses/` (no startup download). `browser.CHROME_HEADLESS_SHELL_VERSION`
     and the vendor `VERSION` file record the package build; provenance/URLs/
     checksums/license combinations live in the vendor `README.md` and project
     `README.md`. Precedence: `MINDSPORTS_CHROMIUM` override → bundled → system
     browsers. Headless shell takes the URL positionally (no `--app=`) and
     passes `--no-sandbox` (Ubuntu AppArmor blocks user namespaces; code
     -5/SIGTRAP in `chromium.log` means the sandbox failed); full Chromium uses
     `--app=<url>`. `launch_chromium()` prepends the binary directory to
     `LD_LIBRARY_PATH` so the bundled runtime libs resolve. `chromium.json`
     records `headless`.
2. **Daemon ↔ boot IPC is boot's stdout JSON lines** (`events.emit()`). Children
   must never write to boot stdout (their stdout/stderr go to `*.log` files).
   Boot/frontend handshake uses frontend stdout JSON too.
3. **Shutdown rules:** Chromium/frontend exiting 0 is treated as user closing the
   window → normal shutdown (exit 0). Any non-zero child exit → boot emits
   `error`, kills all children, exits 1 → daemon kills the process group, shows
   popup (`zenity`/`kdialog`/`notify-send`, disabled by `MINDSPORTS_NO_POPUP=1`),
   writes lock `state: "error"`, exits 1. Daemon is always last to exit and
   removes runtime JSON files.
4. **Backend stays headless/pure logic.** Games implement `Game` / `GameSession`
   in `program/mindsports/backend/games.py` and register in `registry.py`. The
   chess plugin lives in `program/mindsports/backend/chess/` (`session.py` owns
   career/sandbox state and Elo stats; `engines.py` wraps UCI/Stockfish and
   measurement; `players.py` has built-ins; `annotate.py` classifies move
   quality with the ChessDual thresholds; `analysis.py` runs an optional
   background Stockfish analyzer, disabled by `MINDSPORTS_DISABLE_ANALYSIS=1`).
   Career live analysis/hints are disabled until the game ends; post-game
   analysis annotates moves and refreshes the career statistics. Detailed
   career stats live in `CareerRecord.stats` and each `HistoryEntry.stats`
   (moves/captures by piece, castling, en passant, promotion, checks, undos,
   reasons, annotations, ACPL, timings, comeback/blown-lead/move-swing
   records). `offer_draw` ends as draw reason `agreement` when the engine is
   not clearly winning; `undo` pops back to the human turn and counts undos;
   sandbox `rematch` is allowed mid-game in the backend, but the renderer routes
   the sandbox “开始下一局” button back to the sandbox setup page with the
   previous parameters preserved so every parameter can be changed; career
   `rematch` only after game over. ACPL (`avg_cp_loss`) averages each move's
   optimal-solution evaluation gap (`loss_cp` = max(0, optimal POV eval −
   post-move POV eval)) and is recomputed for career and sandbox games when
   post-game analysis arrives.
   Unfinished career games are persisted to `<data>/chess_active_game.json` and
   restored by `ChessGame` on startup (`options.active_career` + resume UI);
   sandbox games are never persisted. Backend also serves `resources/renderer`
   and the REST/SSE API; renderer and frontend must not own authoritative game
   state. Renderer screens live in `program/renderer/src/app.ts` (title →
   select with career above sandbox, collapsible/scrollable career data, no
   switch-mode on select → setup/settings → game) and `chess/gameView.ts`
   (focused board + collapsible sidebar; switch-mode + back-title live on the
   game page). General settings (title page → 通用设置) hold UI scale (CSS zoom
   plus `--ui-scale` for viewport-height compensation, default 110%). Chess
   settings keep engine management + board annotation preference + move
   animation duration (`animation_ms`, options 0/200/400/650/900, default 400).
   Settings persist via `GET/POST /api/settings` to `<data>/settings.json`;
   `localStorage` is only a fallback because the backend port changes per run.
   Board animation defers snapshots arriving mid-animation (e.g. fast engine
   replies), ignores stale responses that would roll back newer snapshots, and
   animates queued moves sequentially; captures fade out at landing. Native
   `<select>` is avoided because headless-shell/Tk cannot interact with its
   popup; use the in-page `.cselect` dropdown. `POST /api/app/exit` writes
   `runtime/exit.request` for normal shutdown.
   The renderer board
   (`program/renderer/src/chess/board.ts`) draws SVG pieces from
   `program/renderer/public/pieces/` (copied to `resources/renderer/pieces/` on
   build), animations, arrows, badges and promotion picker; replay is
   display-only and never mutates session state.
5. **Renderer API:** `GET /api/health`, `GET /api/catalog`,
   `GET /api/games/<id>/options`, `POST /api/games/<id>/sessions`,
   `POST /api/games/<id>/profiles` (game-specific ops such as chess engine
   add/remove/measure/install), `GET /api/sessions/<id>`,
   `POST /api/sessions/<id>/actions` (body `{"action": {...}}` or bare action),
   `DELETE /api/sessions/<id>`, `GET /api/events` (SSE), plus static
   `/lang/<file>` for editable translations. Keep JSON shapes in sync with
   `program/renderer/src/types.ts` and `program/renderer/src/chess/`.
6. **Chess rules/details:** `chess` plugin depends on `python-chess` (optional
   dependency `chess`; `require_chess()` probes `.venv`/sibling ChessDual venv).
   Bundled Stockfish 19 lives at `resources/vendor/stockfish/stockfish`
   (gitignored) and falls back to `<data>/engines/stockfish` then `PATH`; custom
   engine paths never silently fall back to the bundled binary. Engine
   results/moves are validated against `board.legal_moves`. Engine
   calibration (`measure_engine` → `engines.calibrate_engine_rating`) plays
   short alternating-colour games against known-strength anchors (Stockfish
   restricted through UCI_Elo 1320–3190, or built-in Random/Greedy/Minimax
   below that), adjudicates long games with a full-strength Stockfish eval,
   and fits the candidate Elo by maximum likelihood from the match scores.
7. **Runtime/data dirs** are resolved only through `paths.py`:
   `data/` (portable default, OS fallback when read-only) contains `runtime/`,
   `engines/`, `chess_profiles.json`; `runtime/` holds `daemon.lock`,
   `backend.json`, `chromium.json`, `boot.json`, logs, `chromium-profile/`.
   Tests use temp dirs via `MINDSPORTS_RUNTIME_DIR` / `MINDSPORTS_DATA_DIR`.
8. **Chromium discovery** is `MINDSPORTS_CHROMIUM` override then bundled
   `resources/vendor/chrome-headless-shell` then system binaries
   (`browser.find_chromium()`); extra flags via `MINDSPORTS_CHROMIUM_ARGS`.
9. **Renderer/language resources:** `resources/` is read-only at runtime;
   renderer is regenerated by `./scripts/build_renderer.sh`; the vendored
   Chromium bundle is shipped/restored with its licenses (verified by
   `scripts/verify_browser.py`). Never write user data or build output into
   `program/` or `resources/`.

## Testing gotchas

- Test files start with a path bootstrap that inserts `root` and
  `root/program` into `sys.path` and exports `PYTHONPATH`; keep it when adding
  test modules (subprocess tests rely on `PYTHONPATH` finding `mindsports`).
- `tests/fakes/fake_chromium.py` imitates CDP `/json/list` for daemon integration
  tests; env knobs `FAKE_CHROMIUM_FAIL_AFTER` / `_FAIL_CODE` and
  `FAKE_CHROMIUM_EXIT_AFTER` simulate crash vs. user closing the window.
- Integration tests spawn real subprocesses (timeouts ~10s); keep cleanup in
  `finally`/tearDown and avoid shared fixed ports (backend uses port 0, CDP port
  allocated via `net.allocate_port()`).
- `resources/renderer` is generated, gitignored, and required for real runs;
  rebuild with `./scripts/build_renderer.sh` after editing
  `program/renderer/`.
- `tests/test_headless_kernel.py` launches the real bundled headless shell and
  asserts the CDP target title; `tests/test_cdp.py` verifies screencast + JS
  evaluation through `mindsports.cdp`. Both skip when
  `resources/vendor/chrome-headless-shell` is not populated. Keep
  `MINDSPORTS_NO_FRONTEND_WINDOW=1` in automated tests so Tk windows don't pop up
  (and tests work without `DISPLAY`).
- `resources/vendor/chrome-headless-shell/` is shipped with the project
  (distro Debian build + `licenses/` + `README.md`/`VERSION`); `stockfish` stays
  locally provisioned/gitignored. Keep the browser's provenance, license files
  and `CHROME_HEADLESS_SHELL_VERSION` in sync when updating the vendored build.

## Reference projects (read-only)

- `/home/cmprssntl/projects/chess` (ChessDual) and
  `/home/cmprssntl/projects/Bridge` (Bridge Studio) — sibling desktop projects
  whose rule/engine logic will be migrated as backend plugins. Read their
  `AGENTS.md` for domain conventions (pure-Python rules, `unittest` + `ruff`,
  JSON i18n, profile dataclasses).
- **Do not copy their "no browser / Qt widgets only" constraints**: this project
  intentionally uses a Chromium/TypeScript renderer. Also never import chess- or
  bridge-specific domain code into shared platform modules.
- User-layer reference: `/media/cmprssntl/Data/自写软件/python/ChemViz3D`
  (PySide6 desktop shell + TS renderer + local HTTP bridge). Current framework
  uses external Chromium + CDP instead of QtWebEngine; keep frontend/CDP logic
  isolated in `program/mindsports/frontend/` if a Qt shell is added later.
