import Security
import SwiftUI

enum AIProvider: String, CaseIterable, Identifiable {
    case deepseek, qwen, zhipu, doubao, kimi

    var id: Self { self }
    static let activePreference = "ai.provider"
    static var active: Self {
        Self(rawValue: UserDefaults.standard.string(forKey: activePreference) ?? "") ?? .deepseek
    }
    private var modelPreference: String { "ai.model.\(rawValue)" }
    private var modelsPreference: String { "ai.models.\(rawValue)" }
    var savedModel: String { UserDefaults.standard.string(forKey: modelPreference) ?? "" }
    var cachedModels: [String] { UserDefaults.standard.stringArray(forKey: modelsPreference) ?? [] }

    func cacheModels(_ models: [String]) {
        UserDefaults.standard.set(models, forKey: modelsPreference)
    }

    func selectModel(_ id: String) {
        guard !id.isEmpty else { return }
        UserDefaults.standard.set(id, forKey: modelPreference)
        UserDefaults.standard.set(rawValue, forKey: Self.activePreference)
    }

    var effortPreference: String { "ai.effort.\(rawValue)" }
    var savedEffort: String { UserDefaults.standard.string(forKey: effortPreference) ?? "medium" }
    var title: String {
        switch self {
        case .deepseek: "DeepSeek API"
        case .qwen: "千问 API"
        case .zhipu: "智谱 API"
        case .doubao: "豆包 API"
        case .kimi: "Kimi API"
        }
    }

    private var secret: StudyKeychain { StudyKeychain(service: "StudyCompanion.AI", account: rawValue) }
    func readKey() throws -> String { try secret.read() }
    func saveKey(_ key: String) throws { try secret.save(key) }
    func removeKey() throws {
        try secret.remove()
        UserDefaults.standard.removeObject(forKey: modelPreference)
        UserDefaults.standard.removeObject(forKey: modelsPreference)
    }
}

private struct StudyKeychain {
    let service: String
    let account: String

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    func read() throws -> String {
        var query = query
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return "" }
        guard status == errSecSuccess, let data = result as? Data else {
            throw failure("读取", status)
        }
        return String(decoding: data, as: UTF8.self)
    }

    func save(_ key: String) throws {
        let data = Data(key.utf8)
        let status = SecItemUpdate(query as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if status == errSecSuccess { return }
        if status == errSecItemNotFound {
            var newItem = query
            newItem[kSecValueData as String] = data
            newItem[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            let added = SecItemAdd(newItem as CFDictionary, nil)
            if added == errSecSuccess { return }
            if added == errSecDuplicateItem {
                let updated = SecItemUpdate(query as CFDictionary, [kSecValueData as String: data] as CFDictionary)
                if updated == errSecSuccess { return }
                throw failure("保存", updated)
            }
            throw failure("保存", added)
        }
        throw failure("保存", status)
    }

    func remove() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw failure("删除", status)
        }
    }

    private func failure(_ action: String, _ status: OSStatus) -> StudyFailure {
        let detail: String = switch status {
        case errSecMissingEntitlement: "应用签名缺少钥匙串权限，请用 Xcode 重新构建并安装。"
        case errSecInteractionNotAllowed: "请解锁设备后重试。"
        default: (SecCopyErrorMessageString(status, nil) as String?) ?? "请重试。"
        }
        return StudyFailure(message: "无法\(action)钥匙串凭据（\(status)）。\(detail)")
    }
}

struct SavedStudyAccount: Codable, Identifiable {
    let id: String
    let username: String
    var remark: String

    private var secret: StudyKeychain { StudyKeychain(service: "StudyCompanion.StudyAccount", account: id) }

    func password() throws -> String { try secret.read() }
    func setPassword(_ password: String) throws { try secret.save(password) }
    func removePassword() throws { try secret.remove() }
}

private struct AIStatus: Decodable, Sendable {
    let connected: Bool
    let message: String
    let models: [String]
    let recommended_model: String
}

private struct AIModelPresets: Decodable, Sendable {
    let models: [String]
    let defaultModel: String
}

