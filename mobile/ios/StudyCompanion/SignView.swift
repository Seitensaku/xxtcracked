import SwiftUI
import PhotosUI
import Vision
import VisionKit
import MapKit
import CoreLocation
import AVFoundation

struct SignView: View {
    @ObservedObject var workspace: StudyWorkspaceModel
    let openLogin: () -> Void
    let open: (URL, String) -> Void
    @State private var activities: [SignActivity] = []
    @State private var locations: [SignLocation] = []
    @State private var history: [SignRecord] = []
    @State private var coursesCount: Int?
    @State private var loading = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if workspace.account == nil {
                        Button("登录学习通", systemImage: "person.crop.circle", action: openLogin)
                    } else {
                        Button("检测全部课程的签到", systemImage: "magnifyingglass") { Task { await detect() } }
                            .disabled(loading)
                    }
                    if loading { ProgressView("正在检测签到…") }
                    if let coursesCount {
                        LabeledContent("进行中", value: "\(activities.count) 项 · \(coursesCount) 门课程")
                    }
                    ForEach(activities) { activity in
                        NavigationLink {
                            SignActionView(activity: activity, locations: locations, workspace: workspace) {
                                if let index = activities.firstIndex(where: { $0.id == activity.id }) {
                                    activities[index].signed = true
                                }
                                await updateSettings()
                            } open: {
                                if let url = activity.url { open(url, activity.name) }
                            }
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(activity.name)
                                StudyMetadata(values: [activity.courseName, activity.signTypeLabel,
                                                       activity.signed ? "已签到" : ""])
                            }
                        }
                    }
                } header: {
                    ScrollPageSectionHeader(title: "签到", section: "签到检测")
                }
                Section("签到类型") {
                    NavigationLink {
                        List {
                            Section("支持的签到") {
                                LabeledContent("普通签到", value: "在活动详情中直接提交")
                                LabeledContent("二维码签到", value: "相机扫码或从相册识别签到二维码")
                                LabeledContent("位置签到", value: "使用当前位置、在地图选点或选择预设位置")
                                LabeledContent("手势签到", value: "在九宫格绘制手势，或上传照片由 AI 识别")
                                LabeledContent("签到码签到", value: "输入老师给出的 4–8 位数字，按活动要求选择位置")
                            }
                            Section("不支持扫脸／拍照") {
                                Text("学习通对扫脸与拍照签到启用了客户端加密与现场核验，请直接在官方「学习通 App」现场完成。")
                            }
                        }
                        .navigationTitle("签到类型")
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbarVisibility(.visible, for: .navigationBar)
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("支持普通、二维码、位置、手势、签到码")
                            Text("不支持扫脸／拍照 · 查看操作说明")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                Section("签到设置") {
                    NavigationLink {
                        SignLocationList(locations: $locations)
                    } label: {
                        LabeledContent("位置签到", value: "\(locations.count) 个预设位置")
                    }
                }
                Section("签到历史") {
                    if history.isEmpty {
                        Text("暂无签到历史记录").foregroundStyle(.secondary)
                    } else {
                        ForEach(historyGroups, id: \.key) { group in
                            NavigationLink {
                                List(group.value) { record in
                                    VStack(alignment: .leading) {
                                        Text(record.signTypeLabel)
                                        StudyMetadata(values: [record.signTime, record.className, record.locationName])
                                    }
                                }
                                .navigationTitle(group.value.first?.courseName ?? "签到历史")
                                .navigationBarTitleDisplayMode(.inline)
                                .toolbarVisibility(.visible, for: .navigationBar)
                            } label: {
                                LabeledContent(group.value.first?.courseName ?? "未知科目", value: "\(group.value.count) 次")
                            }
                        }
                    }
                }
            }
            .contentMargins(.top, 0, for: .scrollContent)
            .contentMargins(.bottom, 8, for: .scrollContent)
            .toolbar(.hidden, for: .navigationBar)
            .task(id: workspace.account) { await updateSettings() }
            .refreshable { await detect() }
            .alert("签到", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
                Button("好", role: .cancel) {}
            } message: { Text(error ?? "") }
        }
    }

    private var historyGroups: [(key: String, value: [SignRecord])] {
        Dictionary(grouping: history) { $0.courseId.isEmpty ? $0.courseName : $0.courseId }
            .sorted { ($0.value.first?.signTime ?? "") > ($1.value.first?.signTime ?? "") }
    }

    private func updateSettings() async {
        let profile = workspace.profileID
        do {
            let cookies = await workspace.browser.studyCookies()
            let result = try await SignBackend.call(.init(operation: "sign_settings", cookies: cookies))
            guard !Task.isCancelled, profile == workspace.profileID else { return }
            locations = result.locations ?? []
            history = result.history ?? []
        } catch { if !Task.isCancelled { self.error = error.localizedDescription } }
    }

    private func detect() async {
        guard !loading, workspace.account != nil else { return }
        loading = true
        defer { loading = false }
        do {
            let profile = workspace.profileID
            guard let cookies = await workspace.refreshSession(), workspace.profileID == profile else { return }
            let response = try await SignBackend.call(.init(operation: "sign_detect", cookies: cookies))
            guard workspace.profileID == profile else { return }
            activities = response.activities ?? []
            let signed = Set(history.map(\.activeId))
            for index in activities.indices where signed.contains(activities[index].id) {
                activities[index].signed = true
            }
            coursesCount = response.courses_count
        } catch { self.error = error.localizedDescription }
    }
}

