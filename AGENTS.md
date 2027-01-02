# AGENTS.md

Guidance for coding agents working in this repository.

## Project

**MindSportsStudio** — a desktop platform integrating many mind sports (chess,
bridge, …). The architecture framework is implemented and runnable; `demo`
and a full `chess` plugin (career ranked/casual + sandbox, Stockfish 19 and
custom UCI engines, move annotations + background analysis) exist. `bridge` is
not migrated yet.

Distributed with a single firmware payload plus A/B runtime slots (only the
daemon may be packaged as a binary). Keep the distribution layout clean and
resolve every path through `firmware/code/mindsports/paths.py`; never hard-code
relative `renderer/dist`, `lib`, `engines` or home-directory paths.

## 架构：A/B 固件分区 + OTA（已实现）

> 按用户 2026-12-31 手稿与多轮 grill 确认实现的新架构；迁移前旧结构说明已移除。

### 目录结构（已实现）

源码仓库采用新结构，只保存**一份固件载荷**；运行时/打包时复制生成 A/B 两个槽：

```
bin/        守护进程可执行文件（入口）与状态文件：
              daemon.lock、当前固件 hash、modified 标记、pending、分区信息、版本信息
lib/        仅大型、基本不变的外部程序：Python 运行时/依赖（含 python-chess）、
            Chromium headless shell、Stockfish、licenses/ 许可证与来源说明
firmware/   仓库内单份固件载荷：
              code/       boot.py 与第一方 Python 代码
              resources/  图片、HTML、渲染构建产物、audio/{espeak-ng,sfx} 静态资源
firmware/A, firmware/B   运行时/打包生成的两个固件槽（不入库；不存放 README/许可证）
README、LICENSE 等自述/许可证文件放在发行根目录（仓库 root）
data/       用户可修改数据（自定义引擎、存档、统计、settings 等）与语言文件 data/lang/
tmp/        临时目录；运行期日志、进程 JSON、Chromium profile 放 tmp/runtime/
            OTA 下载/解压/事务/备份放 tmp/ota/<txn>/
tests/      测试（开发用）
scripts/    构建/打包脚本
```

- 原 `program/mindsports/` 的 Python 代码已迁入 `firmware/code/`；渲染层源码位于
  `renderer/`，Vite 构建产物（`index.html`、`assets/*.js|css`、棋子 SVG）与棋类图标
  归 `firmware/resources/`。
- 原 `lang/` 已迁入 `data/lang/`；`data/` 只保留用户数据与语言文件，运行期产物在
  `tmp/runtime/`。测试通过环境变量覆盖数据/临时/状态目录。

### 进程模型（已实现）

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

### 启动流程（已实现）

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

### 控制通信（已实现）

- 守护进程在正常模式下监听 loopback HTTP JSON 控制接口（`127.0.0.1`、端口 0），
  将地址与随机 token 写入 `tmp/runtime/daemon.json`；后端/前端通过既有 REST/SSE
  转发检查更新、请求更新、确认覆盖修改、查询状态/结果等请求。
- 保留文件请求/响应队列作为回退方案（`tmp/runtime/control/` 下请求/响应 JSON
  文件，守护进程轮询处理）。
- 紧急修复/分区修改警告使用原生对话框；自动化测试沿用 `MINDSPORTS_NO_POPUP` 类
  开关禁用弹窗。

### 状态文件（已实现）

`bin/` 下拆分保存，全部原子写入（JSON，hash 用 `{"hash": "<sha256-hex>"}`）：
- `bin/firmware.hash`：活动分区当前记录 hash；
- `bin/modified`：`{"modified": bool}`；
- `bin/pending.json`：`{txn_id, from_version, target_version, target_slot, target_hash,
  packages: [...], created_at}`；
- `bin/partition.json`：`{active_slot: "A"|"B", ...}`；
- `bin/version.json`：`{current_version, releases: [...], fetched_at}`，`releases`
  缓存 GitHub 正式发行版列表（版本/tag、类型、资产 URL 与 SHA-256 摘要等）；
- `bin/daemon.lock`：主单例锁；安装器模式另用独立 `installer.lock`。

### OTA 流程（已实现）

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

### OTA 包结构（已实现）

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
- 分支流程：新架构在 `feature/ota-ab-firmware` 分支实施（基于
  `feature/chessdual-integration` HEAD）；完成后本地与 `main` 交换；远端推送待解决
  大文件（Chromium >100 MiB）与受保护分支问题后再做。

