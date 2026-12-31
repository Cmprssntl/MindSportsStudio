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

## 目标架构：A/B 固件分区 + OTA（设计稿，尚未实现）

> 整理自用户 2026-12-31 手稿与补充说明，并经多轮 grill 确认的目标架构。在迁移完成前，
> 下文 “Distribution layout” 与 “Architecture invariants” 仍描述当前已实现代码。

### 目录结构（目标）

源码仓库直接采用新结构，只保存**一份固件载荷**；运行时/打包时复制生成 A/B 两个槽：

```
bin/        守护进程可执行文件（入口）与状态文件：
              daemon.lock、当前固件 hash、modified 标记、pending、分区信息、版本信息
lib/        Python 运行时/依赖（含 python-chess）、Chromium headless shell、Stockfish 等外部包
firmware/   仓库内单份固件载荷：
              code/       boot.py 与第一方 Python 代码
              resources/  图片、HTML、渲染构建产物等静态资源
firmware/A, firmware/B   运行时/打包生成的两个固件槽（不入库；不存放 README/许可证）
README、LICENSE 等自述/许可证文件放在发行根目录（仓库 root）
data/       用户可修改数据（自定义引擎、存档、统计、settings 等）与语言文件 data/lang/
tmp/        临时目录；运行期日志、进程 JSON、Chromium profile 放 tmp/runtime/
            OTA 下载/解压/事务/备份放 tmp/ota/<txn>/
tests/      测试（开发用）
scripts/    构建/打包脚本
```

- 旧 `program/mindsports/` 的 Python 代码迁入 `firmware/code/`；Vite 构建产物
  （`index.html`、`assets/*.js|css`、棋子 SVG）与棋类图标整体归 `firmware/resources/`。
- `lang/` 迁入 `data/lang/`；`data/` 只保留用户数据与语言文件，运行期产物移到
  `tmp/runtime/`。测试继续通过环境变量覆盖数据/临时目录。

### 进程模型（目标）

- **守护进程**（`bin/` 中的入口可执行文件）负责：单例锁、固件分区校验与启动、
  更新检查/下载/OTA 安装/回滚、紧急修复；并直接监督逻辑层/渲染层/用户层三个进程，
  退出时通知它们退出，最后写单例锁状态并退出。
- 守护进程拉起 Python 解释器进程，在当前固件分区内寻找并执行 `code/boot.py`。
- `boot.py` 拉起三个层，层间双向通信（逻辑层 ↔ 渲染层沿用 HTTP/SSE，渲染层 ↔
  用户层沿用 CDP screencast/输入）：
  - **逻辑层**：Python 解释器进程，执行 `code/main.py`，监听事件；
  - **渲染层**：无头 Chromium 进程，渲染 HTML/JS，输出 UI 画面；
  - **用户层**：Python 解释器进程，执行 `code/tk.py`，负责窗口交互。
- `boot.py` 自己完成三层启动握手/就绪等待，通过 stdout JSON 行向守护进程上报三个
  PID 与就绪结果后退出；由守护进程直接监督三层、判定正常/异常退出。
- 用户关闭时三层完成存档写入与正常/异常上报，守护进程通知其余进程退出后最后写
  单例锁并退出。

### 启动流程（目标）

1. 用户启动入口可执行文件 → 守护进程启动。
2. 检查单例锁：已锁定 → 报告并退出；未锁定 → 检查固件状态。
3. 检查固件：
   - **存在 pending 更新请求**：校验新分区 hash → 运行最终目标包的测试脚本。
     - 校验/测试不通过：不应用分区改动 → 将旧分区克隆回已修改的新槽 → 执行还原
       脚本 → 使用旧分区启动并报警。
     - 通过：标记新槽为活动分区（应用分区改动）→ 启动新分区 `boot.py` → 等待三层
       就绪后才算成功：将新分区克隆到旧分区（覆盖旧槽，作为下次安装基线）、清除
       pending 与 modified、更新 hash/版本、清理事务目录。
     - 应用新分区后、三层就绪前失败：回滚到旧分区并执行还原脚本，之后若旧分区也
       无法启动则进入紧急修复。
   - **无 pending**：校验当前分区 hash。
     - 一致：正常拉起 Python 解释器，执行 `code/boot.py`。
     - 不一致：警告用户分区可能被修改或包含恶意代码，让用户选择：
       - “是，我知道我在做什么”：按流程启动、不再提示，记录当前实际 hash 并标记
         `modified`；若以后内容再次变化（新 hash ≠ 记录值）仍再次警告；
       - “否，我没有修改”：走 OTA 同版本修复流程。
4. 守护进程退出前最后写单例锁并退出。

### 紧急下载 / 修复

