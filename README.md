# 数学备课工作台

## 项目总结

作为一名独立老师，最难的是给学生备课，每次备课都需要花很长时间。为了解决这一痛点，我开发了该款独立备课助手，类似于备课网，只需要导入资料（支持PDF格式以及word文档格式），然后从资料库里的多份资料中选择对应的知识点以及习题，即可生成一份学生的专属教案，大大缩减了备课时间。程序支持导入书页、核对公式与图形、调整题目顺序，最后导出可继续编辑的 LaTeX 和可打印的 PDF。目前只支持数学这一科目，后续有时间时或许我会优化优化，做成一个全科目的备课助手。欢迎各位有需求的教师使用！

## 课堂示例 · 圆的方程

以下为示例。

[原创观测卡](examples/circle-observations.pdf) · [一页教案 PDF](examples/lesson.pdf) · [可编辑 LaTeX](examples/lesson.tex)

![圆的方程课堂活动，含两条路线、四个观测点和三道练习](examples/lesson-preview.png)

在独立书库导入观测卡，经工作台手动录入一个知识点和三道练习，校对后通过导出接口生成教案。公开版补上整理者署名后用 XeLaTeX 重新编译。四个条目的来源均为观测卡第 1 页。

<details>
<summary>展开教师核对要点</summary>

1. 弦的中点分别是 `(2, 4)` 和 `(2, -3)`。两条水平弦共用垂直平分线 `x = 2`。设圆心为 `(2, b)`，由 A、D 到圆心等距可得 `16 + (4 − b)² = 9 + (−3 − b)²`。化简得 `b = 1`，再代回得半径为 5。边界方程为 `(x − 2)² + (y − 1)² = 25`。
2. 北线横坐标从 −2 到 6 有信号。车从 −5 出发，速度为每秒 2 米，进入时刻为 1.5 秒，离开时刻为 5.5 秒，连续接收 4 秒。从横坐标 7 到 10 的实际路段已完全越过出口。
3. 在 `y = h` 上，若能截到圆盘，截得的弦长为 `2√(25 − (h − 1)²)`。至少 3 秒对应弦长至少 6 米，因此 `(h − 1)² ≤ 16`，即 `−3 ≤ h ≤ 5`。路线横坐标范围覆盖整条弦，两端取等时均恰好收到 3 秒信号。

</details>

## 教师如何使用

1. 导入 PDF，指定学段和资料类型。从书签或识别结果建立章节；任务按页处理并保存进度。
2. 使用已登录的 Codex CLI 或配置好的兼容视觉的 API 提取题目与知识点。程序检查 JSON 结构、页码、难度字段和 LaTeX 片段，将不完整的页交给教师核对。教师可对照原页编辑公式和 TikZ。
3. 选定条目、调整顺序，生成教案。导出目录包含 `lesson.tex`、`lesson.pdf` 与 `sources.json`，可按条目的资料名和 PDF 物理页追溯输入。

React 和 KaTeX 负责界面与阅读预览，Python 本地 HTTP 服务负责资料和任务，SQLite 保存书库及进度，PyMuPDF 渲染原页，XeLaTeX 做最终排版。模型识别与离线选题导出可以分别使用。

## Windows 安装与启动

需要 Python 3.12、Node.js、pnpm。PDF 排版需要能从当前终端运行的 XeLaTeX，以及 ctex、TikZ、pgfplots 等模板依赖。空书库即可启动。

```powershell
conda create -p "F:\Codex working places\envs\beike" python=3.12
conda activate "F:\Codex working places\envs\beike"
python -m pip install -r requirements.txt
pnpm --dir frontend install --frozen-lockfile
$env:BEIKE_HOME = "F:\Codex working places\beike-data"
.\scripts\build.ps1
.\scripts\start.ps1
```

访问 `http://127.0.0.1:17865`。前台运行也可使用 `python -B -m beike.server`。如果当前终端限制运行 ps1，用下面的 Node 命令完成构建后前台启动即可。可选的模型连接在界面“识别与设置”填写。[进程配置示例](examples/windows-env.ps1)

```powershell
node frontend/node_modules/vite/bin/vite.js build --config frontend/vite.config.mjs --configLoader native
python -B -m beike.server
```

```powershell
python -B examples/reproduce_export.py --work-dir "F:\Codex working places\beike-demo"
$env:BEIKE_HOME = Join-Path "F:\Codex working places\qa" ([guid]::NewGuid().ToString())
python -B -m unittest discover -s tests -t . -q
node --test tests/appearance.test.mjs tests/blanks.test.mjs tests/choices.test.mjs tests/readingMemory.test.mjs tests/upload.test.mjs
```

测试会反复初始化隔离书库，运行测试请使用上面的新目录。

主要实现见 [识别队列](beike/recognition.py)、[资料导入](beike/library.py)、[导出接口](beike/server.py) 和 [LaTeX 编译](beike/latex.py)。
