import SwiftUI

enum StudyHomeTab: String, CaseIterable, Identifiable {
    case courses = "课程"
    case homeworks = "作业"
    case inbox = "收件箱"
    var id: Self { self }
}

private enum CourseSort: String, CaseIterable, Identifiable {
    case recent = "最近打开"
    case progress = "进度最少"
    case name = "名称 A-Z"
    var id: Self { self }
}

private enum HomeworkFilter: String, CaseIterable, Identifiable {
    case all = "全部"
    case unfinished = "未完成"
    case pending = "待批阅"
    case completed = "已完成"
    var id: Self { self }

    func includes(_ item: StudyHomework) -> Bool {
        switch self {
        case .all: true
        case .unfinished: [0, 1].contains(item.statusGroup)
        case .pending: item.statusGroup == 2
        case .completed: item.statusGroup == 3
        }
    }
}

@MainActor
final class StudyWorkspaceModel: ObservableObject {
    @Published private(set) var account: String?
    @Published private(set) var courses: [StudyCourse] = []
    @Published private(set) var homeworks: [StudyHomework] = []
    @Published private(set) var messages: [StudyMessage] = []
    @Published private(set) var loading: Set<StudyHomeTab> = []
    @Published private(set) var progressDone = 0
    @Published private(set) var progressTotal = 0
    @Published private(set) var errors: [StudyHomeTab: String] = [:]
    @Published private(set) var recent: [String: Double] = [:]
    @Published private(set) var inboxCursor = ""
    @Published private(set) var inboxURL: String?
    @Published private(set) var hasCheckedSession = false
    @Published private(set) var sessionError: String?
    @Published private(set) var profiles: [String: String]
    @Published private(set) var profileID: String
    @Published private(set) var savedAccounts: [SavedStudyAccount]
    @Published private(set) var switchingAccount = false

    let browser: CourseBrowser
    private var fetched: Set<StudyHomeTab> = []
    private var sessionVersion = 0
    private var lastCookieSnapshot: [StudyCookie]?
    private var lastCourseRefresh: Date?

    private struct Session: Decodable, Sendable {
        let account: String?
    }

    init(browser: CourseBrowser) {
        self.browser = browser
        let defaults = UserDefaults.standard
        let storedID = defaults.string(forKey: "study.activeProfile") ?? "default"
        profileID = storedID
        profiles = defaults.dictionary(forKey: "study.profiles") as? [String: String] ?? [:]
        let data = defaults.data(forKey: "study.savedAccounts") ?? Data()
        savedAccounts = (try? JSONDecoder().decode([SavedStudyAccount].self, from: data)) ?? []
        if let identifier = UUID(uuidString: storedID) { browser.selectProfile(identifier) }
    }

    func selectProfile(_ id: String) {
        guard profileID != id else { return }
        updateAccount(nil)
        sessionVersion += 1
        lastCookieSnapshot = nil
        sessionError = nil
        hasCheckedSession = false
        profileID = id
        UserDefaults.standard.set(id, forKey: "study.activeProfile")
        browser.selectProfile(UUID(uuidString: id))
    }

    func saveAccount(_ account: SavedStudyAccount, password: String) throws {
        guard !savedAccounts.contains(where: { $0.id != account.id && $0.username == account.username }) else {
            throw StudyFailure(message: "该账号已添加。")
        }
        var updated = savedAccounts.filter { $0.id != account.id }
        updated.append(account)
        let data = try JSONEncoder().encode(updated)
        if !password.isEmpty { try account.setPassword(password) }
        UserDefaults.standard.set(data, forKey: "study.savedAccounts")
        savedAccounts = updated
    }

    func deleteAccount(_ account: SavedStudyAccount) async throws {
        let updated = savedAccounts.filter { $0.id != account.id }
        let data = try JSONEncoder().encode(updated)
        try account.removePassword()
        if profileID == account.id { selectProfile("default") }
        profiles.removeValue(forKey: account.id)
        UserDefaults.standard.set(profiles, forKey: "study.profiles")
        UserDefaults.standard.set(data, forKey: "study.savedAccounts")
        savedAccounts = updated
        if let id = UUID(uuidString: account.id) { await CourseBrowser.clearProfile(id) }
    }

