import SwiftUI
import WebKit

@MainActor
final class CourseBrowser: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    static let homeURL = URL(string: "https://i.chaoxing.com/")!

    let webView: WKWebView
    @Published private(set) var isLoading = false
    @Published private(set) var canGoBack = false
    @Published private(set) var canGoForward = false
    @Published private(set) var pageURL = CourseBrowser.homeURL
    @Published private(set) var failedToLoad = false

    private var failedURL: URL?

    override init() {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.allowsInlineMediaPlayback = true
        webView = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
    }

    func startIfNeeded() {
        guard webView.url == nil, !webView.isLoading, !failedToLoad else { return }
        goHome()
    }

    func goHome() {
        webView.load(URLRequest(url: Self.homeURL))
    }

    func reload() {
        if let failedURL {
            webView.load(URLRequest(url: failedURL))
        } else if webView.url == nil {
            goHome()
        } else {
            webView.reload()
        }
    }

    var externalURL: URL { failedURL ?? pageURL }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        isLoading = true
        failedToLoad = false
        failedURL = nil
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        updatePage()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        isLoading = false
        updatePage()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleFailure(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleFailure(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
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
        if navigationAction.targetFrame == nil {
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

struct CourseBrowserView: View {
    @ObservedObject var browser: CourseBrowser

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                HStack(spacing: 12) {
                    Button { browser.webView.goBack() } label: {
                        Label("后退", systemImage: "chevron.backward")
                    }
                    .disabled(!browser.canGoBack)

                    Button { browser.webView.goForward() } label: {
                        Label("前进", systemImage: "chevron.forward")
                    }
                    .disabled(!browser.canGoForward)

                    Text(browser.pageURL.host() ?? "")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity)

                    Button { browser.reload() } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .disabled(browser.isLoading)
                }
                .labelStyle(.iconOnly)
                .buttonStyle(.borderless)
                .padding(.horizontal)
                .frame(minHeight: 44)

                Divider()

                ZStack(alignment: .top) {
                    CourseWebView(webView: browser.webView)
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
                                .buttonStyle(.borderedProminent)
                            Link("在浏览器中打开", destination: browser.externalURL)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(.background)
                    }
                }
            }
            .navigationTitle("课程")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button { browser.goHome() } label: {
                            Label("学习通首页", systemImage: "house")
                        }
                        Link(destination: browser.externalURL) {
                            Label("在浏览器中打开", systemImage: "safari")
                        }
                    } label: {
                        Label("网页操作", systemImage: "ellipsis.circle")
                    }
                }
            }
        }
        .task { browser.startIfNeeded() }
    }
}

private struct CourseWebView: UIViewRepresentable {
    let webView: WKWebView

    func makeUIView(context: Context) -> WKWebView { webView }

    func updateUIView(_ uiView: WKWebView, context: Context) {}
}