struct AISettings: View {
    @ObservedObject var workspace: StudyWorkspaceModel
    let openLogin: () -> Void
    let switchSaved: (SavedStudyAccount) -> Void
    let switchSession: (String) -> Void
    @State private var editing: AccountEditor?
    @State private var pendingDelete: SavedStudyAccount?
    @State private var pendingSwitch: SavedStudyAccount?
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                accountSection
                Section("API 直连") {
                    ForEach(AIProvider.allCases) { provider in
                        NavigationLink(provider.title) { AIProviderSettings(provider: provider) }
                    }
                }
            }
            .contentMargins(.top, 0, for: .scrollContent)
            .contentMargins(.bottom, 8, for: .scrollContent)
            .toolbar(.hidden, for: .navigationBar)
            .sheet(item: $editing, onDismiss: {
                if let account = pendingSwitch {
                    pendingSwitch = nil
                    switchSaved(account)
                }
            }) { editor in
                StudyAccountEditor(account: editor.account) { account, password in
                    let isNew = !workspace.savedAccounts.contains { $0.id == account.id }
                    try workspace.saveAccount(account, password: password)
                    if isNew { pendingSwitch = account }
                    editing = nil
                }
            }
            .confirmationDialog("删除已保存账号？", isPresented: Binding(
                get: { pendingDelete != nil }, set: { if !$0 { pendingDelete = nil } }
            ), presenting: pendingDelete) { account in
                Button("删除", role: .destructive) {
                    Task {
                        do { try await workspace.deleteAccount(account) }
                        catch let issue { error = issue.localizedDescription }
                    }
                }
            }
            .alert("无法操作账号", isPresented: Binding(
                get: { error != nil }, set: { if !$0 { error = nil } }
            )) {
                Button("好", role: .cancel) {}
            } message: {
                Text(error ?? "")
            }
        }
    }

    private var accountSection: some View {
        Section {
            LabeledContent("登录状态", value: workspace.account == nil ? "未登录" : "已登录")
            if workspace.switchingAccount { ProgressView("正在切换账号…") }
            ForEach(workspace.savedAccounts) { account in
                HStack {
                    Button {
                        switchSaved(account)
                    } label: {
                        VStack(alignment: .leading) {
                            Text(account.username)
                            if !account.remark.isEmpty { Text(account.remark).font(.caption) }
                        }
                    }
                    .buttonStyle(.borderless)
                    Spacer()
                    if workspace.profileID == account.id && workspace.account != nil {
                        Text("当前账号").foregroundStyle(.secondary)
                    }
                    Button("编辑") { editing = AccountEditor(account: account) }.buttonStyle(.borderless)
                    Button("删除", role: .destructive) { pendingDelete = account }.buttonStyle(.borderless)
                }
            }
            let savedIDs = Set(workspace.savedAccounts.map(\.id))
            ForEach(workspace.profiles.filter { !savedIDs.contains($0.key) }.sorted { $0.value < $1.value }, id: \.key) {
                entry in
                Button("学习通账号 \(entry.value)") { switchSession(entry.key) }
            }
            Button("添加新账号") { editing = AccountEditor(account: nil) }
            if workspace.account == nil { Button("在官方网页登录", action: openLogin) }
        } header: {
            ScrollPageSectionHeader(title: "设置", section: "学习通账号配置")
        }
        .disabled(workspace.switchingAccount)
    }

    private struct AccountEditor: Identifiable {
        let id = UUID()
        let account: SavedStudyAccount?
    }
}

private struct StudyAccountEditor: View {
    let account: SavedStudyAccount?
    let onSave: (SavedStudyAccount, String) throws -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var username = ""
    @State private var password = ""
    @State private var remark = ""
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                TextField("手机号 / 学号", text: $username)
                    .textContentType(.username)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .disabled(account != nil)
                SecureField(account == nil ? "登录密码" : "登录密码（留空保留原密码）", text: $password)
                    .textContentType(.password)
                TextField("备注（可选）", text: $remark)
                if let error { Text(error).foregroundStyle(.red) }
            }
            .navigationTitle(account == nil ? "添加新账号" : "编辑账号")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存账号", action: save)
                        .disabled(username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                  || (account == nil && password.isEmpty))
                }
            }
            .onAppear {
                username = account?.username ?? ""
                remark = account?.remark ?? ""
            }
        }
    }

    private func save() {
        let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
        let edited = SavedStudyAccount(id: account?.id ?? UUID().uuidString, username: name, remark: remark)
        do { try onSave(edited, password) }
        catch let issue { error = issue.localizedDescription }
    }
}

