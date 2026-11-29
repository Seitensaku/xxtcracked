# 学习计划 iOS

SwiftUI 应用，部署目标为 iOS 和 iPadOS 17。手机用标签页切换课程和学习计划，平板的常规宽度下并排显示。课程页用 `WKWebView` 打开学习通官方网页，由用户在网页上登录。学习计划支持添加、重命名、完成和删除任务，记录由 SwiftData 保存在本机。

## 原项目的结构

| 目录 | 职责 |
| --- | --- |
| `desktop/` | Windows 的 WebView2 外壳 |
| `web/` | 通过本地 HTTP 和 SSE 与后端通信的 HTML 控制台 |
| `core/` | Python 服务、浏览器桥接、课程与签到流程、AI 和 CLI 集成 |
| `mobile/android/` | Compose 界面、两个 Android WebView、通知和插件 APK |
| `mobile/android_bridge.py`、`mobile/android_study_data.py` | Chaquopy 桥接与 Android 课程数据适配 |

Android 的 Gradle 在构建时同步 `core/` 和 `web/`，Chaquopy 在 App 内启动 Python 服务。这个 iOS 工程采用原生 SwiftUI、WebKit 和 SwiftData，可以独立构建。网页会话由 WebKit 管理，个人学习计划与平台上的课程进度各自保存。

iOS 上的 Python 需要嵌入到 App 内。Android 的 Linux ARM64 CLI 和 APK 插件依赖其本机运行环境，无法直接迁移到 iOS。进度展示可用 ActivityKit 实现，后台执行由 iOS 单独调度。[Python iOS 文档](https://docs.python.org/3/using/ios.html) · [Apple 后台任务文档](https://developer.apple.com/documentation/backgroundtasks/) · [Apple Live Activities 文档](https://developer.apple.com/documentation/activitykit/displaying-live-data-with-live-activities)

## 用 Xcode 运行

在 Mac 上用 Xcode 16 或更新版本打开 `StudyCompanion.xcodeproj`，选择 `StudyCompanion` 方案和 iOS 模拟器，按 `⌘R`。真机运行前，在 **Signing & Capabilities** 选择自己的开发团队。如需修改开发用的 Bundle Identifier，可编辑 `App.xcconfig`。[Apple 运行与真机签名说明](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices)

也可在仓库根目录执行模拟器构建。

```sh
xcodebuild -project mobile/ios/StudyCompanion.xcodeproj -scheme StudyCompanion -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

## 首次运行检查

1. 从课程页进入学习通官网，登录并打开一门课程，检查网页前进、后退、刷新和重新打开应用后的登录状态。网页登录方式、会话有效期和媒体兼容性取决于学习通实际页面。
2. 在学习计划里添加一条任务，标记完成，确认计数更新。退出并重新打开应用，检查任务是否仍在，再通过滑动手势重命名或删除任务。
3. 在常规宽度的 iPad 模拟器检查课程页与学习计划是否能同时显示。
