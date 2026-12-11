# 超星学习通【破解版】（HTML 前端 + 系统原生 WebView + 跨端纯 Python 核心）

跨平台学习通辅助工作台：**纯 Python 标准库核心（`core/`） + 响应式 HTML/CSS/JS 前端（`web/`） + 系统原生 WebView 桌面外壳（`desktop/`）**。Windows 与 macOS 100% 共用业务核心与前端功能代码，修改 Windows 端功能时 macOS 自动同步。

## 支持平台

| 平台 | 桌面/移动端壳层 | 内置运行环境构建 | 安装包打包 |
| :--- | :--- | :--- | :--- |
| **Windows (x64 / ARM64)** | WinForms + 系统自带 Edge WebView2 | `build_runtime.bat` → `runtime/` | `installer_maker.bat` → `.msi` / `.exe` |
| **macOS (Apple Silicon / arm64)** | AppKit + 系统自带 WKWebView | `./build_runtime_macos.sh` → `runtime_macos/` | `./build_macos_app.sh` → `.app` / `.dmg` |
| **Android / iOS** | `mobile/android` & `mobile/ios` | 见 [mobile/README.md](mobile/README.md) 与 [mobile/ios/README.md](mobile/ios/README.md) | Gradle / Xcode |
| **Linux / Termux / 纯后端** | `--web-only` 本地 HTTP + SSE | 系统 Python 3.10+ | — |

## 核心特性

- **零 Chromium 打包体积**：Windows 调用系统 **Edge WebView2**，macOS 调用系统 **WKWebView**，独立便携运行环境仅约 **45~70 MB**（压缩安装包约 40 MB）。
- **单一代码源，双端同步**：`core/`（纯 Python 标准库，零 GUI 依赖）与 `web/`（HTML/CSS/JS）在 Windows 与 macOS 间完全共用；平台视觉差异仅通过原生窗口壳与局部样式覆写（`web/macos.css`）实现。
- **全功能学习通工作台**：
  - 自动识别页面模式（章节 / 作业 / 考试），支持跨域多层嵌套 iframe 扫描与 JS 执行、精准区域截图与长图拼接、Cookie 持久化与提取、软件层静音、防切窗前台伪装与任务运行防误触锁定。
  - 多合一签到引擎：普通、签到码、手势、位置（内置高德地图免登录选点）、二维码扫码及按课程查看签到历史。
- **多引擎 AI 与 CLI 一键按需下载（Windows & macOS arm64）**：
  - 支持 DeepSeek / 千问 / 智谱 / 豆包 / Kimi API 以及 **Antigravity (`agy`) / Claude Code (`claude`) / Codex (`codex`)** CLI 账号授权。
  - 仓库不内置任何 CLI 二进制；软件内支持 Windows 与 macOS (arm64) 官方源一键按需下载与校验（SHA256 / SHA512）、独立选择「系统已安装 / 软件内置 / 自动 / 自定义路径」、OAuth 自动弹窗与后台轮询授权。
- **平台原生视觉体验**：
  - **Windows**：完整跟随系统深浅色与强调色，支持 **Mica 云母 / Acrylic 磨砂** 切换、实时分栏拖动，以及自定义图片（最大 30 MB）与 Wallpaper Engine 壁纸背景（Scene 渲染基于 [webwallgl](https://github.com/oneincase/webwallgl)，保留 MIT 许可）。
  - **macOS (Apple Silicon)**：一体化透明标题栏 + Safari 风格导航栏（SF Symbols 悬停圆角图标按钮与圆角地址栏）+ 原生 `NSVisualEffectView` 毛玻璃背板，实时跟随系统深浅色、强调色与辅助功能设置。

## 目录结构

```text
.
├── app.py                   # 统一启动入口（自动按平台启动 Windows/macOS 桌面壳，支持 --web-only）
├── core/                    # 跨端纯 Python 核心（配置、DOM 脚本、AI 推理、CLI 管理、签到、壁纸、HTTP/SSE）
├── web/                     # 共享 HTML/CSS/JS 前端（含 Windows appearance.css 与 macOS 专属 macos.css）
├── desktop/                 # 桌面原生外壳（webview2_shell.py / macos_shell.py / windows_material.py）
├── launcher/                # 原生启动器源码（Windows Launcher.cs / macOS macos_launcher.m）
├── installer/               # Windows MSI / Bootstrapper 打包配置
├── mobile/                  # Android & iOS 移动端工程与桥接层
├── tests/                   # 跨平台自动化回归测试
├── build_runtime.bat        # Windows 便携 Python 3.12 运行环境构建脚本
├── installer_maker.bat      # Windows 安装包一键打包脚本
├── build_runtime_macos.sh   # macOS (arm64) 便携 Python 3.12 + PyObjC 运行环境构建脚本
├── build_macos_app.sh       # macOS (arm64) 独立 .app 与 .dmg 一键打包脚本
└── start.sh                 # macOS / Linux / Termux 通用启动脚本
```

## 快速构建与启动

### Windows
1. 首次运行 `build_runtime.bat` 构建便携环境 `runtime/` 并编译 `xuexitong cracked.exe`。
2. 直接双击 `xuexitong cracked.exe` 启动（支持参数透传，如 `xuexitong cracked.exe --web-only --port 8765`）。
3. 如需制作安装包，运行 `installer_maker.bat`。

### macOS (Apple Silicon / arm64)
1. 首次运行构建专用内置运行环境与原生启动器：
   ```bash
   ./build_runtime_macos.sh
   ```
2. 启动桌面版：
   ```bash
   ./xxtcracked-mac
   # 或 ./start.sh
   ```
3. 一键打包独立 `.app` 与 `.dmg` 安装镜像（输出至 `dist_macos/`，运行时用户数据持久化在 `~/Library/Application Support/xxtcracked`）：
   ```bash
   ./build_macos_app.sh
   ```

### Linux / Termux / 纯网页模式
```bash
python3 app.py --web-only --port 8765
```

## 回归测试

使用临时隔离的用户数据目录运行，不会读取或修改真实账号与本地配置：

```bash
# Windows
runtime\python.exe -B -m unittest discover -s tests -v

# macOS (arm64)
./runtime_macos/bin/python3 -B -m unittest discover -s tests -v
```

## 第三方许可

- `web/vendor/webwallgl.global.min.js`：[webwallgl](https://github.com/oneincase/webwallgl)（MIT License，见 [web/vendor/LICENSE-webwallgl.txt](web/vendor/LICENSE-webwallgl.txt)）
- `web/vendor/leaflet.js` / `leaflet.css`：Leaflet（BSD-2-Clause）
- `web/vendor/jsQR.js`：jsQR（Apache-2.0）