private struct SignActivity: Codable, Identifiable, Sendable {
    let activeId: String
    let courseId: String
    let classId: String
    let name: String
    let courseName: String
    let className: String
    let signType: String
    let signTypeLabel: String
    let isFace: Bool
    let requireLocation: Bool
    let numberCount: Int
    let teacherLocation: TeacherLocation
    var signed: Bool
    var id: String { activeId }
    var needsLocation: Bool { signType == "location" || requireLocation }
    var supported: Bool { !isFace && ["general", "location", "gesture", "code", "qrcode"].contains(signType) }

    struct TeacherLocation: Codable, Sendable {
        let text: String
        let lat: String
        let lon: String

        var preset: SignLocation? {
            guard !lat.isEmpty && !lon.isEmpty else { return nil }
            return SignLocation(id: "teacher", remark: "老师指定位置", name: text, coords: "\(lat),\(lon)")
        }
    }

    var url: URL? {
        var link = URLComponents()
        link.scheme = "https"
        link.host = "mobilelearn.chaoxing.com"
        link.path = "/newsign/preSign"
        link.queryItems = [
            URLQueryItem(name: "courseId", value: courseId), URLQueryItem(name: "classId", value: classId),
            URLQueryItem(name: "activePrimaryId", value: activeId)
        ]
        return link.url
    }
}

private struct SignLocation: Codable, Identifiable, Sendable {
    var id = UUID().uuidString
    var remark = ""
    var name = ""
    var coords = ""
    var label: String { remark.isEmpty ? name : remark }
}

private struct SignRecord: Decodable, Identifiable, Sendable {
    let id: String
    let courseId: String
    let activeId: String
    let courseName: String
    let className: String
    let signTime: String
    let signTypeLabel: String
    let locationName: String
}

private enum SignBackend {
    struct Request: Encodable {
        let operation: String
        var cookies: [StudyCookie] = []
        var activity: SignActivity?
        var location: SignLocation?
        var input: String?
        var provider: String?
        var key: String?
        var model: String?
        var image: Data?
    }

    struct Response: Decodable {
        let ok: Bool
        var message: String?
        var locations: [SignLocation]?
        var history: [SignRecord]?
        var activities: [SignActivity]?
        var courses_count: Int?
        var gesture: String?
        var coords: String?
    }

    static func call(_ request: Request) async throws -> Response {
        let result = try await StudyBackend.callJSON(JSONEncoder().encode(request))
        let response = try JSONDecoder().decode(Response.self, from: result)
        guard response.ok else { throw StudyFailure(message: response.message ?? "签到操作失败。") }
        return response
    }
}

