import SwiftUI
import WebKit

@MainActor
final class CourseBrowser: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    static let homeURL = URL(string: "https://i.chaoxing.com/")!
    private static let loginURL = URL(string: "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com")!

    private(set) var webView: WKWebView
    @Published private(set) var isLoading = false
    @Published private(set) var canGoBack = false
    @Published private(set) var canGoForward = false
    @Published private(set) var pageURL = CourseBrowser.homeURL
    @Published private(set) var failedToLoad = false
    @Published private(set) var pageID = UUID()
    @Published private(set) var solving = false
    @Published private(set) var chapterMuted = UserDefaults.standard.object(forKey: "console.chapter.muted") as? Bool ?? true
    private var frames: [String: WKFrameInfo] = [:]
    private var frameObserver: CourseFrameObserver?
    private var solveID: UUID?
    private var solveOrigin: URL?
    private var solveMode: StudyPageMode?
    private var canAdvanceChapter = false
    private var canVerifyResult = false
    private var loginCredential: (username: String, password: String, acceptAgreement: Bool)?
    private var loginFailure: String?

    private var failedURL: URL?

    override init() {
        webView = Self.makeWebView(store: .default())
        super.init()
        configureDelegates()
    }

    private static func makeWebView(store: WKWebsiteDataStore) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = store
        configuration.allowsInlineMediaPlayback = true
        configuration.mediaTypesRequiringUserActionForPlayback = []
        return WKWebView(frame: .zero, configuration: configuration)
    }

    private func configureDelegates() {
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        let observer = CourseFrameObserver(browser: self)
        frameObserver = observer
        let controller = webView.configuration.userContentController
        controller.add(observer, contentWorld: Self.frameWorld, name: "studyFrame")
        controller.addUserScript(WKUserScript(source: Self.mediaMuteScript, injectionTime: .atDocumentStart,
                                             forMainFrameOnly: false, in: Self.frameWorld))
        controller.addUserScript(WKUserScript(source: """
            if (location.protocol === 'https:') {
                const id = crypto.randomUUID();
                window.webkit.messageHandlers.studyFrame.postMessage(id);
            }
            """, injectionTime: .atDocumentEnd, forMainFrameOnly: false, in: Self.frameWorld))
    }

    private static let frameWorld = WKContentWorld.world(name: "StudyCompanionFrames")

    fileprivate func recordFrame(_ message: WKScriptMessage) {
        guard message.webView === webView, !message.frameInfo.isMainFrame,
              let url = message.frameInfo.request.url, Self.isTrustedPage(url),
              let id = message.body as? String, UUID(uuidString: id) != nil else { return }
        if frames.count >= 128 { frames.removeAll(keepingCapacity: true) }
        frames[id] = message.frameInfo
        if StudyPageMode(url: pageURL) == .chapter || solveMode == .chapter {
            applyChapterMute(to: message.frameInfo, in: webView)
        }
    }

    private static let mediaMuteScript = """
        (() => {
            if (location.protocol !== 'https:' || !/(^|\\.)chaoxing\\.com$/i.test(location.hostname)) return;
            let muted = false;
            const original = new Map();
            function apply(media) {
                if (!muted || !(media instanceof HTMLMediaElement)) return;
                if (!original.has(media)) original.set(media, media.muted);
                if (!media.muted) media.muted = true;
            }
            for (const event of ['play', 'volumechange', 'loadedmetadata']) {
                document.addEventListener(event, e => apply(e.target), true);
            }
            globalThis.studySetMuted = value => {
                muted = value;
                if (muted) document.querySelectorAll('video, audio').forEach(apply);
                else {
                    for (const [media, previous] of original) media.muted = previous;
                    original.clear();
                }
            };
        })()
        """

    func setChapterMuted(_ muted: Bool) {
        chapterMuted = muted
        UserDefaults.standard.set(muted, forKey: "console.chapter.muted")
        applyChapterMute(to: nil, in: webView)
        for frame in frames.values { applyChapterMute(to: frame, in: webView) }
    }

    private func applyChapterMute(to frame: WKFrameInfo?, in view: WKWebView) {
        let script = "globalThis.studySetMuted?.(\(chapterMuted ? "true" : "false"))"
        view.evaluateJavaScript(script, in: frame, in: Self.frameWorld, completionHandler: nil)
    }

    func startIfNeeded() {
        guard webView.url == nil, !webView.isLoading, !failedToLoad else { return }
        goHome()
    }

    func goHome() {
        open(Self.homeURL)
    }

    func open(_ url: URL) {
        loginCredential = nil
        leavePage(advance: true)
        isLoading = true
        failedToLoad = false
        webView.load(URLRequest(url: url))
    }

    func openLogin(username: String?, password: String?, acceptAgreement: Bool = false) {
        open(Self.loginURL)
        loginFailure = nil
        if let username, let password, !password.isEmpty {
            loginCredential = (username, password, acceptAgreement)
        }
    }

    func waitForSilentLogin(checkingSession: Bool = false) async throws -> [StudyCookie] {
        defer {
            cancelLogin()
            webView.stopLoading()
        }
        let deadline = ContinuousClock.now + .seconds(checkingSession ? 8 : 25)
        while ContinuousClock.now < deadline {
            try Task.checkCancellation()
            if failedToLoad { throw StudyFailure(message: "无法加载学习通登录页，请检查网络后重试。") }
            if let loginFailure { throw StudyFailure(message: loginFailure) }
            if canFinishLogin {
                return await studyCookies()
            }
            if checkingSession, !isLoading, webView.url?.host?.hasPrefix("passport") == true {
                throw StudyFailure(message: "学习通会话已失效。")
            }
            if !isLoading, loginCredential == nil, webView.url?.host == Self.loginURL.host,
               let message = try? await webView.evaluateJavaScript("""
                   (() => {
                       const error = [...document.querySelectorAll('#err-txt, .err-tip, .error-txt, .err-txt, .tip_error')]
                           .find(element => element.getClientRects().length && element.innerText.trim());
                       return error?.innerText.trim().slice(0, 100) || '';
                   })()
                   """) as? String, !message.isEmpty {
                throw StudyFailure(message: message)
            }
            try await Task.sleep(for: .milliseconds(400))
        }
        throw StudyFailure(message: "学习通未完成登录。请检查账号密码；若需要安全验证，请在官方网页登录。")
    }

    var canFinishLogin: Bool {
        guard !isLoading, !failedToLoad, let url = webView.url, Self.isTrustedPage(url),
              let host = url.host else { return false }
        return !host.hasPrefix("passport") && !url.path.lowercased().contains("login")
    }

    func studyCookies() async -> [StudyCookie] {
        let cookies = await webView.configuration.websiteDataStore.httpCookieStore.allCookies()
        return cookies.filter { StudyBackend.isStudyDomain($0.domain) }
            .sorted { ($0.domain, $0.path, $0.name) < ($1.domain, $1.path, $1.name) }
            .map { StudyCookie(name: $0.name, value: $0.value, domain: $0.domain,
                               path: $0.path, secure: $0.isSecure) }
    }

    func restoreLegacySession(expectedUID: String, activeProfiles: Set<UUID>) async {
        let destination = webView.configuration.websiteDataStore.httpCookieStore
        let existing = await destination.allCookies()
        guard !existing.contains(where: {
            StudyBackend.isStudyDomain($0.domain) && ($0.name == "_uid" || $0.name == "UID")
        }) else { return }
        let storedIDs = await WKWebsiteDataStore.allDataStoreIdentifiers
        let legacyIDs = storedIDs.filter { !activeProfiles.contains($0) }
        let legacyStores = [WKWebsiteDataStore.default()] + legacyIDs.map { WKWebsiteDataStore(forIdentifier: $0) }
        for store in legacyStores {
            let storedCookies = await store.httpCookieStore.allCookies()
            let cookies = storedCookies.filter { StudyBackend.isStudyDomain($0.domain) }
            let uid = cookies.first { $0.name == "_uid" }?.value ?? cookies.first { $0.name == "UID" }?.value
            guard uid == expectedUID else { continue }
            for cookie in cookies { await destination.setCookie(cookie) }
            return
        }
    }

    func selectProfile(_ identifier: UUID?) {
        loginCredential = nil
        leavePage(advance: true)
        webView.stopLoading()
        webView.navigationDelegate = nil
        webView.uiDelegate = nil
        let store = identifier.map { WKWebsiteDataStore(forIdentifier: $0) } ?? .default()
        webView = Self.makeWebView(store: store)
        configureDelegates()
        isLoading = false
        failedToLoad = false
        failedURL = nil
        pageURL = Self.homeURL
        updatePage()
    }

    static func clearProfile(_ id: UUID) async {
        let store = WKWebsiteDataStore(forIdentifier: id)
        await store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }

    func reload() {
        leavePage(advance: true)
        if let failedURL {
            webView.load(URLRequest(url: failedURL))
        } else if webView.url == nil {
            goHome()
        } else {
            webView.reload()
        }
    }

    var externalURL: URL { failedURL ?? pageURL }

    func goBack() {
        leavePage(advance: true)
        webView.goBack()
    }

    func goForward() {
        leavePage(advance: true)
        webView.goForward()
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        isLoading = true
        failedToLoad = false
        failedURL = nil
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        frames.removeAll(keepingCapacity: true)
        if !solving, webView.url != pageURL { pageID = UUID() }
        updatePage()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        isLoading = false
        updatePage()
        if StudyPageMode(url: pageURL) == .chapter || solveMode == .chapter {
            applyChapterMute(to: nil, in: webView)
        }
        if let credential = loginCredential, webView.url?.scheme == "https",
           webView.url?.host == "passport2.chaoxing.com" {
            loginCredential = nil
            Task { @MainActor in
                guard self.webView === webView else { return }
                let submitted = try? await webView.callAsyncJavaScript("""
                    if (location.origin !== 'https://passport2.chaoxing.com') return false;
                    const name = document.querySelector('#phone, input[name="uname"]');
                    const pass = document.querySelector('#pwd, input[name="password"]');
                    const button = document.querySelector('#loginBtn, .btn-big-blue');
                    if (!(name instanceof HTMLInputElement) || !(pass instanceof HTMLInputElement) ||
                        pass.type !== 'password' || !button) return false;
                    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                    for (const [field, value] of [[name, username], [pass, password]]) {
                        set.call(field, value);
                        field.dispatchEvent(new Event('input', {bubbles: true}));
                        field.dispatchEvent(new Event('change', {bubbles: true}));
                    }
                    const boxes = [...document.querySelectorAll('input[type="checkbox"]')].filter(box => {
                        const label = Array.from(box.labels || []).map(label => label.textContent).join(' ');
                        const context = box.closest('#passportAgreement, .Agreement')?.textContent || '';
                        return /用户协议|隐私政策|服务协议/.test(label + context);
                    });
                    if (acceptAgreement) {
                        for (const box of boxes) {
                            if (!box.checked) box.click();
                        }
                    }
                    const consent = boxes.some(box => !box.checked && box.getClientRects().length);
                    if (consent || button.disabled) return false;
                    button.click();
                    return true;
                    """, arguments: ["username": credential.username, "password": credential.password,
                                     "acceptAgreement": credential.acceptAgreement],
                    in: nil, contentWorld: .page) as? Bool
                if credential.acceptAgreement && submitted == false {
                    self.loginFailure = "学习通登录页需要额外操作，请检查账号或在官方网页登录。"
                }
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleFailure(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleFailure(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        leavePage(advance: true)
        isLoading = false
        failedToLoad = true
        updatePage()
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if navigationAction.targetFrame == nil, !solving {
            leavePage(advance: true)
            webView.load(navigationAction.request)
        }
        return nil
    }

    private func updatePage() {
        canGoBack = webView.canGoBack
        canGoForward = webView.canGoForward
        if let url = webView.url, isWebURL(url) {
            pageURL = url
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 preferences: WKWebpagePreferences,
                 decisionHandler: @escaping (WKNavigationActionPolicy, WKWebpagePreferences) -> Void) {
        if solving, navigationAction.targetFrame?.isMainFrame == true,
           let next = navigationAction.request.url, !isSameExercise(next) {
            leavePage(advance: true)
        }
        // Retain the actual WebKit user agent. Android uses desktop presentation for
        // chapter study, but uses mobile presentation for its homework and exams.
        if navigationAction.targetFrame?.isMainFrame == true, let url = navigationAction.request.url {
            preferences.preferredContentMode = StudyPageMode(url: url) == .chapter || url.host == Self.loginURL.host
                ? .desktop : .recommended
        }
        decisionHandler(.allow, preferences)
    }

    private func isSameExercise(_ url: URL) -> Bool {
        guard let origin = solveOrigin, Self.isTrustedPage(url),
               origin.host == url.host else { return false }
        guard let oldMode = solveMode else { return false }
        if isExamResult(url) { return true }
        guard oldMode == StudyPageMode(url: url) || origin.path == url.path else { return false }
        let identityFields = Set(["courseid", "classid", "knowledgeid", "workid", "examid",
                                  "examrelationid", "examsystem", "testid", "paperid", "taskrefid", "id"])
        func identities(_ address: URL) -> [URLQueryItem] {
            let values = URLComponents(url: address, resolvingAgainstBaseURL: false)?.queryItems ?? []
            return values.compactMap { item -> URLQueryItem? in
                let name = item.name.lowercased()
                guard !(canAdvanceChapter && oldMode == .chapter && name == "knowledgeid") else { return nil }
                return identityFields.contains(name) ? URLQueryItem(name: name, value: item.value) : nil
            }.sorted { $0.name < $1.name }
        }
        let old = identities(origin)
        let new = identities(url)
        return old == new && (!old.isEmpty || origin.path == url.path)
    }

    private func isExamResult(_ url: URL) -> Bool {
        canVerifyResult && solveMode == .exam && url.path != solveOrigin?.path &&
            ["look", "view", "result", "report", "finish", "score", "mycourse"].contains(where: url.path.lowercased().contains)
    }

    func startSolving(page: UUID, mode: StudyPageMode, canAdvanceChapter: Bool = false) -> UUID? {
        guard page == pageID, solveID == nil, !isLoading,
              supportsConsole, let url = webView.url, mode != .other else { return nil }
        let task = UUID()
        solveID = task
        solveOrigin = url
        solveMode = mode
        self.canAdvanceChapter = canAdvanceChapter
        canVerifyResult = false
        solving = true
        return task
    }

    func finishSolving(_ task: UUID) {
        guard task == solveID else { return }
        solveID = nil
        solveOrigin = nil
        solveMode = nil
        canAdvanceChapter = false
        canVerifyResult = false
        solving = false
        StudyLiveActivities.shared.endSolve(task)
    }

    func monitorSolve(_ task: UUID, page: UUID) {
        guard solveID == task else { return }
        StudyLiveActivities.shared.beginSolve(task) { [weak self] stop in
            guard let self, self.solveID == task, self.pageID == page else { return }
            if stop {
                _ = try? await self.consoleRequest("/api/solve/stop", page: page, values: ["task": task.uuidString])
                self.finishSolving(task)
            } else {
                _ = try? await self.consoleRequest("/api/solve/toggle_pause", page: page)
            }
        }
        Task { @MainActor [weak self] in
            while let self, self.solveID == task {
                try? await Task.sleep(for: .milliseconds(400))
                guard self.solveID == task else { return }
                let status = try? await self.consoleRequest("/api/ios/events", page: page)
                if let state = status?["task_state"] as? [String: Any], state["running"] as? Bool == false {
                    self.finishSolving(task)
                }
            }
        }
    }

    func leavePage(advance: Bool = false) {
        let owner = pageID
        let task = solveID
        if let task { finishSolving(task) }
        if advance { pageID = UUID() }
        if let task {
            Task { _ = try? await consoleRequest("/api/solve/stop", page: owner, values: ["task": task.uuidString]) }
        }
    }

    func cancelLogin() { loginCredential = nil }

    func browserHandler(page: UUID, task: UUID? = nil) -> StudyBrowserHandler {
        { [weak self] raw, reply in
            Task { @MainActor in
                guard let self, self.pageID == page,
                      task == nil || task == self.solveID else { reply(nil); return }
                do {
                    let request = try JSONDecoder().decode(BrowserRequest.self, from: Data(raw.utf8))
                    let result = try await self.perform(request)
                    guard self.pageID == page, task == nil || task == self.solveID else { reply(nil); return }
                    let data = try JSONSerialization.data(withJSONObject: result, options: .fragmentsAllowed)
                    reply(String(decoding: data, as: UTF8.self))
                } catch {
                    reply(nil)
                }
            }
        }
    }

    private struct BrowserRequest: Decodable {
        let action: String
        var script: String?
        var frame: String?
        var rect: [Double]?
        var images: [String]?
        var submitting: Bool?
        var verifying: Bool?
    }

    private func perform(_ request: BrowserRequest) async throws -> Any {
        let available = supportsConsole && (solveID == nil || (webView.url.map(isSameExercise) ?? false))
        if request.action == "available" { return available }
        guard available else { throw StudyFailure(message: "未进入学习页面。") }
        switch request.action {
        case "url":
            return webView.url?.absoluteString ?? ""
        case "frames":
            var list: [[String: Any]] = [
                ["frame_id": "main", "name": "mainFrame", "url": webView.url?.absoluteString ?? "", "is_main": true]
            ]
            list += frames.map { id, frame in
                ["frame_id": id, "name": "iframe", "url": frame.request.url?.absoluteString ?? "", "is_main": false]
            }
            return list
        case "eval":
            guard let script = request.script else { return NSNull() }
            if let url = webView.url, isExamResult(url), request.verifying != true { return NSNull() }
            if solveMode == .exam && request.submitting == true { canVerifyResult = true }
            if let id = request.frame, id != "main" {
                guard let frame = frames[id], let url = frame.request.url else { return NSNull() }
                do {
                    guard let host = url.host else { return NSNull() }
                    let port = url.port.flatMap { $0 == 443 ? nil : ":\($0)" } ?? ""
                    let origin = try JSONEncoder().encode("https://" + host + port)
                    return try await webView.evaluateJavaScript("""
                        if (location.origin === \(String(decoding: origin, as: UTF8.self))) {
                            \(script)
                        } else { null; }
                        """, in: frame, contentWorld: .page) ?? NSNull()
                } catch {
                    frames.removeValue(forKey: id)
                    throw error
                }
            }
            return try await webView.evaluateJavaScript(script) ?? NSNull()
        case "snapshot":
            guard let dimensions = request.rect, dimensions.count == 6, dimensions.allSatisfy(\.isFinite) else {
                return NSNull()
            }
            let configuration = WKSnapshotConfiguration()
            let scale = dimensions[4] > 0 ? webView.bounds.width / dimensions[4] : 1
            let region = CGRect(x: dimensions[0] * scale, y: dimensions[1] * scale,
                                width: dimensions[2] * scale, height: dimensions[3] * scale)
            configuration.rect = region.intersection(webView.bounds)
            guard !configuration.rect.isNull, !configuration.rect.isEmpty else { return NSNull() }
            return try await webView.takeSnapshot(configuration: configuration).pngData()?.base64EncodedString() as Any? ?? NSNull()
        case "stitch":
            return stitch(request.images ?? []) as Any? ?? NSNull()
        default:
            return NSNull()
        }
    }

    private func stitch(_ slices: [String]) -> String? {
        let images = slices.prefix(24).compactMap { Data(base64Encoded: $0) }.compactMap { UIImage(data: $0) }
        guard let width = images.map(\.size.width).max(), width > 0 else { return nil }
        let height = min(4800, images.reduce(0) { $0 + $1.size.height })
        guard height > 0 else { return nil }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let renderer = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: format)
        return renderer.pngData { _ in
            var y: CGFloat = 0
            for image in images {
                image.draw(at: CGPoint(x: 0, y: y))
                y += image.size.height
            }
        }.base64EncodedString()
    }

    private static func isTrustedPage(_ url: URL) -> Bool {
        url.scheme == "https" && url.user == nil && url.password == nil
            && (url.host.map(StudyBackend.isStudyDomain) ?? false)
    }

    var supportsConsole: Bool {
        guard let url = webView.url, Self.isTrustedPage(url), let host = url.host else { return false }
        return !host.hasPrefix("passport") && !url.path.lowercased().contains("login")
    }

    private func handleFailure(_ error: Error) {
        let failure = error as NSError
        if failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled {
            isLoading = webView.isLoading
            return
        }
        isLoading = false
        failedToLoad = true
        failedURL = (failure.userInfo[NSURLErrorFailingURLErrorKey] as? URL).flatMap { url in
            isWebURL(url) ? url : nil
        }
        updatePage()
    }

    private func isWebURL(_ url: URL) -> Bool {
        let scheme = url.scheme?.lowercased()
        return scheme == "https" || scheme == "http"
    }
}

@MainActor
private final class CourseFrameObserver: NSObject, WKScriptMessageHandler {
    weak var browser: CourseBrowser?

    init(browser: CourseBrowser) { self.browser = browser }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        browser?.recordFrame(message)
    }
}

struct CourseBrowserView: View {
    @ObservedObject var browser: CourseBrowser
    @ObservedObject private var liveActivity = StudyLiveActivities.shared
    let title: String
    @Environment(\.dismiss) private var dismiss
    @State private var showConsole = false
    @State private var consoleDetent: PresentationDetent = .large
    @State private var catalogError = false
    @State private var catalog: [ChapterCatalogItem] = []
    @State private var showCatalog = false

    private var mode: StudyPageMode { StudyPageMode(url: browser.pageURL) }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                HStack(spacing: 12) {
                    Button { browser.goBack() } label: {
                        Label("后退", systemImage: "chevron.backward")
                    }
                    .disabled(!browser.canGoBack || browser.solving)

                    Button { browser.goForward() } label: {
                        Label("前进", systemImage: "chevron.forward")
                    }
                    .disabled(!browser.canGoForward || browser.solving)

                    Text(browser.pageURL.host() ?? "")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity)

                    Button { browser.reload() } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .disabled(browser.isLoading || browser.solving)
                }
                .labelStyle(.iconOnly)
                .buttonStyle(.borderless)
                .padding(.horizontal)
                .frame(minHeight: 44)

                Divider()

                ZStack(alignment: .top) {
                    CourseWebView(webView: browser.webView)
                        .allowsHitTesting((!browser.solving || liveActivity.needsAttention) && !showConsole)
                    if browser.isLoading {
                        ProgressView()
                            .progressViewStyle(.linear)
                            .accessibilityLabel("正在加载课程网页")
                    }
                    if browser.failedToLoad {
                        ContentUnavailableView {
                            Label("网页加载失败", systemImage: "wifi.exclamationmark")
                        } description: {
                            Text("请检查网络，或在浏览器中打开网页。")
                        } actions: {
                            Button("重试") { browser.reload() }
                                .buttonStyle(.glassProminent)
                            Link("在浏览器中打开", destination: browser.externalURL)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(.background)
                    }
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("返回") { dismiss() }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    if mode == .chapter {
                        Button("目录") {
                            Task {
                                catalog = (try? await browser.chapterCatalog()) ?? []
                                if catalog.isEmpty { catalogError = true } else { showCatalog = true }
                            }
                        }
                        .disabled(browser.solving || browser.isLoading)
                    }
                    if browser.supportsConsole {
                        Button("控制台", systemImage: "slider.horizontal.3") {
                            consoleDetent = .large
                            showConsole = true
                        }
                        .disabled(browser.isLoading && !browser.solving)
                    }
                }
            }
            .sheet(isPresented: $showConsole) {
                ConsoleView(browser: browser, page: browser.pageID, mode: mode)
                    .presentationDetents([.medium, .large], selection: $consoleDetent)
                    .presentationDragIndicator(.visible)
            }
            .alert("当前章节没有可显示的目录", isPresented: $catalogError) {
                Button("好", role: .cancel) {}
            }
            .sheet(isPresented: $showCatalog) {
                NavigationStack {
                    List(catalog) { item in
                        Button {
                            showCatalog = false
                            Task { try? await browser.selectChapter(item) }
                        } label: {
                            HStack {
                                Text(item.title)
                                if item.current {
                                    Spacer()
                                    Image(systemName: "checkmark").accessibilityLabel("当前章节")
                                }
                            }
                            .padding(.leading, CGFloat(min(5, max(0, item.depth))) * 12)
                        }
                    }
                    .navigationTitle("课程章节目录")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button("完成", systemImage: "checkmark") { showCatalog = false }
                        }
                    }
                }
                .presentationDetents([.medium])
            }
        }
        .task { browser.startIfNeeded() }
        .onChange(of: browser.pageID) { _, _ in
            showConsole = false
            showCatalog = false
        }
        .task(id: browser.pageURL) {
            if browser.supportsConsole { await StudyLiveActivities.shared.publishPage(browser.pageURL) }
        }
        .onDisappear {
            browser.cancelLogin()
            browser.leavePage()
        }
    }
}

private struct CourseWebView: UIViewRepresentable {
    let webView: WKWebView

    func makeUIView(context: Context) -> WKWebView { webView }

    func updateUIView(_ uiView: WKWebView, context: Context) {}
}
