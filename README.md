# 超星学习通【破解版】（HTML 前端 + 系统原生 WebView + 跨端纯 Python 核心）

## 核心特性
- **零 Chromium 打包体积**：Windows 端直接调用系统自带 **Edge WebView2**，后期移植 Android / iOS 直接调用系统自带 **Android WebView / WKWebView**，独立运行环境仅约 **45 MB**。
- **HTML + CSS + JS 响应式前端（`web/`）**：PC 右侧边栏与手机竖屏界面共用同一套 HTML 前端，通过本地 HTTP + SSE 实时通信。
- **纯 Python 标准库核心（`core/`）**：零 PySide6/桌面 UI 依赖，可直接迁入 Android（Chaquopy / Termux）或 iOS 工程。
- **全量自适应深浅色模式**：自动检测并实时跟随系统深色/浅色模式（包括 Windows 原生标题栏、顶部导航栏、输入框/按钮、分割条、WebView2 内核以及 HTML 前端全部控件）。
- **可选整体主题**：在「账号与 AI 设置 → 外观与主题」选择 **Mica 云母**（默认保留原有主题）或 **Acrylic 磨砂**，自动保存并即时切换。Windows 原生窗口与右侧控件同步使用所选材质；系统关闭透明效果或不支持原生材质时，原生窗口回退为实体底色，壁纸仍按独立设置显示。
- **实时分栏拖动**：地址栏随分栏同步调整并重绘，拖动期间暂停动态壁纸，松手后恢复。
- **壁纸背景**：同一位置的「wallpaper壁纸背景」支持「我的图片」（上传、拖入、粘贴，上限 30MB）和本地 Wallpaper Engine 订阅库。图片、视频直接读取，Scene 通过 [webwallgl](https://github.com/oneincase/webwallgl) 渲染，保留 MIT 许可证；不兼容的动态壁纸回退到预览图。提供适配、位置、遮罩、模糊和场景帧率设置，任务运行或页面隐藏时暂停动态背景。壁纸只显示在右侧控制台，背景层不接收点击；两种整体主题均可使用壁纸。
- **CLI 账号授权接口完整保留（不内置二进制）**：默认不包含 `agy` / `claude` / `codex` 可执行文件，支持每个 CLI 独立选择「系统已安装 / 软件内置 (`tools`) / 自动 / 自定义路径」，点击「登录授权」自动跳转并后台自动检测授权结果，状态检测支持置灰防连点与 10 秒超时恢复。

## 目录结构
- `xuexitong cracked.exe`：原生 Windows GUI 启动器（零黑框，支持固定到任务栏）
- `app.py`：统一启动入口（默认启动 Windows Edge WebView2 双栏工作台；支持 `--web-only` 纯后端模式）
- `core/`：纯 Python 核心（配置、学习通 DOM 脚本、AI 推理、CLI 接口管理、WebView 桥接、HTTP/SSE 服务）
- `web/`：HTML/CSS/JS 前端界面
- `desktop/`：Windows Edge WebView2 桌面外壳（支持 `FrameCreated` 跨域 iframe 扫描、CDP 精准截图、Cookie 持久化）
- `core/wallpaper.py`、`web/wallpaper.js`、`web/wallpaper.html`：壁纸发现、设置与渲染；自定义图片保存在当前用户数据根目录的 `data/wallpaper_custom/`。
- `desktop/windows_material.py`、`web/appearance.css`：可选 Acrylic 材质与玻璃控件样式。
- `mobile/`：Android/iOS 手机移植适配层与参考代码
- `runtime/`：独立便携 Python 3.12 运行环境（内置 `pywebview` 桥接库）

## 快速启动
- **Windows（推荐）**：直接双击 `xuexitong cracked.exe`（支持右键固定到任务栏/开始菜单、支持参数透传如 `xuexitong cracked.exe --web-only --port 8765`）
- **Android Termux / macOS / Linux**：运行 `./start.sh` 或 `python3 app.py --web-only --port 8765`

## 回归检查

`runtime\python.exe -B -m unittest discover -s tests -v` 使用临时用户数据目录，检查旧配置兼容、材质与 AI 配置独立保存、图片上传、壁纸文件范围读取及原有接口。不会使用真实账号或浏览器资料。原生材质的最终效果需要在 Windows 桌面窗口中验证。