## Commands

```bash
# Build renderer -> firmware/resources/renderer (node_modules lives in renderer/)
./scripts/build_renderer.sh

# Verify project-vendored distro Chromium + license metadata (no network)
python3 scripts/verify_browser.py --check

# Run full app (auto-builds renderer if missing; browser is already vendored)
./run.sh                           # = python3 -m mindsports with env set

# Tests (self-bootstrap firmware/code into sys.path and PYTHONPATH)
python3 -m unittest discover -s tests -v

# Build the four release packages -> dist/release/ (with SHA256SUMS)
python3 scripts/package_release.py --targets all

# Individual modes for debugging
PYTHONPATH=firmware/code python3 -m mindsports.backend --runtime-dir /tmp/mss
PYTHONPATH=firmware/code python3 -m mindsports.boot --runtime-dir /tmp/mss [--no-chromium]
PYTHONPATH=firmware/code python3 -m mindsports.frontend --backend-url http://127.0.0.1:PORT
```

Python side is stdlib-only by design; do not add runtime deps without good reason.
Renderer is TypeScript + Vite, vanilla TS (no React). `pyproject.toml` maps
packages from `firmware/code` (`package-dir = {"" = "firmware/code"}`).

**Release packaging** (`scripts/package_release.py`, version from
`mindsports.__version__`, currently 1.0.0) produces four self-contained artifacts in
`dist/release/` (gitignored): Windows per-user NSIS installer
(`scripts/windows_installer.nsi`), Windows portable ZIP, Debian `.deb`, and Linux
portable `.tar.xz`. Every artifact bundles Python 3.12 (Tk + python-chess), the
platform Chromium headless shell (Windows uses Chrome for Testing 156.0.8078.80 in
`lib/chrome-headless-shell/win64`), Stockfish 19, eSpeak NG (Windows: `espeak-ng.exe`
+ `libespeak-ng.dll`), `data/lang/` and both A/B slots. Only the daemon is a
PyInstaller binary; its entry resolves `app_root` from `sys.executable` when frozen
(`paths.app_root`), so keep `firmware/` and `bin/` next to the executable. The Debian
launcher copies firmware/state into `~/.local/share/MindSportsStudio/runtime/` and
symlinks `lib/` to `/opt/mindsportsstudio/lib`. The build needs a prebuilt renderer,
`uv`, `wine` + Windows Python (PyInstaller), `7z`, `dpkg-deb`, and NSIS.
The large Chromium runtime directories `lib/chrome-headless-shell/linux64/` and
`win64/` are gitignored and intentionally absent from git history (GitHub rejects
files over 100 MiB); only `README.md`, `VERSION` and `licenses/` are tracked, while
all four release packages bundle the platform runtime. Keep the local `linux64/`
directory when building releases, and let browser-dependent tests skip on a fresh
clone without it.

## Architecture invariants

1. **Process chain:** `mindsports.daemon` (owns `bin/daemon.lock` via `flock` + PID
   metadata; OTA installer mode uses independent `bin/installer.lock`) ensures A/B
   slots/state exist in `bin/` and `firmware/A|B`, validates the active/pending slot
   hash and tests, then launches the Python interpreter on the active slot's
   `code/boot.py`. `boot.py` spawns the logic/render/user layers, waits for each to
   become ready, emits a stdout JSON `ready` event with all PIDs and exits; the
   daemon directly supervises the three layer PIDs (Linux subreaper to reap exit
   codes) and handles shutdown/failure.
   - **Logic layer:** `code/main.py` (`mindsports.backend.server`), port 0, writes
     `tmp/runtime/backend.json`, serves REST/SSE and `firmware/<slot>/resources/renderer`.
   - **Render layer:** bundled headless Chromium (`--remote-debugging-port=<port>`,
     `tmp/runtime/chromium.json`).
   - **User layer:** `code/tk.py` (`mindsports.frontend`), attaches to CDP and emits
     `ready`; headless shell gets `--show-window` and `frontend/window.py` renders
     `Page.startScreencast` PNG frames via Tk, forwards mouse/key events, syncs
     viewport via `Emulation.setDeviceMetricsOverride`, auto-accepts dialogs.
     `MINDSPORTS_NO_FRONTEND_WINDOW=1` disables the Tk window for tests.
   - **Bundled kernel default:** Linux x86_64 `chromium-headless-shell` from
     Debian 12 (bookworm) `156.0.8078.159-1~deb12u1`, shipped in release packages
     at `lib/chrome-headless-shell/linux64/` with `chromium-common` resources,
     bundled runtime shared libraries and `licenses/` (no startup download). The
     runtime directories are excluded from git history; metadata and licenses
     remain tracked.
     `browser.CHROME_HEADLESS_SHELL_VERSION` and vendor `VERSION` record the build;
     provenance/URLs/checksums/licenses live in the vendor `README.md` and project
     `README.md`. Precedence: `MINDSPORTS_CHROMIUM` override -> bundled -> system
     browsers. Headless shell takes URL positionally and `--no-sandbox`; full
     Chromium uses `--app=<url>`. `launch_chromium()` prepends the binary directory to
     `LD_LIBRARY_PATH`. `chromium.json` records `headless`.
