# 超星助手 iOS

原生 SwiftUI 工作台，目标为 iOS 和 iPadOS 26。底栏、账号设置、目录、控制台及签到使用系统组件。学习通网站本身由 `WKWebView` 显示。课程、签到和答题复用内嵌 Python；AI 设置可配置 DeepSeek、千问、智谱、豆包和 Kimi API。在设置中选择模型会同时激活对应引擎，也可在控制台切换引擎。

## 构建

在仓库根目录运行一次：

```sh
bash mobile/ios/setup-python.sh
```

脚本下载并校验 Python 3.13 iOS XCFramework 和 CA 证书，保存在 Git 忽略的 `mobile/ios/.runtime/`。构建会打包与目标架构对应的 Python 扩展和共享源码，无需在 iPhone 另装 Python。

用 Xcode 26 或更高版本打开 `mobile/ios/StudyCompanion.xcodeproj`，选 `StudyCompanion` 和模拟器，按 **⌘R**。真机需要在 **Signing & Capabilities** 为 `StudyCompanion` 与 `StudyActivityWidget` 选择同一个开发团队。也可以在命令行构建模拟器版本：

```sh
xcodebuild -project mobile/ios/StudyCompanion.xcodeproj \
  -scheme StudyCompanion -destination 'generic/platform=iOS Simulator' build
```

测试保存账号和 API Key 时请保留模拟器签名，勿传入 `CODE_SIGNING_ALLOWED=NO`。

## 对照测试

1. 在底部「账号与 AI」添加两个测试账号，检查点选切换、网页登录和课程数据隔离。账号密码及 API Key 存入钥匙串；会话需要验证时在官方网页继续。
2. 打开章节学习页，检查右上角「目录」能展开当前网页的手机版目录，点击目录项后跳转并收起。
3. 配置一个 API 并验证模型。打开章节测验、作业或考试网页，从右上角进入「控制台」。检查引擎切换、开始作答、暂停、继续、停止和运行日志。作业自动提交、考试定时交卷默认关闭；章节全自动的「章节测试完成后自动提交并跳转下一任务点」按 Android 默认开启，可在启动前关闭。
4. 在「签到」检测课程并验证普通、签到码、手势、位置、相机扫码及从相册识别二维码。验证手势图像 AI 识别、位置预设、地图搜索和按课程查看的签到历史。相机、真实定位和活动提交在真机使用获准的测试活动验证。

章节使用 WebKit 桌面浏览模式。网页是否记录进度由学习通决定。Widget 扩展使用 ActivityKit 显示 Android 同源的任务与签到状态。App 进入后台后仅能在系统允许的短暂执行时间内继续更新；WebKit 或 App 被挂起后，实况会标记为可能已过期。iOS 跨 App 共享屏幕实时扫码、Android 本地 CLI 插件和后台常驻未接入；扫脸、拍照签到仍在学习通 App 完成。
