import SwiftData
import SwiftUI

@Model
final class StudyTask {
    var title: String
    var createdAt: Date
    var isComplete: Bool

    init(title: String) {
        self.title = title
        createdAt = .now
        isComplete = false
    }
}

struct StudyPlanView: View {
    @Environment(\.modelContext) private var modelContext
    @Query(sort: \StudyTask.createdAt, order: .reverse) private var tasks: [StudyTask]
    @State private var editor: TaskEditor?
    @State private var showSaveError = false

    private var completedCount: Int { tasks.filter(\.isComplete).count }

    var body: some View {
        NavigationStack {
            Group {
                if tasks.isEmpty {
                    ContentUnavailableView {
                        Label("还没有学习任务", systemImage: "checklist")
                    } actions: {
                        Button("添加任务", action: addTask)
                            .buttonStyle(.borderedProminent)
                    }
                } else {
                    List {
                        Section {
                            ProgressView(value: Double(completedCount), total: Double(tasks.count)) {
                                Text("已完成 \(completedCount) / \(tasks.count)")
                            }
                        } header: {
                            Text("本机记录")
                        }

                        Section("任务") {
                            ForEach(tasks) { task in
                                HStack {
                                    Button {
                                        showSaveError = !save { task.isComplete.toggle() }
                                    } label: {
                                        Image(systemName: task.isComplete ? "checkmark.circle.fill" : "circle")
                                            .font(.title3)
                                            .foregroundStyle(task.isComplete ? Color.accentColor : .secondary)
                                            .frame(width: 32, height: 44)
                                    }
                                    .buttonStyle(.borderless)
                                    .accessibilityLabel(task.isComplete ? "标记为未完成" : "标记为已完成")
                                    .accessibilityHint(task.title)

                                    Text(task.title)
                                        .strikethrough(task.isComplete)
                                        .foregroundStyle(task.isComplete ? .secondary : .primary)
                                }
                                .swipeActions(edge: .leading) {
                                    Button {
                                        editor = TaskEditor(task: task)
                                    } label: {
                                        Label("编辑", systemImage: "pencil")
                                    }
                                }
                                .swipeActions {
                                    Button(role: .destructive) {
                                        showSaveError = !save { modelContext.delete(task) }
                                    } label: {
                                        Label("删除", systemImage: "trash")
                                    }
                                }
                            }
                        }
                    }
                }
            }
            .navigationTitle("学习计划")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(action: addTask) {
                        Label("添加任务", systemImage: "plus")
                    }
                }
            }
            .sheet(item: $editor) { entry in
                StudyTaskEditor(task: entry.task) { title in
                    save {
                        if let task = entry.task {
                            task.title = title
                        } else {
                            modelContext.insert(StudyTask(title: title))
                        }
                    }
                }
            }
            .alert("无法保存学习计划", isPresented: $showSaveError) {
                Button("好", role: .cancel) {}
            } message: {
                Text("刚才的修改未保存，请重试。")
            }
        }
    }

    private func addTask() {
        editor = TaskEditor(task: nil)
    }

    private func save(_ change: () -> Void) -> Bool {
        change()
        do {
            try modelContext.save()
            return true
        } catch {
            modelContext.rollback()
            return false
        }
    }
}

private struct TaskEditor: Identifiable {
    let id = UUID()
    let task: StudyTask?
}

private struct StudyTaskEditor: View {
    @Environment(\.dismiss) private var dismiss
    @FocusState private var isTitleFocused: Bool
    @State private var title: String
    @State private var showSaveError = false
    let task: StudyTask?
    let onSave: (String) -> Bool

    init(task: StudyTask?, onSave: @escaping (String) -> Bool) {
        self.task = task
        self.onSave = onSave
        _title = State(initialValue: task?.title ?? "")
    }

    private var trimmedTitle: String { title.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack {
            Form {
                TextField("任务名称", text: $title)
                    .focused($isTitleFocused)
                    .submitLabel(.done)
                    .onSubmit(save)
            }
            .navigationTitle(task == nil ? "添加任务" : "编辑任务")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存", action: save)
                        .disabled(trimmedTitle.isEmpty)
                }
            }
            .task { isTitleFocused = true }
            .alert("无法保存学习计划", isPresented: $showSaveError) {
                Button("好", role: .cancel) {}
            } message: {
                Text("任务名称已保留，请重试。")
            }
        }
    }

    private func save() {
        guard !trimmedTitle.isEmpty else { return }
        if onSave(trimmedTitle) {
            dismiss()
        } else {
            showSaveError = true
        }
    }
}