2. **Daemon/boot IPC & control API:** boot stdout JSON lines (`events.emit()`) carry
   component_started/ready/error; children log to files and must never write boot
   stdout. Daemon listens on loopback HTTP JSON (`127.0.0.1:0`, token in
   `tmp/runtime/daemon.json`) with `status`, `update/check`, `update/install`,
   `update/status`; `tmp/runtime/control/` file request/response queue is the
   fallback. Backend forwards `/api/app/update`, `/api/app/update/check`,
   `/api/app/update/install`, `/api/app/update/status` to it.
3. **Shutdown/error rules:** Chromium/frontend exit 0 means user closed the window
   -> normal shutdown (exit 0). Any non-zero layer exit or boot failure before ready
   -> daemon terminates process group/layers, shows popup (`MINDSPORTS_NO_POPUP=1`
   disables), writes lock `state: "error"`, exits 1. Daemon always exits last and
   removes runtime JSON files (`backend.json`, `chromium.json`, `boot.json`,
   `exit.request`, `daemon.json`). Boot failures before first ready trigger the
   emergency same-version OTA repair prompt (`MINDSPORTS_PARTITION_CHOICE` /
   `MINDSPORTS_REPAIR_PROMPT` knobs for tests).
4. **Backend stays headless/pure logic.** Games implement `Game` / `GameSession`
   in `firmware/code/mindsports/backend/games.py` and register in `registry.py`. The
   chess plugin lives in `firmware/code/mindsports/backend/chess/` (`session.py` owns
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
   `rematch` only after game over. Human moves can be staged before commit via
   `{"type":"move", ..., "defer":true}`; the backend returns `pending_move` and a
   preview board while the mover's clock keeps running, then `confirm_move`
   commits/presses the clock (time forfeit still applies if flagged) and
   `cancel_move` reverts without counting a takeback (`undos`). The renderer
   defaults to manual confirmation with confirm/cancel buttons beside each
   player's clock (also in clockless correspondence games); general setting
   `auto_confirm_move` (in `data/settings.json`, default false) restores immediate
   moves. Optional Lichess integration uses `data/settings.json`
   `lichess_api_token` (validated only after `/api/account` succeeds) and profile
   ops `lichess_status`/`lichess_games`/`lichess_challenge_ai`/`lichess_move`/
   `lichess_resign`/`lichess_puzzle`/`lichess_puzzle_move` backed by
   `backend/chess/lichess.py` (`MINDSPORTS_LICHESS_API_URL` test override).
   Career (ranked/casual) and sandbox setup share one unified form: the top
   `.cselect` chooses “本地对局 / Lichess 外部对弈” (Lichess option disabled
   until the token is validated), followed by 执棋, 对手棋力 and 时间控制
   (通讯棋不限时 / presets / 自定义 minutes+increment inputs). A single primary
   start button is rendered per form. Lichess has no standalone games page:
   selecting Lichess uses an `external:"lichess"` session with
   `lichess_game_id` (attach an ongoing game) or `lichess_challenge` (challenge
   Lichess AI). Lichess AI challenges support realtime (clock fields) and
   unlimited/correspondence (omitting `clock.limit`/`clock.increment`/`days`).
   Ranked Lichess only matches the Lichess AI with the level forced from the
   player's rating; casual Lichess offers either Lichess AI (selectable levels
   1–8) or a human opponent; sandbox Lichess is human-only (no machine vs
   Lichess AI; the backend rejects AI challenges in sandbox). Human opponents
   are attached from ongoing Lichess games. Such sessions are implemented by
   `backend/chess/external.py`
   (`LichessBoardSession`), expose the regular `snapshot()`/`apply()` protocol
   with `external:true`, sync moves/status/clocks through the Board API NDJSON
   stream, and support staged confirm/cancel, move, resign and draw. Career
   Lichess results are recorded via `apply_career_result`: ranked only matches
   the Lichess AI with its level chosen automatically from the player's rating
   using averaged estimates 960/1140/1360/1590/1800/2040/2360/2780 for levels
   1–8 (`lichess.ai_level_for_rating`, exposed in options as
   `lichess.ranked_ai_level`), updates Elo and aggregate stats; casual records
   history/detailed stats without changing rating; sandbox external games stay
   out of career history. External sessions are not persisted as
   `active_career`. Lichess puzzles remain a standalone page on the chess
   select screen immediately before 设置, with a difficulty `.cselect`
   (`easiest/easier/normal/harder/hardest`, passed to `/api/puzzle/next`) and a
   single set of daily/next buttons; both external play and puzzles stay
   disabled until the token is validated. Board rendering highlights selected
   squares, legal targets/captures, last move, checks (also in puzzles) and
   replays. Both game and puzzle boards play move/capture/check/end sounds and
   optional Chinese move announcements via `renderer/src/audio.ts`; settings
   `board_sound_enabled` and `move_announce_enabled` (default true) toggle them.
   The Tk user layer (`frontend/window.py`) forwards Ctrl+V / Shift+Insert from
   the Tk clipboard via `Input.insertText`, plus Ctrl+C/X/A, so inputs such as
   the token field support paste.
   ACPL (`avg_cp_loss`) averages each move's
   optimal-solution evaluation gap (`loss_cp` = max(0, optimal POV eval −
   post-move POV eval)) and is recomputed for career and sandbox games when
   post-game analysis arrives.
   Unfinished career games are persisted to `<data>/chess_active_game.json` and
   restored by `ChessGame` on startup (`options.active_career` + resume UI);
   sandbox games are never persisted. Backend serves `firmware/<slot>/resources/renderer`
   and the REST/SSE API; renderer and frontend must not own authoritative game
   state. Renderer source lives in `renderer/src/` (`app.ts`, `chess/gameView.ts`,
   `chess/board.ts`, `types.ts`); screens: title -> select with career above sandbox,
   collapsible/scrollable career data, no switch-mode on select -> setup/settings ->
   game. General settings (title page -> 通用设置) hold UI scale (CSS zoom +
   `--ui-scale`, default 110%), `auto_check_update` (default off) and manual
   update check/install. Chess settings keep engine management + board annotation
   preference + move animation duration (`animation_ms`, options 0/200/400/650/900,
   default 400) + sound/announcement toggles. Settings persist via
   `GET/POST /api/settings` to
   `<data>/settings.json`; `localStorage` is fallback. Board animation defers
   snapshots arriving mid-animation, ignores stale responses, animates queued moves
   sequentially; captures fade out at landing. Native `<select>` is avoided
   (headless-shell/Tk cannot interact); use in-page `.cselect`. `POST /api/app/exit`
   writes `tmp/runtime/exit.request`. The renderer board
   (`renderer/src/chess/board.ts`) draws SVG pieces from `renderer/public/pieces/`
   (copied to `firmware/resources/renderer/pieces/` on build), animations,
   arrows, badges and promotion picker; replay is display-only. Board cues stay
   to the basic synchronized set (selected square, legal moves, last move,
   check); puzzle hints follow a two-stage flow via profile op
   `lichess_puzzle_hint` (`stage: "piece"` highlights the piece to move,
   `stage: "solution"` returns `from`/`to`/`san`/`line` for the “查看解答”
   button). Lichess puzzle parsing prefers `puzzle.fen`/`puzzle.lastMove` and
   only falls back to PGN+`initialPly`, rejecting unsolvable payloads.
   The puzzle page has a single button (“获取谜题” before the first load,
   “下一题” afterwards; no daily-puzzle button), does not auto-advance on
   completion, and supports preset / account-recommended / custom target
   difficulty (custom ratings map to the nearest Lichess preset delta relative
   to the account puzzle rating). Puzzle totals (successful/failed moves,
   completed/solved-without-answer/no-hint/no-wrong/perfect counts with rating
   averages, hints used, answers viewed, skipped count) persist in
   `data/chess_profiles.json` (`ProfileStore.puzzle_stats`, profile ops
   `lichess_puzzle_stats` / `reset_puzzle_stats`); the stats panel lives on
   the select screen under the career panel with a reset button. Fetching
   puzzles replays recently served puzzle ids through
   `POST /api/puzzle/batch/solve` so the Lichess selector stops repeating them
   (`next_puzzle(solved_ids=...)`, `PUZZLE_RECALL_LIMIT`). A completed puzzle
   stays immutable until “下一题”; if the selector hands back the puzzle
   currently in progress it keeps the player's progress instead of resetting
   the board, and a board that was rolled back to its start while marked
   solved is unlocked (`_puzzle_is_reset_to_start`). The puzzle board's
   orientation is fixed to `solver_color` (the colour the solver moved first),
   never derived from the live `turn`: after the last move the turn flips and
   the renderer used to rotate the whole board 180° on completion. Voice
   announcements speak explicit from/to squares
   with Chinese rank numerals (`spokenMoveAnnouncement`) instead of raw SAN.
   Audio/announcements are played by the logic layer via `POST /api/audio/play`
   (see invariant 11), not browser Web Audio/SpeechSynthesis.