private struct SignActionView: View {
    let activity: SignActivity
    let locations: [SignLocation]
    @ObservedObject var workspace: StudyWorkspaceModel
    let onSuccess: () async -> Void
    let open: () -> Void
    @State private var input = ""
    @State private var location: SignLocation?
    @State private var drawing: [Int] = []
    @State private var photo: PhotosPickerItem?
    @State private var scanCamera = false
    @State private var chooseLocation = false
    @State private var working = false
    @State private var signed = false
    @State private var message: String?
    @Environment(\.openURL) private var openURL

    var body: some View {
        Form {
            Section {
                LabeledContent("课程", value: activity.courseName)
                LabeledContent("签到类型", value: activity.signTypeLabel)
            }
            if signed || activity.signed {
                Label("已签到", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
            } else if activity.supported {
                credentials
                if activity.needsLocation || ["qrcode", "gesture", "code"].contains(activity.signType) {
                    locationSection
                }
                Button("提交签到", systemImage: "checkmark") { Task { await submit() } }
                    .buttonStyle(.glassProminent)
                    .disabled(working || !canSubmit)
                if working { ProgressView() }
            } else {
                Text("请使用学习通 App 完成此项签到。").foregroundStyle(.secondary)
                Button("打开学习通 App", systemImage: "arrow.up.right.square") {
                    guard let url = URL(string: "chaoxing://") else { return }
                    openURL(url) { accepted in
                        if !accepted { message = "无法打开学习通 App，请确认已经安装。" }
                    }
                }
            }
            Button("打开官方签到页", systemImage: "safari", action: open)
        }
        .navigationTitle(activity.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbarVisibility(.visible, for: .navigationBar)
        .sheet(isPresented: $scanCamera) {
            QRScanner { result in
                scanCamera = false
                switch result {
                case let .success(text):
                    input = text
                    Task { await submit() }
                case let .failure(error): message = error.localizedDescription
                }
            }
            .ignoresSafeArea(edges: .bottom)
        }
        .sheet(isPresented: $chooseLocation) {
            SignLocationEditor(item: SignLocation(), title: "选择签到位置") { location = $0 }
        }
        .task(id: photo) {
            if let photo { await readPhoto(photo) }
        }
        .alert("签到", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) {
            Button("好", role: .cancel) {}
        } message: { Text(message ?? "") }
    }

    private var canSubmit: Bool {
        if activity.needsLocation && location == nil { return false }
        return !["qrcode", "gesture", "code"].contains(activity.signType) || !input.isEmpty
    }

    @ViewBuilder
    private var credentials: some View {
        switch activity.signType {
        case "code":
            Section("签到码") {
                TextField("输入签到码", text: $input).keyboardType(.numberPad)
                    .onChange(of: input) { _, value in
                        let digits = String(value.filter { $0.isASCII && $0.isNumber }.prefix(8))
                        if digits != value { input = digits }
                    }
            }
        case "gesture":
            Section("九宫格手势") {
                GesturePad(drawing: $drawing).onChange(of: drawing) { _, value in
                    input = value.map(String.init).joined()
                }
                if !input.isEmpty { LabeledContent("当前手势", value: input) }
                Button("清除手势", systemImage: "arrow.counterclockwise") {
                    drawing = []
                    input = ""
                }
                PhotosPicker(selection: $photo, matching: .images) {
                    Label("AI 识别手势并签到", systemImage: "photo")
                }
                .disabled(working)
            }
        case "qrcode":
            Section("二维码") {
                Button("相机扫码", systemImage: "qrcode.viewfinder") {
                    Task { await openScanner() }
                }
                .disabled(working)
                PhotosPicker(selection: $photo, matching: .images) {
                    Label("从照片扫码签到", systemImage: "photo")
                }
                .disabled(working)
                if !input.isEmpty { Label("已读取二维码", systemImage: "checkmark.circle") }
            }
        default: EmptyView()
        }
    }

    private var locationSection: some View {
        Section(activity.needsLocation ? "签到位置" : "签到位置（可选）") {
            if let location { LabeledContent("已选", value: location.name) }
            Menu("选择预设位置", systemImage: "mappin") {
                if let teacher = activity.teacherLocation.preset { Button("老师指定位置") { location = teacher } }
                ForEach(locations) { item in Button(item.label) { location = item } }
                if location != nil && !activity.needsLocation {
                    Button("清除选中的位置") { location = nil }
                }
            }
            .disabled(locations.isEmpty && activity.teacherLocation.preset == nil)
            Button("使用地图或当前位置", systemImage: "map") { chooseLocation = true }
        }
    }

    private func openScanner() async {
        guard DataScannerViewController.isSupported else {
            message = "当前设备不能使用扫码相机，请选择照片。"
            return
        }
        guard await AVCaptureDevice.requestAccess(for: .video), DataScannerViewController.isAvailable else {
            message = "相机不可用。请检查相机权限，或从照片选取二维码。"
            return
        }
        scanCamera = true
    }

    private func submit() async {
        guard !working, !signed, canSubmit else { return }
        working = true
        StudyLiveActivities.shared.beginSignRequest()
        defer {
            working = false
            StudyLiveActivities.shared.endSignRequest()
        }
        let profile = workspace.profileID
        do {
            guard let cookies = await workspace.refreshSession(), profile == workspace.profileID else { return }
            let result = try await SignBackend.call(.init(operation: "sign_submit", cookies: cookies,
                activity: activity, location: location, input: input))
            guard profile == workspace.profileID else { return }
            signed = true
            message = result.message ?? "签到成功。"
            await onSuccess()
        } catch { message = error.localizedDescription }
    }

    private func readPhoto(_ item: PhotosPickerItem) async {
        working = true
        defer {
            working = false
            if photo == item { photo = nil }
        }
        do {
            guard let data = try await item.loadTransferable(type: Data.self) else {
                throw StudyFailure(message: "无法读取所选照片。")
            }
            if activity.signType == "qrcode" {
                input = try await SignImage.qrCode(data)
            } else {
                let provider = AIProvider.active
                let jpeg = try SignImage.jpeg(data)
                let result = try await SignBackend.call(.init(operation: "sign_gesture", provider: provider.rawValue,
                                                               key: try provider.readKey(), model: provider.savedModel,
                                                               image: jpeg))
                input = result.gesture ?? ""
            }
            try Task.checkCancellation()
            working = false
            await submit()
        } catch { message = error.localizedDescription }
    }
}

private struct GesturePad: View {
    @Binding var drawing: [Int]
    @GestureState private var dragging = false
    @State private var lastPoint: CGPoint?

    var body: some View {
        GeometryReader { region in
            let size = region.size
            Canvas { context, _ in
                var path = Path()
                for (index, value) in drawing.enumerated() {
                    let point = center(value, size)
                    if index == 0 { path.move(to: point) } else { path.addLine(to: point) }
                }
                if let lastPoint, dragging && !drawing.isEmpty { path.addLine(to: lastPoint) }
                context.stroke(path, with: .color(.accentColor), style: StrokeStyle(lineWidth: 4, lineCap: .round))
                for value in 1...9 {
                    let center = center(value, size)
                    context.fill(Path(ellipseIn: CGRect(x: center.x - 9, y: center.y - 9, width: 18, height: 18)),
                                 with: .color(drawing.contains(value) ? .accentColor : .secondary))
                }
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0).updating($dragging) { _, value, _ in value = true }
                .onChanged { event in
                    if lastPoint == nil { drawing = [] }
                    lastPoint = event.location
                    if let value = (1...9).first(where: {
                        let point = center($0, size)
                        return hypot(point.x - event.location.x, point.y - event.location.y) <= 26
                    }), !drawing.contains(value) { drawing.append(value) }
                }
                .onEnded { _ in lastPoint = nil })
        }
        .frame(height: 210)
        .accessibilityLabel("在九宫格上绘制签到手势")
        .accessibilityValue(drawing.map(String.init).joined())
    }

    private func center(_ value: Int, _ size: CGSize) -> CGPoint {
        CGPoint(x: (CGFloat((value - 1) % 3) + 0.5) * size.width / 3,
                y: (CGFloat((value - 1) / 3) + 0.5) * size.height / 3)
    }
}

private enum SignImage {
    static func qrCode(_ data: Data) async throws -> String {
        try await Task.detached(priority: .userInitiated) {
            let request = VNDetectBarcodesRequest()
            request.symbologies = [.qr]
            try VNImageRequestHandler(data: data).perform([request])
            guard let value = request.results?.compactMap(\.payloadStringValue).first(where: {
                URLComponents(string: $0)?.queryItems?.contains { $0.name == "enc" } == true
            }) else { throw StudyFailure(message: "照片里没有可用的签到二维码。") }
            return value
        }.value
    }

