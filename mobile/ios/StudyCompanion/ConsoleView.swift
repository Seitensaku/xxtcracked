import SwiftUI
import WebKit

enum StudyPageMode: String, Decodable {
    case chapter, homework, exam, other

    init(url: URL) {
        guard url.scheme == "https", url.host.map(StudyBackend.isStudyDomain) == true else {
            self = .other
            return
        }
        let path = url.path.lowercased()
        if ["/mycourse/studentstudy", "/knowledge/cards"].contains(where: path.contains) {
            self = .chapter
        } else if ["/exam-ans/", "/exam/test", "testreversion", "reversionstarttest", "/mooc2/exam/"]
            .contains(where: path.contains) && !path.contains("examlist") {
            self = .exam
        } else if ["dohomework", "/mooc2/work/", "/work/dowork", "/api/work"]
            .contains(where: path.contains) && !path.contains("worklist") {
            self = .homework
        } else {
            self = .other
        }
    }

    var label: String {
        switch self {
        case .chapter: "章节模式"
        case .homework: "作业模式"
        case .exam: "考试模式"
        case .other: "浏览模式"
        }
    }

    var info: [String: String] {
        ["mode": rawValue, "label": label, "detail": "进入做题页面后可识别并填写题目"]
    }
}

struct ChapterCatalogItem: Decodable, Identifiable {
    let id: Int
    let title: String
    let current: Bool
    let depth: Int
}

extension CourseBrowser {
    func consoleRequest(_ path: String, page: UUID, values: [String: Any] = [:],
                        callback: StudyBrowserHandler? = nil) async throws -> [String: Any] {
        var request = values
        request["operation"] = "console"
        request["path"] = path
        request["page"] = page.uuidString
        let data = try JSONSerialization.data(withJSONObject: request)
        let response = try await StudyBackend.callJSON(data, browser: callback)
        guard let object = try JSONSerialization.jsonObject(with: response) as? [String: Any] else {
            throw StudyFailure(message: "控制台返回数据无法读取。")
        }
        return object
    }

    func chapterCatalog() async throws -> [ChapterCatalogItem] {
        guard StudyPageMode(url: pageURL) == .chapter else { return [] }
        let value = try await webView.evaluateJavaScript("""
            (() => {
                const tree = document.querySelector('#coursetree, .posCatalog_level, .posCatalog_box, .fanyaChapterWhite');
                if (!tree) return '[]';
                const selector = '.posCatalog_select, .ncells, li[id^="cur"]';
                const rows = [...tree.querySelectorAll(selector)].filter(row =>
                    !row.querySelector(selector) || row.classList.contains('firstLayer'));
                return JSON.stringify(rows.map((row, id) => {
                    row.dataset.studyCatalogId = id;
                    const label = row.querySelector('.posCatalog_name, .chapterText, a');
                    const title = (label?.textContent || row.innerText || '').trim().split('\\n')[0].trim();
                    let depth = 0;
                    for (let node = row.parentElement; node && node !== tree; node = node.parentElement) {
                        if (node.matches('ul, .posCatalog_level')) depth++;
                    }
                    return {id, title, depth, current: row.matches('.posCatalog_active, .currents, .active') ||
                        !!row.querySelector('.posCatalog_active, .currents')};
                }).filter(row => row.title));
            })()
            """)
        guard let text = value as? String else { return [] }
        return try JSONDecoder().decode([ChapterCatalogItem].self, from: Data(text.utf8))
    }

    func selectChapter(_ item: ChapterCatalogItem) async throws {
        _ = try await webView.callAsyncJavaScript("""
            const row = document.querySelector(`[data-study-catalog-id="${id}"]`);
            if (row) (row.querySelector('a, .posCatalog_name, .chapterText') || row).click();
            """, arguments: ["id": item.id], in: nil, contentWorld: .page)
    }
}