5. **Renderer API:** `GET /api/health`, `GET /api/catalog`,
   `GET /api/games/<id>/options`, `POST /api/games/<id>/sessions`,
   `POST /api/games/<id>/profiles` (game-specific ops such as chess engine
   add/remove/measure/install), `GET /api/sessions/<id>`,
   `POST /api/sessions/<id>/actions`, `DELETE /api/sessions/<id>`,
   `GET /api/events` (SSE), `GET/POST /api/settings`,
   `GET /api/audio/status`, `POST /api/audio/play` (`type: "sound"` with
   `name`, or `type: "announce"` with `text`; honours the sound/announcement
   setting gates and stays available while `data.freeze` exists),
   `GET /api/app/update|/status`, `POST /api/app/update/check|install`,
   `POST /api/app/exit`, plus static `/lang/<file>` for editable translations.
   Keep JSON shapes in sync with `renderer/src/types.ts` and `renderer/src/chess/`.
   While `tmp/runtime/data.freeze` exists (update installed/awaiting restart),
   non-update backend write endpoints return HTTP 423.
6. **Chess rules/details:** `chess` plugin depends on `python-chess` (optional
   dependency `chess`; `require_chess()` probes `lib/python/site-packages`,
   `.venv` and sibling ChessDual venv). Bundled Stockfish 19 lives at
   `lib/stockfish/stockfish` (gitignored) and falls back to `<data>/engines/stockfish`
   then `PATH`; custom engine paths never silently fall back to the bundled binary.
   Engine results/moves are validated against `board.legal_moves`. Engine
   calibration (`measure_engine` -> `engines.calibrate_engine_rating`) plays
   short alternating-colour games against known-strength anchors (Stockfish
   restricted through UCI_Elo 1320–3190, or built-in Minimax below that; the
   old Random/Greedy built-ins were removed and stale profiles are migrated),
   adjudicates long games with a full-strength Stockfish eval,
   and fits the candidate Elo by maximum likelihood from the match scores.