    func switchToSavedAccount(_ saved: SavedStudyAccount) async throws {
        guard !switchingAccount, profileID != saved.id || account == nil else { return }
        guard let id = UUID(uuidString: saved.id) else { throw StudyFailure(message: "无法读取已保存的账号。") }
        switchingAccount = true
        defer { switchingAccount = false }
        let original = profileID
        let candidate = CourseBrowser()
        candidate.selectProfile(id)
        if let uid = profiles[saved.id] {
            let activeIDs = savedAccounts.map(\.id) + Array(profiles.keys)
            await candidate.restoreLegacySession(expectedUID: uid, activeProfiles: Set(activeIDs.compactMap(UUID.init(uuidString:))))
            candidate.goHome()
            if let cookies = try? await candidate.waitForSilentLogin(checkingSession: true) {
                do {
                    try await applyProfile(saved.id, original: original, cookies: cookies)
                    return
                } catch {
                    // The site can invalidate a stored session without removing its cookies.
                }
            }
        }
        let password = try saved.password()
        guard !password.isEmpty else { throw StudyFailure(message: "该账号未保存密码，请先补充密码。") }
        candidate.openLogin(username: saved.username, password: password, acceptAgreement: true)
        let cookies = try await candidate.waitForSilentLogin()
        guard savedAccounts.contains(where: { $0.id == saved.id }) else { return }
        try await applyProfile(saved.id, original: original, cookies: cookies)
    }

    func switchToCachedSession(_ id: String) async throws {
        guard !switchingAccount, id != profileID else { return }
        switchingAccount = true
        defer { switchingAccount = false }
        let original = profileID
        let candidate = CourseBrowser()
        candidate.selectProfile(UUID(uuidString: id))
        candidate.goHome()
        let cookies = try await candidate.waitForSilentLogin(checkingSession: true)
        try await applyProfile(id, original: original, cookies: cookies)
    }

    private func applyProfile(_ id: String, original: String, cookies: [StudyCookie]) async throws {
        let session = try await StudyBackend.call(StudyRequest(operation: "session", cookies: cookies), as: Session.self)
        guard let uid = session.account, profiles[id].map({ $0 == uid }) ?? true else {
            throw StudyFailure(message: "学习通未返回所选账号的有效会话。")
        }
        guard original == profileID else { return }
        selectProfile(id)
        bindSession(session, cookies: cookies)
    }

    @discardableResult
    func refreshSession() async -> [StudyCookie]? {
        let profile = profileID
        let cookies = await browser.studyCookies()
        guard profile == profileID, !Task.isCancelled else { return nil }
        if lastCookieSnapshot != cookies {
            let version = sessionVersion
            do {
                let session = try await StudyBackend.call(StudyRequest(operation: "session", cookies: cookies),
                                                          as: Session.self)
                guard !Task.isCancelled else { return nil }
                if version == sessionVersion {
                    bindSession(session, cookies: cookies)
                } else if lastCookieSnapshot != cookies {
                    return nil
                }
            } catch {
                guard !Task.isCancelled, version == sessionVersion else { return nil }
                sessionError = error.localizedDescription
                hasCheckedSession = true
                return nil
            }
        }
        return cookies
    }

    private func bindSession(_ session: Session, cookies: [StudyCookie]) {
        updateAccount(session.account)
        if let account = session.account, profiles[profileID] != account {
            profiles = profiles.filter { $0.value != account }
            profiles[profileID] = account
            UserDefaults.standard.set(profiles, forKey: "study.profiles")
        }
        lastCookieSnapshot = cookies
        sessionError = nil
        hasCheckedSession = true
    }

    func showsInitialLoader(for tab: StudyHomeTab) -> Bool {
        loading.contains(tab) || (!fetched.contains(tab) && errors[tab] == nil)
    }

