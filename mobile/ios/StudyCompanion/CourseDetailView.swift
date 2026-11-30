import SwiftUI

enum CourseTab: String, CaseIterable, Identifiable {
    case tasks
    case chapters
    case homeworks
    case exams

    var id: Self { self }
    var title: String {
        switch self {
        case .tasks: "任务"
        case .chapters: "章节"
        case .homeworks: "作业"
        case .exams: "考试"
        }
    }
}

struct CourseDetailView: View {
    let course: StudyCourse
    let browser: CourseBrowser
    let targetID: String
    let open: (URL, String) -> Void
    let updateProgress: (StudyResult) -> Void
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var selected: CourseTab
    @State private var detail: StudyResult?
    @State private var refreshedTabs: [CourseTab: StudyResult] = [:]
    @State private var loading = false
    @State private var resolvingJump = false
    @State private var jumpTask: Task<Void, Never>?
    @State private var failure: String?

    init(course: StudyCourse, browser: CourseBrowser, initialTab: CourseTab, targetID: String,
         open: @escaping (URL, String) -> Void, updateProgress: @escaping (StudyResult) -> Void) {
        self.course = course
        self.browser = browser
        self.targetID = targetID
        self.open = open
        self.updateProgress = updateProgress
        _selected = State(initialValue: initialTab)
    }

    var body: some View {
        VStack(spacing: 0) {
            overview
            Picker("课程详情", selection: $selected) {
                ForEach(CourseTab.allCases) { tab in
                    let count = badge(for: tab)
                    Text(count > 0 ? "\(tab.title) (\(count))" : tab.title).tag(tab)
                }
            }
            .pickerStyle(.segmented)
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
            ScrollViewReader { scroll in
                List {
                    if loading && detail == nil {
                        ProgressView("正在同步课程详情…")
                    }
                    if let failure {
                        Text(failure)
                        Button("重试") { Task { await load(only: detail == nil ? nil : selected) } }
                    }
                    if let content = refreshedTabs[selected] ?? detail {
                        section(content)
                    }
                }
                .contentMargins(.top, 8, for: .scrollContent)
                .listSectionSpacing(.compact)
                .refreshable { await load(only: detail == nil ? nil : selected) }
                .onChange(of: detail != nil) { _, loaded in
                    if loaded && !targetID.isEmpty {
                        withAnimation { scroll.scrollTo(targetID, anchor: .center) }
                    }
                }
            }
        }
        .background(Color(uiColor: .systemGroupedBackground))
        .toolbarVisibility(.hidden, for: .tabBar)
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .onDisappear { jumpTask?.cancel() }
    }

    private var overview: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                CourseCover(course: course, width: 78, height: 52)
                VStack(alignment: .leading, spacing: 4) {
                    Text(course.name).font(.headline).lineLimit(2)
                    if !course.descriptionLine.isEmpty {
                        Text(course.descriptionLine).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
            }
            let chapters = refreshedTabs[.chapters] ?? detail
            let total = chapters?.totalTasks ?? course.totalTasks
            let completed = chapters?.completedTasks ?? course.completedTasks
            let unfinished = chapters?.unfinishedTasks ?? course.unfinishedTasks
            if total > 0 || chapters?.progressLoaded == true || course.progressLoaded {
                let fraction = total > 0 ? min(1, max(0, Double(completed) / Double(total))) : 1
                ProgressView(value: fraction) {
                    HStack {
                        Text("任务点进度：已完成 \(completed) · 未完成 \(unfinished)")
                        Spacer()
                        Text("\(Int(fraction * 100))% (\(completed)/\(total))").monospacedDigit()
                    }
                    .font(.caption)
                }
            }
            if let links = detail?.extraLinks, !links.isEmpty {
                ScrollView(.horizontal) {
                    HStack {
                        ForEach(links) { link in
                            if let url = StudyBackend.studyURL(link.url) {
                                Button(link.label) { open(url, "\(course.name) · \(link.label)") }
                                    .buttonStyle(.glass)
                            }
                        }
                    }
                }
                .scrollIndicators(.hidden)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal)
        .padding(.vertical, 8)
    }

    private func badge(for tab: CourseTab) -> Int {
        let data = refreshedTabs[tab] ?? detail
        switch tab {
        case .tasks: return data?.tasks?.count { $0.ongoing == true } ?? 0
        case .chapters: return data?.unfinishedTasks ?? course.unfinishedTasks
        case .homeworks: return data?.homeworks?.count { (0...1).contains($0.statusGroup) } ?? 0
        case .exams: return data?.exams?.count ?? 0
        }
    }

    private func jumpToUnfinished(_ data: StudyResult) async {
        guard !loading, !resolvingJump else { return }
        resolvingJump = true
        defer { resolvingJump = false }
        let candidates = [data.firstUnfinishedChapterUrl, course.firstUnfinishedChapterUrl, data.firstChapterUrl,
                          course.firstChapterUrl, data.chapterListUrl, course.courseUrl]
        guard let initialURL = candidates.lazy.compactMap(StudyBackend.studyURL).first else { return }
        var destination = initialURL
        let signed = initialURL.path.contains("studentstudy") &&
            URLComponents(url: initialURL, resolvingAgainstBaseURL: false)?.queryItems?.contains {
                $0.name == "enc" && $0.value?.isEmpty == false
            } == true
        if !signed, let result = await load(only: .chapters) {
            destination = [result.firstUnfinishedChapterUrl, result.firstChapterUrl]
                .lazy.compactMap(StudyBackend.studyURL).first ?? initialURL
        }
        guard !Task.isCancelled else { return }
        open(destination, course.name)
    }