7. **Runtime/data/state dirs** are resolved only through
   `firmware/code/mindsports/paths.py`: root `bin/` holds `daemon.lock`,
   `installer.lock`, `firmware.hash`, `modified`, `pending.json`, `partition.json`,
   `version.json`; root `tmp/runtime/` holds logs, `backend.json`, `chromium.json`,
   `boot.json`, `daemon.json`, `chromium-profile/`, `update-status.json`,
   `data.freeze`, `control/`; root `tmp/ota/<txn>/` holds OTA
   downloads/extractions/backups/test-data. `data/` holds user data and `data/lang/`.
   Env overrides: `MINDSPORTS_ROOT`, `MINDSPORTS_DATA_DIR`, `MINDSPORTS_RUNTIME_DIR`,
   `MINDSPORTS_TMP_DIR`, `MINDSPORTS_STATE_DIR`, `MINDSPORTS_LANG_DIR`,
   `MINDSPORTS_PYTHON`, `MINDSPORTS_GITHUB_API_URL` (tests),
   `MINDSPORTS_AUDIO_PLAYER`, `MINDSPORTS_DISABLE_AUDIO` (tests/overrides).
8. **Chromium discovery** is `MINDSPORTS_CHROMIUM` override then bundled
   `lib/chrome-headless-shell` then system binaries (`browser.find_chromium()`);
   extra flags via `MINDSPORTS_CHROMIUM_ARGS`.