private struct AIProviderSettings: View {
    let provider: AIProvider
    @State private var newKey = ""
    @State private var hasSavedKey = false
    @State private var model = ""
    @State private var models: [String] = []
    @State private var presets: AIModelPresets?
    @State private var message = ""
    @State private var checking = false
    @State private var connectionCheck: Task<Void, Never>?
    @State private var effort = "medium"

    var body: some View {
        Form {
            Section("API Key") {
                SecureField(hasSavedKey ? "已保存，可输入新密钥" : "填写 API Key", text: $newKey)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                Button("保存并检测连接") { connectionCheck = Task { await check() } }
                    .disabled(checking || (!hasSavedKey && newKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
                if hasSavedKey {
                    Button("移除 API Key", role: .destructive, action: removeKey).disabled(checking)
                }
                if checking { ProgressView() }
                if !message.isEmpty { Text(message).font(.footnote) }
            }
            if hasSavedKey && !models.isEmpty {
                Picker("模型", selection: Binding(get: { model }, set: selectModel)) {
                    ForEach(models, id: \.self) { Text($0).tag($0) }
                }
                .accessibilityIdentifier("ai-model-picker")
                .disabled(checking)
            }
            Picker("思考深度", selection: $effort) {
                Text("关闭").tag("none")
                Text("低").tag("low")
                Text("中").tag("medium")
                Text("高").tag("high")
                Text("最高").tag("max")
            }
            .onChange(of: effort) { _, value in UserDefaults.standard.set(value, forKey: provider.effortPreference) }
        }
        .navigationTitle(provider.title)
        .toolbarVisibility(.visible, for: .navigationBar)
        .navigationBarTitleDisplayMode(.inline)
        .onDisappear { connectionCheck?.cancel() }
        .task {
            effort = provider.savedEffort
            do {
                hasSavedKey = try !provider.readKey().isEmpty
                restoreModels()
                presets = try await StudyBackend.call(
                    StudyRequest(operation: "ai_model_presets", provider: provider.rawValue),
                    as: AIModelPresets.self
                )
                if !Task.isCancelled && !checking { restoreModels() }
            } catch {
                if !Task.isCancelled && models.isEmpty { message = error.localizedDescription }
            }
        }
    }

    private func restoreModels() {
        guard hasSavedKey else { return }
        let cached = provider.cachedModels
        models = cached.isEmpty ? (presets?.models ?? []) : cached
        let saved = provider.savedModel
        if !saved.isEmpty && !models.contains(saved) { models.insert(saved, at: 0) }
        if !saved.isEmpty {
            model = saved
        } else if let defaultModel = presets?.defaultModel, models.contains(defaultModel) {
            model = defaultModel
        } else {
            model = models.first ?? ""
        }
    }

    private func selectModel(_ id: String) {
        model = id
        provider.selectModel(id)
    }

    private func removeKey() {
        do {
            try provider.removeKey()
            hasSavedKey = false
            newKey = ""
            model = ""
            models = []
            message = ""
        } catch {
            message = error.localizedDescription
        }
    }

    @MainActor
    private func check() async {
        checking = true
        message = ""
        defer { checking = false }
        do {
            let replacement = newKey.trimmingCharacters(in: .whitespacesAndNewlines)
            if !replacement.isEmpty {
                try provider.saveKey(replacement)
                hasSavedKey = true
                newKey = ""
                restoreModels()
            }
            let key = try provider.readKey()
            let result = try await StudyBackend.call(
                StudyRequest(operation: "ai_status", provider: provider.rawValue, key: key, model: model),
                as: AIStatus.self
            )
            guard !Task.isCancelled else { return }
            message = result.message
            if result.connected {
                var seen = Set<String>()
                models = result.models.filter { !$0.isEmpty && seen.insert($0).inserted }
                provider.cacheModels(models)
                let saved = provider.savedModel
                if models.contains(saved) {
                    selectModel(saved)
                } else if models.contains(result.recommended_model) {
                    selectModel(result.recommended_model)
                } else if let first = models.first {
                    selectModel(first)
                } else {
                    restoreModels()
                }
            }
        } catch {
            if !Task.isCancelled { message = error.localizedDescription }
        }
    }
}
