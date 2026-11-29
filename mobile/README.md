# Android 17 原生外壳（Material 3 Expressive + Live Updates + 必应地图 + Linux ARM64 CLI）

本目录实现了**完全零侵入核心代码**的 Android 17（API 37）外壳工程：
- **零修改 `core/`、`web/`、`desktop/`**：Windows 版本 100% 不受影响。
- **单代码源多端同步更新**：`mobile/android/app/build.gradle.kts` 在每次编译前自动同步仓库根目录的 `core/` 与 `web/`，并计算 SHA-256 指纹；App 启动时由 `AssetRuntimeSyncer` 增量解压到应用可写目录 `filesDir/neo_runtime/`（同时保留用户 `config.json` 与 `data/`），因此今后你在 Windows 版新增/修改任何 `core/` 或 `web/` 功能，重新构建 Android APK 即可自动同步。

## 核心特性

1. **Android 16/17 Live Updates 实时保活通知（`StudyLiveUpdateService.kt`）**
   - 使用官方 `Notification.ProgressStyle`（3 阶段彩色进度段 + 里程碑节点 + 追踪图标）+ `setRequestPromotedOngoing(true)` + `setShortCriticalText(...)`（状态栏胶囊短文本，如 `视频34%` / `AI思考` / `填3/10` / `需验证`）。
   - 自动订阅 `core.paths.event_bus`（不改 `core/bridge.py` 一行代码），实时解析刷课视频进度、章节跳转、已完成任务数、AI 推理/回填阶段及验证码人工提醒。
   - 前台服务（`specialUse`）+ 按需持有 `PARTIAL_WAKE_LOCK`（任务停止自动释放），通知栏直接提供「停止任务」和「打开」快捷按钮；Android 15 及以下自动降级为标准进度通知。

2. **Material 3 Expressive & Android 17 官方 UI 规范（`ui/`）**
   - `compileSdk = 37` / `targetSdk = 37` / `minSdk = 26`，Jetpack Compose + `MaterialExpressiveTheme` (`material3:1.5.0`) + Dynamic Color（Material You 壁纸取色同步注入共享 `web/` 控制面板）。
   - 完整 Edge-to-Edge、预测性返回手势（Predictive Back）、无方向锁定。
   - 基于 `WindowSizeClass` 自适应大屏：手机竖屏采用底部 `NavigationBar` 在「学习通 / 控制台」之间无损切换（双 WebView 常驻保活，切 Tab 不暂停视频）；平板/折叠屏/横屏自动切换为与 Windows 一致的左右双栏工作台。

3. **必应地图选点（`bing-map-picker.html` + `BingMapPickerSheet.kt` + `GpsBridge.kt`）**
   - 使用必应地图官方 Quadkey 中文瓦片（`ecn.t{s}.tiles.virtualearth.net`，免 API Key），支持「必应中文路网 / 必应混合卫星 / 必应纯卫星」切换。
   - 集成手机原生 GPS 定位（WGS-84 → GCJ-02 → 超星标准 BD-09），并复用后端 `/api/sign/map-search` 与 `/api/sign/map-confirm`（SSE 自动回填至签到面板）。

4. **Linux on ARM64 官方 CLI 适配（`android_cli_arm64.py`）**
   - 仅在 Android 进程内运行时挂载至 `core.cli_manager`，对接三个官方 Linux ARM64 源：
     - **Antigravity (`agy`)**：`manifests/linux_arm64.json`（SHA512 校验）
     - **Claude Code (`claude`)**：`downloads.claude.ai/claude-code-releases` 的 `linux-arm64-musl` 静态构建（SHA256 校验）
     - **OpenAI Codex (`codex`)**：GitHub Releases `codex-aarch64-unknown-linux-musl.tar.gz` 静态构建
   - **Android 10–17 W^X 执行说明**：Android SELinux 禁止在应用可写数据目录（`filesDir`）直接 `execve()` 二进制文件。若希望在 APK 内直接运行这 3 个 Linux ARM64 CLI，请在打包前运行脚本把官方静态包预置进 `jniLibs/arm64-v8a/lib<name>.so`（工程已开启 `useLegacyPackaging = true`，Android 允许直接执行 `nativeLibraryDir` 内的可执行文件）：
     ```bash
     python mobile/scripts/fetch_linux_arm64_clis.py --targets claude codex agy
     ```

## 构建步骤

1. 安装 **Android Studio（支持 Android 17 / API 37 SDK 与 JDK 17）**。
2. 打开工程目录：`mobile/android/`。
3. （可选）如需预置 Linux ARM64 CLI 到 APK 内，先运行 `python mobile/scripts/fetch_linux_arm64_clis.py`。
4. 点击 **Sync Project with Gradle Files** → **Build APK(s)**（Gradle 会自动从仓库根目录同步最新 `core/` 与 `web/`）。
5. 首次在 Android 16/17 真机运行后，点击顶部提示条「去开启」授予 **实时更新通知（Promoted Notifications）** 权限，即可在状态栏胶囊与锁屏体验完整的刷课实时进度保活。