    func refresh(_ tab: StudyHomeTab, force: Bool = false, nextPage: Bool = false,
                 releasePullIndicator: Bool = false) async {
        guard let cookies = await refreshSession() else { return }
        let coursesAreFresh = lastCourseRefresh.map { Date().timeIntervalSince($0) < 30 * 60 } ?? false
        guard account != nil, !loading.contains(tab),
              force || nextPage || (tab == .courses ? !coursesAreFresh : !fetched.contains(tab)) else { return }

        let version = sessionVersion
        loading.insert(tab)
        errors[tab] = nil
        var syncingSeparately = false
        defer {
            if !syncingSeparately { finishRefresh(tab, version: version) }
        }
        let operation: String = switch tab {
        case .courses: "courses"
        case .homeworks: "homeworks"
        case .inbox: "inbox"
        }

        do {
            let arguments = nextPage ? [inboxCursor] : []
            let result = try await StudyBackend.call(
                StudyRequest(operation: operation, cookies: cookies, arguments: arguments),
                as: StudyResult.self
            ).validated()
            guard version == sessionVersion, !Task.isCancelled else { return }
            switch tab {
            case .courses:
                let previous = Dictionary(courses.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
                courses = (result.courses ?? []).map { item in
                    guard let cached = previous[item.id], cached.progressLoaded else { return item }
                    var merged = item
                    merged.completedTasks = cached.completedTasks
                    merged.unfinishedTasks = cached.unfinishedTasks
                    merged.totalTasks = cached.totalTasks
                    merged.progressLoaded = cached.progressLoaded
                    merged.firstUnfinishedChapterUrl = cached.firstUnfinishedChapterUrl
                    merged.firstUnfinishedChapterTitle = cached.firstUnfinishedChapterTitle
                    merged.firstChapterUrl = cached.firstChapterUrl
                    return merged
                }
                saveCourses()
                if releasePullIndicator {
                    // Keep the top progress bar visible after the native pull indicator retracts.
                    syncingSeparately = true
                    Task {
                        await syncCourseProgress(cookies, version: version)
                        finishRefresh(.courses, version: version)
                    }
                } else {
                    await syncCourseProgress(cookies, version: version)
                }
            case .homeworks:
                homeworks = result.homeworks ?? []
            case .inbox:
                let page = result.messages ?? []
                if nextPage {
                    var seen = Set(messages.map(\.id))
                    messages.append(contentsOf: page.filter { seen.insert($0.id).inserted })
                } else {
                    messages = page
                }
                let cursor = result.lastValue ?? ""
                inboxCursor = nextPage && cursor == inboxCursor ? "" : cursor
                inboxURL = result.webUrl
            }
            if version == sessionVersion && !Task.isCancelled { fetched.insert(tab) }
        } catch {
            if version == sessionVersion && !Task.isCancelled { errors[tab] = error.localizedDescription }
        }
    }

    private func finishRefresh(_ tab: StudyHomeTab, version: Int) {
        guard sessionVersion == version else { return }
        loading.remove(tab)
        if tab == .courses {
            progressDone = 0
            progressTotal = 0
        }
    }

    private func syncCourseProgress(_ cookies: [StudyCookie], version: Int) async {
        await refreshProgress(cookies, version: version)
        guard version == sessionVersion, !Task.isCancelled, errors[.courses] == nil, let account else { return }
        lastCourseRefresh = .now
        UserDefaults.standard.set(lastCourseRefresh, forKey: "study.courseRefreshed.\(account)")
    }

    private func refreshProgress(_ cookies: [StudyCookie], version: Int) async {
        guard version == sessionVersion, !Task.isCancelled else { return }
        let targets = courses.sorted { recent[$0.id, default: 0] > recent[$1.id, default: 0] }
        progressDone = 0
        progressTotal = targets.count
        var updated = 0
        for course in targets {
            guard version == sessionVersion, !Task.isCancelled else { return }
            let result = try? await StudyBackend.call(
                StudyRequest(operation: "progress", cookies: cookies, arguments: course.progressArguments, force: true),
                as: StudyResult.self
            )
            guard version == sessionVersion, !Task.isCancelled else { return }
            if result?.rateLimited == true {
                errors[.courses] = "学习通暂时限制了请求频率，请稍后下拉刷新。"
                break
            }
            if let result, result.ok, let index = courses.firstIndex(where: { $0.id == course.id }) {
                courses[index].updateProgress(result)
                updated += 1
                saveCourses()
            }
            progressDone += 1
        }
        if !targets.isEmpty && updated == 0 && errors[.courses] == nil {
            errors[.courses] = "未能同步课程进度，请稍后重试。"
        }
    }

    private func updateAccount(_ uid: String?) {
        guard account != uid else { return }
        sessionVersion += 1
        lastCookieSnapshot = nil
        account = uid
        courses = []
        homeworks = []
        messages = []
        inboxCursor = ""
        inboxURL = nil
        loading = []
        progressDone = 0
        progressTotal = 0
        lastCourseRefresh = nil
        fetched = []
        errors = [:]
        recent = [:]
        if let uid {
            recent = UserDefaults.standard.dictionary(forKey: "study.recent.\(uid)") as? [String: Double] ?? [:]
            if let url = cacheURL(for: uid), let data = try? Data(contentsOf: url) {
                courses = (try? JSONDecoder().decode([StudyCourse].self, from: data)) ?? []
                if !courses.isEmpty {
                    lastCourseRefresh = UserDefaults.standard.object(forKey: "study.courseRefreshed.\(uid)") as? Date
                }
            }
        }
    }

    func recordOpened(_ course: StudyCourse) {
        guard let account else { return }
        recent[course.id] = Date().timeIntervalSince1970
        UserDefaults.standard.set(recent, forKey: "study.recent.\(account)")
    }

    func updateCourseProgress(_ result: StudyResult, courseID: String) {
        guard result.totalTasks != nil, let index = courses.firstIndex(where: { $0.id == courseID }) else { return }
        courses[index].updateProgress(result)
        saveCourses()
    }

    private func saveCourses() {
        guard let account, let url = cacheURL(for: account),
              let data = try? JSONEncoder().encode(courses) else { return }
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    private func cacheURL(for uid: String) -> URL? {
        let key = Data(uid.utf8).map { String(format: "%02x", $0) }.joined()
        let directory = try? FileManager.default.url(for: .cachesDirectory, in: .userDomainMask,
                                                    appropriateFor: nil, create: true)
        return directory?.appendingPathComponent("study-courses-\(key).json")
    }
}

struct ScrollPageTitle: View {
    let title: String
    var minHeight: CGFloat = 35

    var body: some View {
        Text(title)
            .font(.headline)
            .foregroundStyle(.primary)
            .lineLimit(1)
            .frame(maxWidth: .infinity, minHeight: minHeight)
            .accessibilityAddTraits(.isHeader)
            .accessibilityIdentifier("scroll-page-title")
    }
}

struct ScrollPageSectionHeader: View {
    let title: String
    let section: String

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ScrollPageTitle(title: title, minHeight: 0)
            Text(section)
        }
        .padding(.top, 7)
        .textCase(nil)
    }
}