    static func jpeg(_ data: Data) throws -> Data {
        guard let image = UIImage(data: data), image.size.width > 0, image.size.height > 0 else {
            throw StudyFailure(message: "无法解码所选图片。")
        }
        let ratio = min(1, 1400 / max(image.size.width, image.size.height))
        let size = CGSize(width: image.size.width * ratio, height: image.size.height * ratio)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        return UIGraphicsImageRenderer(size: size, format: format)
            .jpegData(withCompressionQuality: 0.85) { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
    }
}

private struct QRScanner: UIViewControllerRepresentable {
    let onResult: (Result<String, Error>) -> Void
    func makeCoordinator() -> Coordinator { Coordinator(onResult) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])],
                                                qualityLevel: .balanced, isHighlightingEnabled: true)
        scanner.delegate = context.coordinator
        Task { @MainActor in
            do { try scanner.startScanning() }
            catch { onResult(.failure(error)) }
        }
        return scanner
    }

    func updateUIViewController(_ controller: DataScannerViewController, context: Context) {}
    static func dismantleUIViewController(_ controller: DataScannerViewController, coordinator: Coordinator) {
        controller.stopScanning()
    }

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let onResult: (Result<String, Error>) -> Void
        init(_ onResult: @escaping (Result<String, Error>) -> Void) { self.onResult = onResult }
        func dataScanner(_ scanner: DataScannerViewController, didAdd addedItems: [RecognizedItem],
                         allItems: [RecognizedItem]) {
            for case let .barcode(code) in addedItems {
                if let value = code.payloadStringValue,
                   URLComponents(string: value)?.queryItems?.contains(where: { $0.name == "enc" }) == true {
                    scanner.stopScanning()
                    onResult(.success(value))
                    break
                }
            }
        }
    }
}

