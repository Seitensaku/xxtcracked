import ActivityKit
import AppIntents
import Foundation

struct StudyActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        let running: Bool
        let paused: Bool?
        let kind: String
        let mode: String
        let stage: String
        let title: String
        let subtitle: String
        let shortCriticalText: String
        let progress: Int
        let indeterminate: Bool
        let segmentIndex: Int
        let chapterTitle: String
        let completedTasks: Int
        let elapsedSec: Int
        let needsAttention: Bool
        let lastLog: String

        enum CodingKeys: String, CodingKey {
            case running, paused, kind, mode, stage, title, subtitle, progress, indeterminate
            case shortCriticalText = "short_critical_text"
            case segmentIndex = "segment_index"
            case chapterTitle = "chapter_title"
            case completedTasks = "completed_tasks"
            case elapsedSec = "elapsed_sec"
            case needsAttention = "needs_attention"
            case lastLog = "last_log"
        }

        var isActive: Bool {
            running || needsAttention || ["sign_success", "pending_submit", "submitted"].contains(stage)
        }

        var hasThreeSegments: Bool {
            ["preview", "scanning", "browsing", "capturing", "thinking", "filling", "submitting",
             "waiting_submit", "waiting_complete", "retry_submit", "pending_submit", "submitted"].contains(stage) ||
                (kind == "solve" && stage != "video")
        }

        func matchesPresentation(of other: Self) -> Bool {
            running == other.running && paused == other.paused && kind == other.kind && mode == other.mode &&
                stage == other.stage && title == other.title && subtitle == other.subtitle &&
                shortCriticalText == other.shortCriticalText && progress == other.progress &&
                indeterminate == other.indeterminate && segmentIndex == other.segmentIndex &&
                completedTasks == other.completedTasks && needsAttention == other.needsAttention
        }
    }
}

@MainActor
enum StudyLiveTaskControls {
    static var perform: (@MainActor (Bool) async -> Void)?
}

struct StudyLiveTaskIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "控制当前学习任务"

    @Parameter(title: "停止任务")
    var stop: Bool

    init() {}
    init(stop: Bool) { self.stop = stop }

    func perform() async throws -> some IntentResult {
        await StudyLiveTaskControls.perform?(stop)
        return .result()
    }
}