struct StudyWorkspace: View {
    @StateObject private var model = StudyWorkspaceModel(browser: CourseBrowser())
    @State private var mainTab = MainTab.study
    @State private var tab = StudyHomeTab.courses
    @State private var sort = CourseSort.recent
    @State private var filter = HomeworkFilter.all
    @State private var query = ""
    @FocusState private var searchFocused: Bool
    @State private var path: [Route] = []
    @State private var webPage: WebPage?
    @State private var switchError: String?
    @State private var headerOffset: CGFloat = 0
    @State private var studyNavigationHeight: CGFloat = 0
    @ScaledMetric(relativeTo: .subheadline) private var listStateFontSize: CGFloat = 14
    @Environment(\.scenePhase) private var scenePhase
    private var browser: CourseBrowser { model.browser }

    private enum Route: Hashable {
        case course(String, CourseTab, String)
        case message(String)
    }

    private enum MainTab: String, CaseIterable, Identifiable {
        case study = "学习"
        case sign = "签到"
        case settings = "设置"
        var id: Self { self }
    }

    private struct WebPage: Identifiable {
        let title: String
        var isLogin = false
        let id = UUID()
    }

    var body: some View {
        TabView(selection: $mainTab) {
            Tab(MainTab.study.rawValue, systemImage: "book.fill", value: .study) { studyPage }
            Tab(MainTab.sign.rawValue, systemImage: "checkmark.circle.fill", value: .sign) {
                SignView(workspace: model, openLogin: { openLogin() }, open: open)
                    .id(model.profileID)
            }
            Tab(MainTab.settings.rawValue, systemImage: "gearshape.fill", value: .settings) {
                AISettings(workspace: model, openLogin: { openLogin() },
                           switchSaved: switchSavedAccount, switchSession: selectProfile)
            }
        }
        .tabViewStyle(.tabBarOnly)
        .task { await StudyLiveActivities.shared.clearPreviousActivities() }
        .task(id: model.profileID) {
            if webPage?.isLogin != true { await model.refreshSession() }
        }
        .onChange(of: model.account) { _, _ in path = [] }
        .onChange(of: model.profileID) { _, _ in
            Task { await StudyLiveActivities.shared.resetAccount() }
        }
        .onChange(of: scenePhase) { _, phase in
            guard phase == .active, webPage == nil else { return }
            Task { await model.refresh(tab) }
        }
        .sheet(item: $webPage, onDismiss: {
            Task { await model.refresh(tab) }
        }) { page in
            CourseBrowserView(browser: browser, title: page.title)
                .modifier(LoginCompletion(browser: browser, page: page.isLogin) {
                    guard webPage?.id == page.id else { return }
                    await model.refreshSession()
                    if model.account != nil && webPage?.id == page.id {
                        mainTab = .study
                        webPage = nil
                    }
                })
        }
        .alert("无法切换账号", isPresented: Binding(
            get: { switchError != nil }, set: { if !$0 { switchError = nil } }
        )) {
            Button("好", role: .cancel) {}
        } message: { Text(switchError ?? "") }
    }