private struct SignLocationList: View {
    @Binding var locations: [SignLocation]
    @State private var editing: SignLocation?
    @State private var error: String?

    var body: some View {
        List {
            if locations.isEmpty {
                Text("暂无预设位置").foregroundStyle(.secondary)
            }
            ForEach(locations) { item in
                Button { editing = item } label: {
                    VStack(alignment: .leading) {
                        Text(item.label)
                        StudyMetadata(values: [item.remark == item.name ? "" : item.name, item.coords])
                    }
                }
                .swipeActions(allowsFullSwipe: false) {
                    Button("删除", systemImage: "trash", role: .destructive) {
                        Task {
                            do {
                                let result = try await SignBackend.call(.init(operation: "sign_location_delete",
                                                                             location: item))
                                locations = result.locations ?? []
                            } catch { self.error = error.localizedDescription }
                        }
                    }
                }
            }
        }
        .navigationTitle("预设位置")
        .navigationBarTitleDisplayMode(.inline)
        .toolbarVisibility(.visible, for: .navigationBar)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button("添加位置", systemImage: "plus") { editing = SignLocation() }
            }
        }
        .sheet(item: $editing) { item in
            SignLocationEditor(item: item, title: locations.contains { $0.id == item.id } ? "编辑位置" : "添加位置") { item in
                let result = try await SignBackend.call(.init(operation: "sign_location_save", location: item))
                locations = result.locations ?? []
            }
        }
        .alert("预设位置", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
            Button("好", role: .cancel) {}
        } message: { Text(error ?? "") }
    }
}