9. **OTA/A-B firmware:** versions `vA.B` (major/full package) and `vA.B+C.D`
   (small/incremental package attached to `vA.B`). `ota/versioning.py` parses/sorts
   and selects chains per rules (same major unmodified -> incrementals only; modified
   same major -> current major full + increments; cross major -> target major full +
   increments; emergency repair -> full + increments up to current). `ota/state.py`
   computes deterministic SHA-256 tree hash excluding `__pycache__`/`*.pyc`/`*.tmp`,
   clones/rebuilds slots, seeds fresh roots from `firmware/code|resources`.
   `ota/updater.py` fetches stable GitHub releases, caches in `bin/version.json`,
   downloads/verifies ZIPs, selects packages. `ota/package.py` validates manifests
   (JSON: schema/version/kind/base_version/firmware_hash/files/operations/triggers/
   restore/tests/timeouts), safely extracts ZIPs, applies ordered operations
   (`merge`/`delete`/`move`/`overwrite`, path-traversal/symlink checks), runs
   conditional triggers and restore scripts via bundled/lib Python with the agreed
   env vars and backup dir `$MINDSPORTS_TXN_DIR/backup/<package-version>/`, runs final
   package tests in isolated data dir, writes `pending.json`, rolls back and mirrors
   slots. `ota/service.py` manages downloads/jobs/installer subprocess
   (`daemon --install-ota <txn>`)/emergency repair; update install writes
   `tmp/runtime/data.freeze`. Package selection expects each release to attach a
   `.zip` asset and `sha256:` digest (or checksum asset).
   - **Operations:** `merge` copies selected paths into partition (overwrite),
     `delete` removes target path, `move` moves target path (falls back to package
     source copy), `overwrite` copies one package file to target. Full package wipes
     inactive slot and copies `firmware/` as root; incremental clones active slot
     then applies operations. Zip entries and operations reject absolute paths, `..`,
     and escaping symlinks.
   - **Triggers/tests/restore:** manifest triggers are ordered with optional `when`
     (`from`/`to`/version list/comparators, evaluated against original installed and
     target versions); per-package `restore` is a special declared script; failures
     run restore scripts in reverse package order. Tests run only from the final
     target package, executed with new slot code/resources via `lib/` Python and an
     isolated temporary data dir, exit code 0 pass, default 60s/test and 300s total.
   - **State files (all JSON, atomic):** `bin/firmware.hash` `{hash}`,
     `bin/modified` `{modified}`, `bin/pending.json`
     `{txn_id, from_version, target_version, target_slot, target_hash, packages,
     created_at, txn_dir}`, `bin/partition.json` `{active_slot}`, `bin/version.json`
     `{current_version, releases, fetched_at}`. On pending validation/test/boot
     failure: mirror old->target, run restores, clear pending, boot old and report;
     after new slot's layers become ready: mirror target->old, update hash/version,
     clear modified/pending, remove txn dir.
10. **Renderer/language/license resources:** `firmware/` is read-only runtime
    payload; `renderer/` holds dev TS/Vite source; build output goes to
    `firmware/resources/renderer/`, never back into `renderer/`. The vendored
    Chromium bundle lives in `lib/chrome-headless-shell/` and is verified with
    `scripts/verify_browser.py`; README/LICENSE self-description/license files live
    at distribution root (not inside firmware slots). `data/lang/<BCP47>.json` are
    user-editable translations served at `/lang/<file>`; `renderer/src/i18n.ts`
    bundles `zh-Hans.json` as fallback and merges the editable file at startup
    (`t()`/`th()`, `{name}` placeholders); `mindsports/i18n.py` serves the
    backend `tr()` keys from the same file. Sixteen translated catalogues ship
    alongside zh-Hans (`zh-Hant`, `en`, `ja`, `ko`, `fr`, `de`, `es`, `pt`,
    `ru`, `it`, `ar`, `hi`, `th`, `vi`, `id`, `tr`); general settings offers a
    language selector persisted as `ui_language` (default `zh-Hans`), which
    reloads `/lang/<locale>.json` for the renderer and switches the backend's
    `tr()` catalogue via settings.json. Empty-string keys mean the text is
    intentionally omitted and must render blank (do not fall back to the key or
    filler). Never write user data or build output into the firmware payload.
    UI styling follows the repository-root `DESIGN.md` (warm canvas, tonal white
    surfaces, pale-sky primary pills, rounded cards, spacing tokens); light is
    default, `[data-theme="dark"]` mirrors it, and general settings persist
    `ui_theme` (`system`/`light`/`dark`, default `system`).