    private var studyPage: some View {
        NavigationStack(path: $path) {
            Group {
                if !model.hasCheckedSession {
                    ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let error = model.sessionError {
                    ContentUnavailableView {
                        Label("无法读取学习通会话", systemImage: "exclamationmark.circle")
                    } description: {
                        Text(error)
                    } actions: {
                        Button("重试") { Task { await model.refresh(tab, force: true) } }
                    }
                } else if model.account == nil {
                    ContentUnavailableView {
                        Label("尚未登录学习通账号", systemImage: "person.crop.circle")
                    } actions: {
                        Button("登录学习通") { openLogin() }.buttonStyle(.glassProminent)
                    }
                } else {
                    switch tab {
                    case .courses: courseList
                    case .homeworks: homeworkList
                    case .inbox: inboxList
                    }
                }
            }
            .safeAreaInset(edge: .top, spacing: 0) {
                studyHeader
                    .zIndex(1)
            }
            .background(Color(uiColor: .systemGroupedBackground))
            .toolbar(.hidden, for: .navigationBar)
            .navigationDestination(for: Route.self, destination: destination)
        }
        .onChange(of: tab) { _, _ in
            searchFocused = false
            headerOffset = 0
        }
        .onChange(of: model.account) { _, _ in headerOffset = 0 }
        .task(id: "\(model.profileID):\(tab.rawValue)") { await model.refresh(tab) }
    }

    private let studyHeaderSideInset: CGFloat = 16
    private let studyHeaderVerticalSpacing: CGFloat = 14
    private let courseSearchSpacing: CGFloat = 10
    private let courseSearchHeight: CGFloat = 42
    private let homeworkFilterHeight: CGFloat = 32
    private let pinnedSearchTopInset: CGFloat = 5

    private var showsTabControls: Bool {
        model.hasCheckedSession && model.account != nil && model.sessionError == nil
    }

    private var headerCollapseDistance: CGFloat {
        if showsTabControls {
            switch tab {
            case .courses:
                return studyNavigationHeight + studyHeaderVerticalSpacing - pinnedSearchTopInset
            case .homeworks:
                return studyNavigationHeight + studyHeaderVerticalSpacing + homeworkFilterHeight
            case .inbox:
                break
            }
        }
        return studyNavigationHeight
    }

    private var studyHeader: some View {
        VStack(spacing: studyHeaderVerticalSpacing) {
            VStack(spacing: 12) {
                ScrollPageTitle(title: MainTab.study.rawValue)
                Picker("工作台", selection: $tab) {
                    ForEach(StudyHomeTab.allCases) { item in Text(item.rawValue).tag(item) }
                }
                .pickerStyle(.segmented)
            }
            .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height in
                studyNavigationHeight = height
            }
            .accessibilityHidden(studyNavigationHeight > 0 && headerOffset >= studyNavigationHeight)
            if showsTabControls && tab == .courses {
                courseSearch
            } else if showsTabControls && tab == .homeworks {
                homeworkFilterBar
                    .accessibilityHidden(headerOffset >= headerCollapseDistance)
            }
        }
        .padding(.horizontal, studyHeaderSideInset)
        // Preserve the expanded inset so changing the header position doesn't change the scroll offset.
        .offset(y: -min(headerOffset, headerCollapseDistance))
        .clipped()
    }

    private var courseSearch: some View {
        VStack(spacing: 6) {
            GlassEffectContainer(spacing: courseSearchSpacing) {
                HStack(spacing: courseSearchSpacing) {
                    HStack(spacing: 8) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 16, weight: .medium))
                            .foregroundStyle(.secondary)
                            .accessibilityHidden(true)
                        TextField("搜索课程名、老师或拼音", text: $query)
                            .font(.body)
                            .focused($searchFocused)
                            .submitLabel(.search)
                            .onSubmit { searchFocused = false }
                        if !query.isEmpty {
                            Button("清除搜索", systemImage: "xmark.circle.fill") { query = "" }
                                .labelStyle(.iconOnly)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.horizontal, 14)
                    .frame(height: courseSearchHeight)
                    .glassEffect(.regular.interactive(), in: .capsule)

                    Menu {
                        Picker("排序", selection: $sort) {
                            ForEach(CourseSort.allCases) { Text($0.rawValue).tag($0) }
                        }
                    } label: {
                        Image(systemName: "arrow.up.arrow.down")
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(Color(uiColor: .systemBlue))
                            .frame(width: courseSearchHeight, height: courseSearchHeight)
                            .contentShape(.circle)
                    }
                    .glassEffect(.regular.interactive(), in: .circle)
                    .accessibilityLabel("排序")
                    .accessibilityValue(sort.rawValue)
                }
            }
            if model.loading.contains(.courses) {
                if model.progressTotal > 0 {
                    ProgressView(value: Double(model.progressDone), total: Double(model.progressTotal)) {
                        HStack {
                            Text("正在同步课程进度")
                            Spacer()
                            Text("\(model.progressDone)/\(model.progressTotal)")
                                .monospacedDigit()
                                .contentTransition(.numericText())
                        }
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    }
                    .animation(.easeInOut(duration: 0.2), value: model.progressDone)
                } else {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.small)
                        Text("正在刷新课程").font(.caption2).foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }

    private var courseList: some View {
        List {
            let items = visibleCourses
            status(for: .courses, isEmpty: items.isEmpty,
                   empty: query.isEmpty ? "暂无进行中的课程" : "未找到匹配的课程")
            ForEach(items) { course in
                Button {
                    model.recordOpened(course)
                    path.append(.course(course.id, .tasks, ""))
                } label: {
                    HStack(spacing: 12) {
                        CourseCover(course: course, width: 58, height: 44)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(course.name.isEmpty ? "未命名课程" : course.name).font(.headline).lineLimit(1)
                            if !course.descriptionLine.isEmpty {
                                Text(course.descriptionLine).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                            }
                            if course.progressLoaded && course.totalTasks > 0 {
                                ProgressView(value: course.progressFraction) {
                                    HStack {
                                        Text("已完成 \(course.completedTasks) · 未完成 \(course.unfinishedTasks)")
                                        Spacer()
                                        Text("\(Int(course.progressFraction * 100))%")
                                            .monospacedDigit().foregroundStyle(.secondary)
                                    }
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                }
                            } else if course.progressLoaded {
                                Text("暂无未完成任务点").font(.caption).foregroundStyle(.secondary)
                            } else {
                                Text(model.progressTotal > 0 ? "正在获取任务点进度…" : "点击查看章节任务点")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                .foregroundStyle(.primary)
                .swipeActions {
                    if let next = StudyBackend.studyURL(course.firstUnfinishedChapterUrl) {
                        Button("继续学习") {
                            model.recordOpened(course)
                            open(next, title: course.name)
                        }
                    }
                }
            }
        }
        .contentMargins(.top, studyHeaderVerticalSpacing, for: .scrollContent)
        .contentMargins(.bottom, 8, for: .scrollContent)
        .scrollClipDisabled()
        .scrollDismissesKeyboard(.interactively)
        .scrollBounceBehavior(.always, axes: .vertical)
        .onScrollGeometryChange(for: CGFloat.self, of: headerScrollOffset) { _, offset in
            headerOffset = offset
        }
        .refreshable { await model.refresh(.courses, force: true, releasePullIndicator: true) }
    }

    private var homeworkFilterBar: some View {
        HStack {
            Text("作业状态")
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(.secondary)
                .padding(.leading, 4)
                .accessibilityHidden(true)
            Spacer()
            Menu {
                Picker("作业状态", selection: $filter) {
                    ForEach(HomeworkFilter.allCases) { Text($0.rawValue).tag($0) }
                }
            } label: {
                HStack(spacing: 4) {
                    Text(filter.rawValue).font(.system(size: 14, weight: .semibold))
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.system(size: 11, weight: .bold))
                }
                .foregroundStyle(.primary)
                .padding(.horizontal, 12)
                .frame(height: homeworkFilterHeight)
                .background(Color(uiColor: .tertiarySystemFill), in: .capsule)
                .contentShape(.capsule)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("作业状态")
            .accessibilityValue(filter.rawValue)
        }
    }

    private var homeworkList: some View {
        let items = model.homeworks.filter(filter.includes)
        let showLoading = model.homeworks.isEmpty && model.showsInitialLoader(for: .homeworks)
        return ZStack {
            homeworkRows(items)
            if items.isEmpty {
                centeredListState(for: .homeworks, loading: showLoading, empty: "暂无对应状态的作业") {
                    if let url = StudyBackend.studyURL("https://mooc1-api.chaoxing.com/work/stu-work") {
                        Button("打开网页版作业") { open(url, title: "我的作业（网页版）") }
                    }
                }
            }
        }
    }

    private func homeworkRows(_ items: [StudyHomework]) -> some View {
        List {
            if items.isEmpty {
                emptyRefreshRow
            } else {
                Section {
                    if let error = model.errors[.homeworks] {
                        refreshError(error, for: .homeworks)
                    }
                    ForEach(items) { item in
                        StudyLinkRow(title: item.title,
                                     metadata: [item.courseName, item.statusLabel, item.remainingText, item.score],
                                     url: item.url, open: open)
                    }
                }
            }
        }
        .contentMargins(.top, studyHeaderVerticalSpacing, for: .scrollContent)
        .contentMargins(.bottom, 8, for: .scrollContent)
        .scrollClipDisabled()
        .scrollBounceBehavior(.always, axes: .vertical)
        .onScrollGeometryChange(for: CGFloat.self, of: headerScrollOffset) { _, offset in
            headerOffset = offset
        }
        .refreshable { await model.refresh(.homeworks, force: true) }
    }

    private var inboxList: some View {
        ZStack {
            inboxRows
            if model.messages.isEmpty {
                centeredListState(for: .inbox, loading: model.showsInitialLoader(for: .inbox), empty: "收件箱暂无通知") {
                    if let url = StudyBackend.studyURL(model.inboxURL) {
                        Button("打开网页版收件箱") { open(url, title: "收件箱") }
                    }
                }
            }
        }
    }

    private var inboxRows: some View {
        List {
            if model.messages.isEmpty && model.inboxCursor.isEmpty {
                emptyRefreshRow
            }
            if !model.messages.isEmpty, let error = model.errors[.inbox] {
                refreshError(error, for: .inbox)
            }
            ForEach(model.messages) { message in
                NavigationLink(value: Route.message(message.id)) {
                    VStack(alignment: .leading, spacing: 4) {
                        Label(message.title, systemImage: message.unread ? "envelope.badge" : "envelope.open")
                        StudyMetadata(values: [message.sender, message.courseName, message.timeText])
                        Text(message.summary).font(.subheadline).lineLimit(2)
                    }
                }
            }
            if !model.inboxCursor.isEmpty {
                Button("加载更多") { Task { await model.refresh(.inbox, nextPage: true) } }
                    .disabled(model.loading.contains(.inbox))
            }
            if !model.messages.isEmpty, let url = StudyBackend.studyURL(model.inboxURL) {
                Button("打开网页版收件箱") { open(url, title: "收件箱") }
            }
        }
        .contentMargins(.top, 10, for: .scrollContent)
        .contentMargins(.bottom, 8, for: .scrollContent)
        .scrollClipDisabled()
        .scrollBounceBehavior(.always, axes: .vertical)
        .onScrollGeometryChange(for: CGFloat.self, of: headerScrollOffset) { _, offset in
            headerOffset = offset
        }
        .refreshable { await model.refresh(.inbox, force: true) }
    }

    private var emptyRefreshRow: some View {
        // A transparent row keeps native pull-to-refresh available in an empty List.
        Color.clear
            .frame(height: 1)
            .listRowInsets(EdgeInsets())
            .listRowBackground(Color.clear)
            .listRowSeparator(.hidden)
            .accessibilityHidden(true)
    }

    private func centeredListState<Actions: View>(for tab: StudyHomeTab, loading: Bool, empty: String,
                                                  @ViewBuilder actions: () -> Actions) -> some View {
        VStack(spacing: 10) {
            if loading {
                HStack(spacing: 8) {
                    ProgressView()
                    Text("正在加载…")
                }
                .foregroundStyle(.secondary)
                .accessibilityElement(children: .combine)
                .allowsHitTesting(false)
            } else {
                if let error = model.errors[tab] {
                    refreshError(error, for: tab)
                } else {
                    Text(empty)
                        .foregroundStyle(.secondary)
                        .allowsHitTesting(false)
                }
                actions()
            }
        }
        .font(.system(size: listStateFontSize))
        .multilineTextAlignment(.center)
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func refreshError(_ error: String, for tab: StudyHomeTab) -> some View {
        VStack(spacing: 6) {
            Text(error).foregroundStyle(.secondary)
            Button("重试") { Task { await model.refresh(tab, force: true) } }
        }
    }

    private func headerScrollOffset(_ geometry: ScrollGeometry) -> CGFloat {
        min(headerCollapseDistance, max(0, geometry.contentOffset.y + geometry.contentInsets.top))
    }

    @ViewBuilder
    private func status(for tab: StudyHomeTab, isEmpty: Bool, empty: String) -> some View {
        if !model.loading.contains(tab), let error = model.errors[tab] {
            VStack(alignment: .leading) {
                Text(error)
                Button("重试") { Task { await model.refresh(tab, force: true) } }
            }
        } else if !model.loading.contains(tab) && isEmpty {
            Text(empty).foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private func destination(_ route: Route) -> some View {
        switch route {
        case let .course(id, tab, target):
            if let course = model.courses.first(where: { $0.id == id }) {
                CourseDetailView(course: course, browser: browser, initialTab: tab, targetID: target, open: open) {
                    model.updateCourseProgress($0, courseID: id)
                }
                .toolbarVisibility(.visible, for: .navigationBar)
            }
        case let .message(id):
            if let message = model.messages.first(where: { $0.id == id }) {
                List {
                    Text(message.content.isEmpty ? message.summary : message.content)
                    StudyMetadata(values: [message.sender, message.courseName, message.timeText])
                    if let course = relatedCourse(message) {
                        Button("在课程中查看") {
                            let text = "\(message.title) \(message.summary)"
                            let detail: CourseTab = text.contains("考试") || text.contains("试卷") ? .exams
                                : (text.contains("作业") ? .homeworks : .tasks)
                            model.recordOpened(course)
                            path.append(.course(course.id, detail, message.targetId))
                        }
                    }
                    if let url = StudyBackend.studyURL(message.url) {
                        Button("打开网页版通知") { open(url, title: message.title) }
                    }
                }
                .navigationTitle(message.title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbarVisibility(.visible, for: .navigationBar)
            }
        }
    }

    private var visibleCourses: [StudyCourse] {
        let search = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let matched = model.courses.filter { course in
            search.isEmpty || [course.name, course.teacher].contains { name in
                if name.localizedCaseInsensitiveContains(search) { return true }
                let words = pinyin(name).split(separator: " ")
                let compact = search.replacingOccurrences(of: " ", with: "")
                return words.joined().contains(compact) || String(words.compactMap(\.first)).contains(compact)
            }
        }
        switch sort {
        case .recent:
            return matched.sorted { model.recent[$0.id, default: 0] > model.recent[$1.id, default: 0] }
        case .progress:
            return matched.sorted {
                ($0.progressRank, $0.progressFraction, -$0.unfinishedTasks, $0.completedTasks)
                    < ($1.progressRank, $1.progressFraction, -$1.unfinishedTasks, $1.completedTasks)
            }
        case .name:
            return matched.sorted { pinyin($0.name).localizedStandardCompare(pinyin($1.name)) == .orderedAscending }
        }
    }

    private func pinyin(_ text: String) -> String {
        (text.applyingTransform(.mandarinToLatin, reverse: false) ?? text)
            .folding(options: [.diacriticInsensitive, .caseInsensitive], locale: Locale(identifier: "zh-Hans"))
    }

    private func relatedCourse(_ message: StudyMessage) -> StudyCourse? {
        model.courses.first { course in
            if !message.courseId.isEmpty {
                return course.courseId == message.courseId && (message.classId.isEmpty || course.classId == message.classId)
            }
            return !message.courseName.isEmpty && course.name == message.courseName
        }
    }

    private func openLogin(account: SavedStudyAccount? = nil) {
        let account = account ?? model.savedAccounts.first { $0.id == model.profileID }
        let password = account.flatMap { try? $0.password() }
        browser.openLogin(username: account?.username, password: password)
        webPage = WebPage(title: "登录学习通", isLogin: true)
    }

    private func switchSavedAccount(_ account: SavedStudyAccount) {
        Task {
            do {
                try await model.switchToSavedAccount(account)
                if model.profileID == account.id, model.account != nil {
                    path = []
                    mainTab = .study
                    await model.refresh(tab)
                }
            } catch {
                switchError = error.localizedDescription
            }
        }
    }

    private func selectProfile(_ id: String) {
        Task {
            do {
                try await model.switchToCachedSession(id)
                if model.profileID == id, model.account != nil {
                    path = []
                    mainTab = .study
                    await model.refresh(tab)
                }
            } catch {
                switchError = error.localizedDescription
            }
        }
    }

    private func open(_ url: URL, title: String) {
        browser.open(url)
        webPage = WebPage(title: title)
    }
}

struct CourseCover: View {
    let course: StudyCourse
    let width: CGFloat
    let height: CGFloat

    var body: some View {
        AsyncImage(url: StudyBackend.studyURL(course.coverUrl)) { image in
            image.resizable().scaledToFill()
        } placeholder: {
            Image(systemName: "book").foregroundStyle(.secondary)
        }
        .frame(width: width, height: height)
        .background(.quaternary)
        .clipShape(.rect(cornerRadius: 10))
        .accessibilityHidden(true)
    }
}

private struct LoginCompletion: ViewModifier {
    @ObservedObject var browser: CourseBrowser
    let page: Bool
    let onLoaded: () async -> Void

    func body(content: Content) -> some View {
        content.task(id: browser.isLoading) {
            if page && browser.canFinishLogin { await onLoaded() }
        }
    }
}

struct StudyMetadata: View {
    let values: [String]
    var body: some View {
        let text = values.filter { !$0.isEmpty }.joined(separator: " · ")
        if !text.isEmpty {
            Text(text).font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct StudyLinkRow: View {
    let title: String
    let metadata: [String]
    let url: String?
    let open: (URL, String) -> Void

    var body: some View {
        if let url = StudyBackend.studyURL(url) {
            Button { open(url, title) } label: { label }.foregroundStyle(.primary)
        } else {
            label
        }
    }

    private var label: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.headline)
            StudyMetadata(values: metadata)
        }
    }
}