private struct SignLocationEditor: View {
    @State var item: SignLocation
    let title: String
    let onSave: (SignLocation) async throws -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var map = false
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("位置备注（可选）", text: $item.remark)
                    TextField("位置名称", text: $item.name)
                    TextField("纬度,经度", text: $item.coords)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Button("地图选点", systemImage: "map") { map = true }
                } footer: {
                    Text("位置名称会随签到发送。位置备注仅保存在本机。")
                }
                if let error { Text(error).foregroundStyle(.red) }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成", systemImage: "checkmark") {
                        Task { await save() }
                    }
                    .disabled(saving || item.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                              || !item.coords.contains(","))
                }
            }
            .sheet(isPresented: $map) {
                SignMapPicker { name, coords in
                    item.name = name
                    item.coords = coords
                }
            }
        }
    }

    private func save() async {
        saving = true
        defer { saving = false }
        do {
            try await onSave(item)
            dismiss()
        } catch { self.error = error.localizedDescription }
    }
}

private struct SignMapPicker: View {
    let onSelect: (String, String) -> Void
    @Environment(\.dismiss) private var dismiss
    @StateObject private var location = SignCurrentLocation()
    @State private var center: CLLocation?
    @State private var selected: CLLocation?
    @State private var name = ""
    @State private var address = ""
    @State private var signCoordinates: String?
    @State private var locating = false
    @State private var query = ""
    @State private var results: [MKMapItem] = []
    @State private var error: String?

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                SignPointMap(center: center, selected: selected) { coordinate in
                    select(coordinate)
                }
                if !results.isEmpty {
                    List(Array(results.enumerated()), id: \.offset) { _, item in
                        Button {
                            select(item.location.coordinate, recenter: true, suggestedName: item.name ?? "")
                            results = []
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(item.name ?? "位置")
                                if let address = item.address?.fullAddress {
                                    Text(address).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                    .frame(maxHeight: 220)
                }
                if selected != nil {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(locating ? "正在解析中文地址…" : (name.isEmpty ? "未能获取中文地址" : name))
                            .font(.headline)
                        if !address.isEmpty && address != name { Text(address).font(.subheadline) }
                        if let signCoordinates {
                            Text("BD-09：\(signCoordinates)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding()
                }
            }
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "搜索地点")
            .onSubmit(of: .search) { Task { await search() } }
            .navigationTitle("地图选点")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItemGroup(placement: .primaryAction) {
                    Button("当前位置", systemImage: "location") { location.request() }
                    Button("使用位置", systemImage: "checkmark", action: confirm)
                        .disabled(signCoordinates == nil || locating)
                }
            }
            .onChange(of: location.coordinate) { _, value in
                if let value { select(value.coordinate, recenter: true) }
            }
            .onChange(of: location.error) { _, value in
                if let value { error = value }
            }
            .alert("地图选点", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
                Button("好", role: .cancel) {}
            } message: { Text(error ?? "") }
            .task(id: selected) { await resolveAddress() }
        }
    }

    private func select(_ coordinate: CLLocationCoordinate2D, recenter: Bool = false, suggestedName: String = "") {
        guard CLLocationCoordinate2DIsValid(coordinate) else { return }
        let point = CLLocation(latitude: coordinate.latitude, longitude: coordinate.longitude)
        if recenter { center = point }
        guard point != selected else { return }
        name = suggestedName
        address = ""
        signCoordinates = nil
        locating = true
        selected = point
    }

    private func resolveAddress() async {
        guard let point = selected else { return }
        defer { if selected == point && !Task.isCancelled { locating = false } }
        do { try await Task.sleep(for: .milliseconds(250)) } catch { return }
        let coords = "\(point.coordinate.latitude),\(point.coordinate.longitude)"
        async let converted = SignBackend.call(.init(operation: "sign_map_coordinates", input: coords))
        do {
            if let request = MKReverseGeocodingRequest(location: point) {
                request.preferredLocale = Locale(identifier: "zh_CN")
                if let item = try await request.mapItems.first, !Task.isCancelled, selected == point {
                    address = item.address?.fullAddress ?? ""
                    if name.isEmpty { name = item.name ?? address }
                }
            }
        } catch {
            // The editor still accepts the coordinate and a manually supplied name.
        }
        let result = try? await converted
        guard !Task.isCancelled, selected == point else { return }
        signCoordinates = result?.coords
        if signCoordinates == nil { error = "无法转换签到坐标，请重新选点。" }
    }