struct ConsoleView: View {
    @ObservedObject var browser: CourseBrowser
    let page: UUID
    let mode: StudyPageMode
    @AppStorage(AIProvider.activePreference) private var provider = AIProvider.deepseek.rawValue
    @Environment(\.dismiss) private var dismiss
    @State private var available: [AIProvider] = []
    @State private var status = TaskStatus()
    @State private var detectedMode: StudyPageMode?
    @State private var detectedLabel: String?
    @State private var modeDetail = ""
    @State private var error: String?
    @State private var busy = false
    @State private var logs: [LogLine] = []
    @AppStorage("console.exam.minutes") private var examMinutes = 30.0
    @AppStorage("console.homework.submit") private var submitHomework = false
    @AppStorage("console.exam.timed") private var timedExam = false
    @AppStorage("console.chapter.submit") private var submitChapter = true

    private var running: Bool { browser.solving || status.running }
    private var activeMode: StudyPageMode { detectedMode ?? mode }
    private var selected: AIProvider? { available.first { $0.rawValue == provider } }
    private var validExamMinutes: Bool { (0.5...300).contains(examMinutes) }
    private var canStartAnswering: Bool { selected != nil && !busy && !browser.isLoading }
    private let cardInsets = EdgeInsets(top: 12, leading: 16, bottom: 12, trailing: 16)

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    modeAndEngineCard
                        .listRowInsets(cardInsets)
                        .listRowSeparator(.hidden)
                }
                if running || activeMode != .other {
                    Section {
                        if running {
                            VStack(alignment: .leading, spacing: 8) {
                                ProgressView(status.label.isEmpty ? "正在准备…" : status.label)
                                if status.start > 0 {
                                    Text(Date(timeIntervalSince1970: status.start), style: .timer)
                                        .monospacedDigit().foregroundStyle(.secondary)
                                }
                            }
                            Button(status.paused ? "继续当前任务" : "暂停当前任务",
                                   systemImage: status.paused ? "play" : "pause") {
                                Task { await command("/api/solve/toggle_pause") }
                            }
                            .disabled(!status.running)
                            Button("停止当前任务", systemImage: "stop", role: .destructive) { browser.leavePage() }
                        } else if activeMode == .chapter {
                            chapterActions
                                .listRowInsets(cardInsets)
                                .listRowSeparator(.hidden)
                        } else {
                            taskActions
                        }
                    } header: {
                        Text("任务执行")
                            .font(.footnote.weight(.medium))
                            .foregroundStyle(.secondary)
                            .textCase(nil)
                            .listRowInsets(.horizontal, 16)
                    }
                }
                if activeMode == .chapter {
                    Section("章节选项") {
                        Toggle("软件静音", isOn: Binding(
                            get: { browser.chapterMuted },
                            set: { browser.setChapterMuted($0) }
                        ))
                        if !running {
                            Toggle(isOn: $submitChapter) {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("自动提交并跳转")
                                    Text("章节测试完成后跳转下一任务点")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            .accessibilityLabel("章节测试完成后自动提交并跳转下一任务点")
                        }
                    }
                }
                Section("运行日志") {
                    if logs.isEmpty {
                        Text("暂无运行日志").foregroundStyle(.secondary)
                    } else {
                        ForEach(logs) { line in
                            VStack(alignment: .leading, spacing: 3) {
                                Text(line.time).font(.caption).monospacedDigit().foregroundStyle(.secondary)
                                Text(line.message).font(.footnote).textSelection(.enabled)
                            }
                        }
                        ShareLink(item: logs.map { "[\($0.time)] \($0.message)" }.joined(separator: "\n")) {
                            Label("导出运行日志", systemImage: "square.and.arrow.up")
                        }
                        Button("清空日志", systemImage: "trash", role: .destructive) {
                            Task { await command("/api/logs/clear"); await refresh() }
                        }
                    }
                }
            }
            .contentMargins(.top, 12, for: .scrollContent)
            .listSectionSpacing(.compact)
            .navigationTitle("控制台")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("完成", systemImage: "checkmark") { dismiss() } }
            }
            .alert("控制台", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
                Button("好", role: .cancel) {}
            } message: { Text(error ?? "") }
            .task {
                available = AIProvider.allCases.filter { (try? $0.readKey().isEmpty) == false }
                if selected == nil, let first = available.first { provider = first.rawValue }
                await refresh()
                while !Task.isCancelled && browser.pageID == page {
                    do { try await Task.sleep(for: .milliseconds(400)) } catch { break }
                    if browser.solving || status.running { await refresh() }
                }
            }
            .task(id: browser.isLoading) {
                if !running && !browser.isLoading { await detect() }
            }
        }
    }

    private var modeAndEngineCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Text(detectedLabel ?? activeMode.label)
                        .font(.subheadline.weight(.semibold))
                        .padding(.horizontal, 10).padding(.vertical, 4)
                        .background(.tint.opacity(0.12), in: .capsule)
                        .accessibilityLabel("当前模式：\(detectedLabel ?? activeMode.label)")
                    Spacer(minLength: 0)
                    Button {
                        Task { await detect() }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.clockwise").accessibilityHidden(true)
                            Text("重新识别")
                        }
                        .font(.subheadline)
                    }
                    .buttonStyle(.borderless)
                    .disabled(busy || running || browser.isLoading)
                }
                if !modeDetail.isEmpty {
                    Text(modeDetail).font(.footnote).foregroundStyle(.secondary)
                }
            }
            Divider()
            if available.isEmpty {
                Text("请先在「设置」配置 API Key。").font(.footnote).foregroundStyle(.secondary)
            } else {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("AI 引擎").font(.body.weight(.semibold))
                        if let model = selected?.savedModel, !model.isEmpty {
                            Text(model).font(.footnote).foregroundStyle(.secondary).lineLimit(1)
                        }
                    }
                    Spacer(minLength: 0)
                    Menu {
                        Picker("AI 引擎", selection: $provider) {
                            ForEach(available) { Text($0.title).tag($0.rawValue) }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Text(selected?.title ?? "选择引擎")
                            Image(systemName: "chevron.up.chevron.down")
                                .font(.caption2.weight(.semibold))
                        }
                        .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("选择 AI 引擎")
                    .accessibilityValue(selected?.title ?? "")
                    .disabled(running)
                }
            }
        }
    }

    private var chapterActions: some View {
        VStack(spacing: 6) {
            Button {
                Task { await start("/api/chapter/start", options: ["auto_submit_quiz": submitChapter]) }
            } label: {
                chapterActionLabel("启动章节全自动", detail: "视频、弹题和测验",
                                   icon: "play.circle.fill", prominent: true)
                    .glassEffect(.regular.tint(canStartAnswering ? .accentColor : .gray).interactive(), in: .capsule)
            }
            .accessibilityLabel("启动章节全自动（视频 + 弹题 + 测验）")
            Button {
                Task { await start("/api/solve/start", options: [:]) }
            } label: {
                chapterActionLabel("仅识别并填写当前页题目", detail: "不自动提交", icon: "sparkles")
            }
            .accessibilityLabel(solveLabel)
        }
        .buttonStyle(.plain)
        .disabled(!canStartAnswering)
    }

    private func chapterActionLabel(_ title: String, detail: String, icon: String, prominent: Bool = false) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .frame(width: 24)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).fontWeight(prominent ? .semibold : .regular)
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(prominent ? Color.white.opacity(0.9) : Color.secondary)
            }
        }
        .foregroundStyle(prominent ? Color.white : (canStartAnswering ? Color.accentColor : Color.secondary))
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .contentShape(.rect)
    }

    @ViewBuilder
    private var taskActions: some View {
        if activeMode != .other {
            Button {
                Task {
                    var options: [String: Any] = ["auto_submit": activeMode == .homework && submitHomework]
                    if activeMode == .exam && timedExam { options["delay_minutes"] = examMinutes }
                    await start("/api/solve/start", options: options)
                }
            } label: {
                Label(solveLabel, systemImage: "sparkles")
                    .labelStyle(.titleAndIcon)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 4)
            }
            .buttonStyle(.glassProminent)
            .disabled(!canStartAnswering || (activeMode == .exam && timedExam && !validExamMinutes))
        }
        if activeMode == .homework { Toggle("答案全部填入完成后自动提交作业", isOn: $submitHomework) }
        if activeMode == .exam {
            Toggle("定时自动交卷（到点且全卷做完后交卷）", isOn: $timedExam)
            LabeledContent("开始考试后（分钟）") {
                TextField("分钟", value: $examMinutes, format: .number)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
            }
            if !validExamMinutes { Text("请输入 0.5–300 分钟。").font(.caption).foregroundStyle(.secondary) }
            Button("仅定时交卷", systemImage: "timer") {
                Task { await start("/api/exam/timed-submit", options: ["delay_minutes": examMinutes]) }
            }
            .disabled(busy || browser.isLoading || !validExamMinutes)
            .accessibilityHint("答案已填写完毕时，可直接启动交卷倒计时。")
        }
    }

    private var solveLabel: String {
        switch activeMode {
        case .chapter: "仅识别并填写当前页题目（不自动提交）"
        case .exam: timedExam ? "开始考试作答（\(examMinutes.formatted()) 分钟后自动交卷）" : "开始考试作答（不自动提交）"
        case .homework: submitHomework ? "开始作业作答（填完自动提交）" : "开始作业作答（不自动提交）"
        case .other: "提取当前页面题目并自动作答"
        }
    }

    private func detect() async {
        busy = true
        defer { busy = false }
        do {
            let result = try await browser.consoleRequest("/api/mode/detect", page: page,
                values: ["hint": mode.info], callback: browser.browserHandler(page: page))
            let info = result["page_mode"] as? [String: Any]
            detectedMode = (info?["mode"] as? String).flatMap(StudyPageMode.init(rawValue:))
            detectedLabel = info?["label"] as? String
            modeDetail = info?["detail"] as? String ?? ""
        } catch { self.error = error.localizedDescription }
    }

    private func start(_ path: String, options: [String: Any]) async {
        busy = true
        defer { busy = false }
        do {
            var values = options
            if path != "/api/exam/timed-submit" {
                guard let selected else { return }
                let key = try selected.readKey()
                guard !key.isEmpty else { throw StudyFailure(message: "请先在「设置」配置 API Key。") }
                values["target"] = selected.rawValue
                values["key"] = key
                values["model"] = selected.savedModel
                values["effort"] = selected.savedEffort
            }
            guard let task = browser.startSolving(page: page, mode: activeMode,
                                                  canAdvanceChapter: path == "/api/chapter/start") else {
                throw StudyFailure(message: "请等待当前网页加载完成，或先停止现有任务。")
            }
            do {
                values["task"] = task.uuidString
                values["hint"] = activeMode.info
                let response = try await browser.consoleRequest(path, page: page, values: values,
                                                                 callback: browser.browserHandler(page: page, task: task))
                try validate(response)
                browser.monitorSolve(task, page: page)
                await refresh()
            } catch {
                browser.finishSolving(task)
                throw error
            }
        } catch { self.error = error.localizedDescription }
    }

    private func command(_ path: String) async {
        do { try validate(await browser.consoleRequest(path, page: page)) }
        catch { self.error = error.localizedDescription }
    }

    private func validate(_ result: [String: Any]) throws {
        guard result["ok"] as? Bool == true else {
            throw StudyFailure(message: result["error"] as? String ?? result["message"] as? String ?? "操作失败。")
        }
    }

    private func refresh() async {
        guard let result = try? await browser.consoleRequest("/api/ios/events", page: page) else { return }
        let state = result["task_state"] as? [String: Any] ?? [:]
        status = TaskStatus(running: state["running"] as? Bool ?? false, paused: state["paused"] as? Bool ?? false,
                            start: state["started_at"] as? Double ?? 0, label: state["stage_label"] as? String ?? "")
        logs = (result["logs"] as? [[String: Any]] ?? []).compactMap { row in
            guard let id = row["seq"] as? Int, let data = row["data"] as? [String: Any],
                  let message = data["message"] as? String else { return nil }
            return LogLine(id: id, time: row["ts"] as? String ?? "", message: message)
        }.reversed()
    }

    private struct TaskStatus {
        var running = false
        var paused = false
        var start = 0.0
        var label = ""
    }

    private struct LogLine: Identifiable {
        let id: Int
        let time: String
        let message: String
    }
}
