import ActivityKit
import SwiftUI
import WidgetKit

@main
struct StudyActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: StudyActivityAttributes.self) { context in
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(context.state.title).font(.headline)
                    Spacer()
                    Text(context.state.shortCriticalText).font(.caption.weight(.semibold))
                        .foregroundStyle(context.state.tint)
                }
                StudyActivityDetails(state: context.state, stale: context.isStale)
            }
            .padding()
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Image(systemName: context.state.symbol).foregroundStyle(context.state.tint)
                        .accessibilityHidden(true)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Text(context.isStale ? "已过期" : context.state.shortCriticalText)
                        .font(.caption.weight(.semibold)).foregroundStyle(context.state.tint)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(context.state.title).font(.headline).lineLimit(1)
                        StudyActivityDetails(state: context.state, stale: context.isStale)
                    }
                }
            } compactLeading: {
                Image(systemName: context.state.symbol).foregroundStyle(context.state.tint)
                    .accessibilityLabel(context.state.title)
            } compactTrailing: {
                Text(context.isStale ? "已过期" : String(context.state.shortCriticalText.prefix(6)))
                    .font(.caption2.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.7)
            } minimal: {
                Image(systemName: context.state.symbol).foregroundStyle(context.state.tint)
                    .accessibilityLabel(context.state.shortCriticalText)
            }
            .keylineTint(context.state.tint)
        }
    }
}

private struct StudyActivityDetails: View {
    let state: StudyActivityAttributes.ContentState
    let stale: Bool

    var body: some View {
        Text(stale ? "状态可能已过期，打开 App 查看" : state.subtitle)
            .font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
        if state.indeterminate && !stale {
            ProgressView().tint(state.tint)
        } else if state.hasThreeSegments {
            GeometryReader { geometry in
                HStack(spacing: 2) {
                    ForEach(0..<3) { index in
                        let start = [0, 34, 67][index]
                        let length = index == 0 ? 34 : 33
                        let fraction = Double(min(length, max(0, state.progress - start))) / Double(length)
                        let width = max(0, geometry.size.width - 4) * Double(length) / 100
                        let color = [state.tint, .purple, .teal][index]
                        Capsule().fill(index <= state.segmentIndex ? color.opacity(0.25) : .secondary.opacity(0.3))
                            .overlay(alignment: .leading) {
                                Capsule()
                                    .fill(index <= state.segmentIndex ? color : .secondary)
                                    .frame(width: width * fraction)
                            }
                            .frame(width: width)
                    }
                }
            }
            .frame(height: 4)
            .accessibilityLabel("进度 \(state.progress)%")
        } else {
            ProgressView(value: Double(state.progress), total: 100).tint(state.tint)
        }
        if state.completedTasks > 0 || state.elapsedSec > 0 {
            Text([
                state.completedTasks > 0 ? "已完成 \(state.completedTasks) 项" : "",
                state.elapsedSec > 0 ? "已运行 \(elapsed)" : ""
            ].filter { !$0.isEmpty }.joined(separator: " · "))
            .font(.caption).foregroundStyle(.secondary)
        }
        if state.running && !stale {
            HStack {
                Button(intent: StudyLiveTaskIntent(stop: false)) {
                    Label(state.paused == true ? "继续任务" : "暂停任务",
                          systemImage: state.paused == true ? "play.fill" : "pause.fill")
                }
                Button(intent: StudyLiveTaskIntent(stop: true)) {
                    Label("停止任务", systemImage: "stop.fill")
                }
            }
            .font(.caption)
            .buttonStyle(.bordered)
        }
    }

    private var elapsed: String {
        let seconds = state.elapsedSec
        if seconds >= 3600 { return String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60) }
        return String(format: "%02d:%02d", seconds / 60, seconds % 60)
    }
}

private extension StudyActivityAttributes.ContentState {
    var tint: Color {
        if needsAttention { return .red }
        if stage == "pending_submit" { return .orange }
        if stage == "submitted" || mode == "sign" || mode == "chapter" { return .green }
        return mode == "exam" ? .blue : .purple
    }

    var symbol: String {
        if needsAttention { return "exclamationmark.triangle.fill" }
        if stage == "sign_success" || stage == "submitted" { return "checkmark.circle.fill" }
        if paused == true { return "pause.circle.fill" }
        return mode == "chapter" ? "book.fill" : "pencil.line"
    }
}