    private func search() async {
        guard !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { results = []; return }
        do {
            let request = MKLocalSearch.Request()
            request.naturalLanguageQuery = query
            results = try await MKLocalSearch(request: request).start().mapItems
            if results.isEmpty { error = "未找到匹配地点。" }
        } catch { self.error = error.localizedDescription }
    }

    private func confirm() {
        guard let signCoordinates, !locating else { return }
        let place = name.isEmpty || address.contains(name) ? address : [name, address].filter { !$0.isEmpty }.joined(separator: " · ")
        onSelect(place, signCoordinates)
        dismiss()
    }
}

private struct SignPointMap: UIViewRepresentable {
    let center: CLLocation?
    let selected: CLLocation?
    let pick: (CLLocationCoordinate2D) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(pick: pick) }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        map.delegate = context.coordinator
        map.accessibilityLabel = "签到选点地图"
        map.setRegion(MKCoordinateRegion(center: CLLocationCoordinate2D(latitude: 35, longitude: 105),
                                         span: MKCoordinateSpan(latitudeDelta: 35, longitudeDelta: 35)), animated: false)
        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.tap(_:)))
        tap.delegate = context.coordinator
        map.addGestureRecognizer(tap)
        return map
    }

    func updateUIView(_ map: MKMapView, context: Context) {
        let coordinator = context.coordinator
        coordinator.pick = pick
        if let center, center !== coordinator.center {
            coordinator.center = center
            map.setRegion(MKCoordinateRegion(center: center.coordinate, latitudinalMeters: 850,
                                             longitudinalMeters: 850), animated: true)
        }
        if let selected {
            coordinator.pin.coordinate = selected.coordinate
            if map.annotations.isEmpty { map.addAnnotation(coordinator.pin) }
        }
    }

    final class Coordinator: NSObject, MKMapViewDelegate, UIGestureRecognizerDelegate {
        var center: CLLocation?
        let pin = MKPointAnnotation()
        var pick: (CLLocationCoordinate2D) -> Void

        init(pick: @escaping (CLLocationCoordinate2D) -> Void) { self.pick = pick }

        @objc func tap(_ gesture: UITapGestureRecognizer) {
            guard let map = gesture.view as? MKMapView else { return }
            pick(map.convert(gesture.location(in: map), toCoordinateFrom: map))
        }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            var view = touch.view
            while let current = view {
                if current is MKAnnotationView || current is UIControl { return false }
                view = current.superview
            }
            return true
        }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

        func mapView(_ mapView: MKMapView, viewFor annotation: any MKAnnotation) -> MKAnnotationView? {
            guard annotation === pin else { return nil }
            let marker = MKMarkerAnnotationView(annotation: annotation, reuseIdentifier: "sign-point")
            marker.isDraggable = true
            return marker
        }

        func mapView(_ mapView: MKMapView, annotationView view: MKAnnotationView,
                     didChange newState: MKAnnotationView.DragState, fromOldState oldState: MKAnnotationView.DragState) {
            if newState == .ending { pick(pin.coordinate) }
            if newState == .ending || newState == .canceling { view.dragState = .none }
        }
    }
}

@MainActor
private final class SignCurrentLocation: NSObject, @preconcurrency CLLocationManagerDelegate, ObservableObject {
    @Published private(set) var coordinate: CLLocation?
    @Published private(set) var error: String?
    private let manager = CLLocationManager()
    private var requested = false

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyBest
    }

    func request() {
        error = nil
        coordinate = nil
        switch manager.authorizationStatus {
        case .notDetermined:
            requested = true
            manager.requestWhenInUseAuthorization()
        case .authorizedWhenInUse, .authorizedAlways: manager.requestLocation()
        default: error = "请在系统设置中允许超星助手访问位置。"
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard requested, manager.authorizationStatus != .notDetermined else { return }
        requested = false
        if [.authorizedWhenInUse, .authorizedAlways].contains(manager.authorizationStatus) {
            manager.requestLocation()
        } else {
            error = "请在系统设置中允许超星助手访问位置。"
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        coordinate = locations.last
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        self.error = "无法获取当前位置，请重试或在地图上选点。"
    }
}