- 仅在“固件首次就绪前”失败时判定为紧急故障并提示修复（原生对话框，自动化测试用
  现有 `MINDSPORTS_NO_POPUP` 类开关）：找不到或无法加载 `boot.py`、解释器无法启动
  入口、hash 不一致且用户选择未修改、新分区校验/测试失败、新分区首次启动超时或
  提前退出。应用就绪后的子进程崩溃按现有异常上报/弹窗处理。
- 修复流程：使用当前版本所在大版本的**全量包 + 到当前版本的增量链**安装到非活动
  分区，按正常 OTA 校验/切换流程生效；离线或安装失败报告错误并退出，不破坏当前
  分区；成功后清除 `modified`。
- 优先级：先处理 pending 校验/回滚；回滚后的旧分区仍启动失败才进入当前版本紧急修复。

### 控制通信（目标）

- 守护进程在正常模式下监听 loopback HTTP JSON 控制接口（`127.0.0.1`、端口 0），
  将地址与随机 token 写入 `tmp/runtime/daemon.json`；后端/前端通过既有 REST/SSE
  转发检查更新、请求更新、确认覆盖修改、查询状态/结果等请求。
- 保留文件请求/响应队列作为回退方案（`tmp/runtime/control/` 下请求/响应 JSON
  文件，守护进程轮询处理）。
- 紧急修复/分区修改警告使用原生对话框；自动化测试沿用 `MINDSPORTS_NO_POPUP` 类
  开关禁用弹窗。

### 状态文件（目标）

`bin/` 下拆分保存，全部原子写入（JSON，hash 用 `{"hash": "<sha256-hex>"}`）：
- `bin/firmware.hash`：活动分区当前记录 hash；
- `bin/modified`：`{"modified": bool}`；
- `bin/pending.json`：`{txn_id, from_version, target_version, target_slot, target_hash,
  packages: [...], created_at}`；
- `bin/partition.json`：`{active_slot: "A"|"B", ...}`；
- `bin/version.json`：`{current_version, releases: [...], fetched_at}`，`releases`
  缓存 GitHub 正式发行版列表（版本/tag、类型、资产 URL 与 SHA-256 摘要等）；
- `bin/daemon.lock`：主单例锁；安装器模式另用独立 `installer.lock`。

### OTA 流程（目标）

- **检查更新**：守护进程从 GitHub 获取正式 release 列表（不含 draft/prerelease），
  保存/缓存到版本信息文件，与当前版本比对。手动检查始终反馈结果/错误；通用设置
  提供 `auto_check_update` 开关（默认关闭），开启后**每次应用启动后自动检查一次**，
  有可用新版本时应用内非阻塞提示用户，不自动下载；自动检查失败静默并写日志。
- **版本命名与排序**：
  - 大版本 tag 形如 `vA.B`（如 `v1.0`、`v1.1`、`v2.0`，不含 `+`）；
  - 小版本 tag 形如 `vA.B+C.D`（如 `v1.0+0.1`），隶属于其前面的 `vA.B` 大版本；
  - 比较时先按数字比较大版本号，同一大版本内按数字比较 `C.D`；排序示例：
    `v1.0 < v1.0+0.1 < v1.0+0.2 < v1.1 < v1.1+0.1 < v2.0`；
  - 每个大版本发布全量包；每个小版本发布相对前一个版本（大版本基线或上一个小版本）
    的增量包；
  - “目标版本及以前的最后一个大版本”= tag 不含 `+` 且 ≤ 目标版本的最后一个版本。
- **更新请求**：
  - 检查分区是否已修改：已修改 → 提示用户确认继续（会覆盖修改）；未修改 → 继续。
  - 包选择规则：
    - 目标版本及以前最后一个大版本与当前版本所在大版本相同，且分区未修改：
      只下载增量包；跨多个小版本时按版本升序下载多个增量包；
    - 分区已修改且同大版本：同时下载当前大版本全量包 + 到目标的增量链；
    - 跨大版本：下载目标大版本全量包 + 从该大版本到目标的增量链。
  - 多个版本包按版本升序在**同一安装事务、同一非活动槽**中依次合并目录、配置/
    执行触发器，最后校验目标版本 hash；每个包自身必须完整携带自己的 `restore`
    （不依赖前后包，可单独安装），失败时逆序执行相关包的 restore。
