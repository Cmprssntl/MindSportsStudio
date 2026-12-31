# data/lang/ — 可编辑翻译文件

分发时用户可以直接查看和修改本目录下的 JSON 翻译文件，无需改动程序代码。

约定：

- 文件名使用 BCP 47 语言标签，例如 `zh-Hans.json`、`en.json`、`ja.json`。
- JSON 使用 UTF-8、`ensure_ascii=False` 风格；键名保持扁平或按模块分组，
  各语言文件的键集合应保持一致。
- 后端以 `GET /lang/<文件名>` 暴露本目录，方便在浏览器/Chromium DevTools 中
  调试翻译内容；路径穿越请求会被拒绝。
- 翻译文件不包含可执行代码；缺失键时回退到 `zh-Hans.json` / 代码内默认值。
- 语言目录由 `firmware/code/mindsports/paths.py` 的 `lang_dir()` 统一解析，
  可用 `MINDSPORTS_ROOT` 整体移动分发包；OTA 触发器可为新版本补充语言键。