    @ViewBuilder
    private func section(_ data: StudyResult) -> some View {
        if selected == .chapters { chapterOverview(data) }
        Section {
            switch selected {
            case .tasks:
                let tasks = data.tasks ?? []
                if tasks.isEmpty { empty("暂无课堂任务") }
                ForEach(tasks) { task in
                    StudyLinkRow(title: task.title, metadata: [task.typeLabel, task.statusLabel, task.subtitle, task.timeText],
                                 url: task.url, open: open)
                        .id(task.id)
                }
            case .chapters:
                let chapters = data.chapters ?? []
                if chapters.isEmpty { empty("未解析到章节列表") }
                ForEach(chapters) { chapter in
                    Button {
                        if let url = StudyBackend.studyURL(chapter.studyUrl) { open(url, course.name) }
                    } label: {
                        HStack(spacing: 8) {
                            Text(chapter.displayTitle)
                                .fontWeight(chapter.layer == 1 ? .semibold : .regular)
                                .lineLimit(2)
                            Spacer(minLength: 0)
                            if chapter.unfinishedCount > 0 {
                                Text("未完成 \(chapter.unfinishedCount)")
                                    .font(.caption2.weight(.semibold).monospacedDigit())
                                    .foregroundStyle(.red)
                                    .padding(.horizontal, 8).padding(.vertical, 3)
                                    .background(.red.opacity(0.12), in: .capsule)
                                    .fixedSize(horizontal: true, vertical: false)
                            } else if chapter.completed {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundStyle(.green).accessibilityLabel("已完成")
                            }
                        }
                        .padding(.leading, CGFloat(max(0, min(chapter.layer - 1, 2))) * 10)
                    }
                    .foregroundStyle(.primary)
                    .disabled(StudyBackend.studyURL(chapter.studyUrl) == nil)
                    .id(chapter.id)
                }
                if chapters.isEmpty { webList("打开课程网页版", url: course.courseUrl) }
            case .homeworks:
                let homeworks = data.homeworks ?? []
                if homeworks.isEmpty { empty("本课程暂无作业") }
                ForEach(homeworks) { item in
                    StudyLinkRow(title: item.title, metadata: [item.statusLabel, item.remainingText, item.score],
                                 url: item.url, open: open)
                        .id(item.id)
                }
                webList("打开网页版作业列表", url: data.workListUrl)
            case .exams:
                let exams = data.exams ?? []
                if exams.isEmpty { empty("暂未解析到考试项目") }
                ForEach(exams) { item in
                    StudyLinkRow(title: item.title, metadata: [item.statusLabel, item.timeText, item.score],
                                 url: item.url, open: open)
                        .id(item.id)
                }
                webList("打开网页版考试列表", url: data.examListUrl)
            }
        }
    }

    private func chapterOverview(_ data: StudyResult) -> some View {
        Section {
            let unfinished = data.unfinishedTasks ?? course.unfinishedTasks
            let actions = dynamicTypeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                : AnyLayout(HStackLayout(spacing: 8))
            VStack(alignment: .leading, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    if let title = data.firstUnfinishedChapterTitle, !title.isEmpty {
                        Text("最上方未完成")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.tint)
                        Text(title).font(.headline)
                    } else {
                        Text(unfinished > 0 ? "还有 \(unfinished) 个未完成任务点" : "本课程任务点已全部完成")
                            .font(.headline)
                    }
                }
                actions {
                    if unfinished > 0 {
                        Button {
                            jumpTask = Task { await jumpToUnfinished(data) }
                        } label: {
                            Label("跳转至未完成任务点", systemImage: "play.fill")
                                .labelStyle(.titleAndIcon)
                        }
                        .buttonStyle(.glassProminent)
                        .layoutPriority(1)
                        .disabled(resolvingJump || loading)
                    }
                    webList("网页目录", url: data.chapterListUrl ?? detail?.chapterListUrl)
                        .buttonStyle(.glass)
                }
                .font(.subheadline)
            }
            .padding(.vertical, 4)
        }
    }

    private func empty(_ message: String) -> some View {
        Text(message).foregroundStyle(.secondary)
    }

    @ViewBuilder
    private func webList(_ label: String, url: String?) -> some View {
        if let address = StudyBackend.studyURL(url) {
            Button(label) { open(address, "\(course.name) · \(selected.title)") }
        }
    }

    @MainActor
    @discardableResult
    private func load(only tab: CourseTab? = nil) async -> StudyResult? {
        guard !loading else { return nil }
        loading = true
        failure = nil
        defer { loading = false }
        do {
            let cookies = await browser.studyCookies()
            var arguments = course.detailArguments
            if let tab { arguments.insert(tab.rawValue, at: 3) }
            let request = StudyRequest(operation: tab == nil ? "detail" : "detail_tab",
                                       cookies: cookies, arguments: arguments)
            let result = try await StudyBackend.call(request, as: StudyResult.self).validated()
            guard !Task.isCancelled else { return nil }
            if result.rateLimited == true {
                failure = "课程数据暂时无法完整刷新，请稍后重试。"
            }
            if let tab {
                refreshedTabs[tab] = result
            } else {
                detail = result
            }
            if result.rateLimited != true, tab == nil || tab == .chapters { updateProgress(result) }
            return result
        } catch {
            if !Task.isCancelled { failure = error.localizedDescription }
            return nil
        }
    }
}