- **安装（守护进程安装器模式）**：
  - 下载包放入 `tmp/ota/<txn>/` → 使用特定参数启动独立守护进程（安装器模式，
    使用独立 `installer.lock`，不占主单例锁）执行安装。
  - 用户确认更新后，主程序先停止游戏会话并冻结对 `data/` 的写入（保留窗口显示
    安装进度），安装器再执行目录操作与触发器；安装完成后主程序提示重启。
  - 校验下载包完整性（SHA-256，说明文件校验）→ 解压 → 读取说明文件与分区状态 →
    按指令在非活动槽执行克隆/移动/合并/删除/覆盖 → 按条件顺序执行触发器脚本 →
    写 pending（含目标槽、目标版本、目标 hash、事务/包信息）→ 退出。
  - 任一触发器/文件操作失败立即中止、不写 pending，并对相关包执行还原脚本。
  - 安装完成后的交互提供“立即重启”和“稍后”：立即重启走正常关闭流程（守护进程
    最后退出、释放单例锁）后重新启动入口可执行文件；稍后保持窗口打开但维持
    `data/` 冻结，下次启动时再执行 pending 校验与切换。
  - 安装成功并完成分区切换与克隆后清理 `tmp/ota/<txn>/`。
- **还原脚本失败**：若还原脚本自身失败，不得继续启动旧分区应用；保留
  `tmp/ota/<txn>/` 备份与日志，原生弹窗报告致命错误与日志/备份路径，守护进程以
  非零退出，等待用户手动修复或重装。
- **固件 hash 与完整性**：
  - 固件分区 hash = SHA-256 确定性树哈希（按相对路径排序，覆盖路径、文件内容、
    符号链接目标；排除 `__pycache__/`、`*.pyc`、临时文件）；运行子进程设置
    `PYTHONDONTWRITEBYTECODE=1`，运行期禁止写入固件分区。
  - 说明文件记录目标固件总 hash 与文件级 SHA-256；下载包先按 GitHub release 资产
    摘要（无摘要时用发行版校验文件 SHA-256）校验，解压后按说明文件逐文件校验；
    暂不要求 GPG 签名。

### OTA 包结构（目标）

- 压缩包为 ZIP，顶层包含 `manifest.json`（说明文件 JSON）、`firmware/`（镜像目标
  分区的文件载荷）、`triggers/`、`tests/`。
- **说明文件**：schema 版本、版本号、包类型 `full`/`incremental`、增量基线版本、
  目标固件 hash、文件级 SHA-256 表、有序操作指令、`triggers`（带可选版本条件，
  按原始已安装版本与目标版本判定）、`restore`（特殊触发器，**每个包各自声明
  一个**）、`tests`。
- **操作指令 `operations`**（有序数组，`source` 相对解压后的包根目录，`dest`/`path`
  相对目标分区根目录；拒绝绝对路径、`..` 与越界符号链接）：
  - `{"op":"merge","source":"firmware/code","dest":"code"}`：目录/文件合并（覆盖
    同名文件）；
  - `{"op":"delete","path":"resources/old"}`：删除路径；
  - `{"op":"move","source":"resources/a","dest":"resources/b"}`：分区内移动/重命名；
  - `{"op":"overwrite","source":"firmware/boot.py","dest":"code/boot.py"}`：单文件覆盖。
  - **全量包**：清空非活动槽后把 `firmware/` 内容作为分区根写入，再按需执行
    `operations`；**增量包**：克隆活动槽到非活动槽后按序执行 `operations`。
- **触发器 / 测试 / 还原脚本进程接口**：
  - 统一用 `lib/` 的 Python 启动，`cwd` 为解压后的包目录；设置环境变量
    `MINDSPORTS_ROOT`、`MINDSPORTS_DATA_DIR`、`MINDSPORTS_TMP_DIR`、
    `MINDSPORTS_LIB_DIR`、`MINDSPORTS_FIRMWARE_DIR`（新/目标分区）、
    `MINDSPORTS_FROM_VERSION`、`MINDSPORTS_TO_VERSION`、`MINDSPORTS_TXN_DIR`、
    `MINDSPORTS_PACKAGE_DIR`、`MINDSPORTS_PACKAGE_VERSION`、`MINDSPORTS_FAILURE_STAGE`
    （仅 restore：`trigger`/`test`/`boot`）；并设置 `PYTHONDONTWRITEBYTECODE=1`。
  - 触发器/还原脚本必须把外部改动备份到 `$MINDSPORTS_TXN_DIR/backup/<package-version>/`；
    非 0 退出或超时即失败（触发器默认 120s，说明文件可覆盖）；输出写入
    `tmp/runtime/` 日志。
  - 测试仅执行**最终目标包**的 `tests/*.py`；在切换前用新分区代码/资源和 `lib/`
    Python 运行；工作数据使用隔离临时数据目录（不得修改真实 `data/` 与固件分区）；
    按文件名排序执行，退出码 0 通过，默认单脚本 60s、总计 300s（说明文件可覆盖）。
  - 触发器按包顺序与包内顺序执行；安装失败、测试失败、首次启动失败时按包逆序执行
    相关包已声明/已执行还原脚本。
- 分支流程：从 `feature/chessdual-integration` 当前 HEAD 新开分支实施；完成后本地
  与 `main` 交换；远端推送待解决大文件（Chromium >100 MiB）与受保护分支问题后再做。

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