11. **Local audio/announcements:** `mindsports/audio.py` resolves assets through
    `paths.bundled_sounds_dir()` (`firmware/resources/audio/sfx/` Lichess `sfx`
    pack, AGPLv3+, WAVs pre-converted) and `paths.bundled_speech_dir()`
    (`firmware/resources/audio/espeak-ng/` eSpeak NG binary + `libespeak-ng` +
    `espeak-ng-data`, GPLv3+; cmn Mandarin voice); license/source copies live in
    `lib/licenses/{espeak-ng,lichess-sfx}/` with `lib/licenses/README.md`.
    A single daemon worker thread synthesizes announcements to
    `tmp/runtime/audio/` (deleted after playback) and plays through the first
    working system player from `pw-play`/`paplay`/`aplay`/`ffplay`. Headless
    Chromium no longer gets `--mute-audio`, but gameplay audio relies on the
    backend endpoint so it works even when browser audio/speech is unavailable.
    All engine/helper subprocesses go through `mindsports/proc.py`'s
    `silent_subprocess_kwargs()` so Windows shows no console windows.

## Testing gotchas

- Test files start with a path bootstrap that inserts `root` and
  `root/firmware/code` into `sys.path` and exports `PYTHONPATH`; keep it when adding
  test modules (subprocess tests rely on `PYTHONPATH` finding `mindsports`).
- `tests/fakes/fake_chromium.py` imitates CDP `/json/list` for daemon integration
  tests; env knobs `FAKE_CHROMIUM_FAIL_AFTER` / `_FAIL_CODE` and
  `FAKE_CHROMIUM_EXIT_AFTER` simulate crash vs. user closing the window.
- Integration tests spawn real subprocesses (timeouts ~10s); keep cleanup in
  `finally`/tearDown and avoid shared fixed ports (backend uses port 0, CDP port
  allocated via `net.allocate_port()`).
- `firmware/resources/renderer` is generated, gitignored, and required for real runs;
  rebuild with `./scripts/build_renderer.sh` after editing `renderer/`.
- `tests/test_headless_kernel.py` launches the real bundled headless shell and
  asserts the CDP target title; `tests/test_cdp.py` verifies screencast + JS
  evaluation through `mindsports.cdp`. Both skip when
  `lib/chrome-headless-shell` is not populated. Keep
  `MINDSPORTS_NO_FRONTEND_WINDOW=1` in automated tests so Tk windows don't pop up
  (and tests work without `DISPLAY`).
- `lib/chrome-headless-shell/linux64/` is shipped inside release packages (distro
  Debian build + runtime libraries), while git only tracks `licenses/`,
  `README.md` and `VERSION`; `lib/stockfish` stays locally provisioned/gitignored.
  A fresh clone without `linux64/` skips real-Chromium tests; extract it from a
  release package to run the full suite. Keep browser provenance, license files and
  `CHROME_HEADLESS_SHELL_VERSION` in sync when updating the vendored build.
- `tests/test_audio.py` covers bundled sound/announcement jobs with a fake audio
  player (including eSpeak NG synthesis from `firmware/resources/audio/` and temp
  cleanup); `tests/test_backend.py`
  covers the audio status endpoint and settings gating.
- `tests/test_ota.py` covers version ordering/selection, package install/rollback,
  restore ordering, hash exclusions, safe ZIP extraction, and the service installer
  subprocess flow (with a local HTTP release server). Daemon integration tests use
  temp `MINDSPORTS_STATE_DIR`/`MINDSPORTS_TMP_DIR`/`MINDSPORTS_RUNTIME_DIR` and seed
  `firmware/A|B` from the repo payload.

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
  isolated in `firmware/code/mindsports/frontend/` if a Qt shell is added later.
