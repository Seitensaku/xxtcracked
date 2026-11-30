import ActivityKit
import OSLog
import SwiftUI
import UIKit

@MainActor
final class StudyLiveActivities: ObservableObject {
    static let shared = StudyLiveActivities()
    @Published private(set) var needsAttention = false

    private typealias State = StudyActivityAttributes.ContentState
    private let logger = Logger(subsystem: Bundle.main.bundleIdentifier ?? "StudyCompanion", category: "LiveActivity")
    private var activity: Activity<StudyActivityAttributes>?
    private var watcher: Task<Void, Never>?
    private var generation = 0
    private var lastSnapshotAt: Date?
    private var lastActivityUpdateAt: Date?
    private var backgroundTask = UIBackgroundTaskIdentifier.invalid
    private var solveTask: UUID?
    private var signRequests = 0

    func beginSolve(_ task: UUID, controls: @escaping @MainActor (Bool) async -> Void) {
        solveTask = task
        StudyLiveTaskControls.perform = controls
        updateBackgroundTime()
        watch()
    }

    func endSolve(_ task: UUID) {
        guard solveTask == task else { return }
        solveTask = nil
        StudyLiveTaskControls.perform = nil
        updateBackgroundTime()
        watch()
    }

    func beginSignRequest() {
        signRequests += 1
        updateBackgroundTime()
    }

    func endSignRequest() {
        signRequests -= 1
        updateBackgroundTime()
        watch()
    }

    func publishPage(_ url: URL) async {
        var address = URLComponents(url: url, resolvingAgainstBaseURL: false)
        address?.query = nil
        address?.fragment = nil
        guard let page = address?.string else { return }
        _ = try? await StudyBackend.call(StudyRequest(operation: "live_url", arguments: [page]),
                                         as: State?.self)
    }

    func resetAccount() async {
        generation += 1
        watcher?.cancel()
        watcher = nil
        let oldActivity = activity
        activity = nil
        lastSnapshotAt = nil
        lastActivityUpdateAt = nil
        needsAttention = false
        _ = try? await StudyBackend.call(StudyRequest(operation: "live_account"), as: State?.self)
        await oldActivity?.end(nil, dismissalPolicy: .immediate)
    }

    func clearPreviousActivities() async {
        for previous in Activity<StudyActivityAttributes>.activities where previous.id != activity?.id {
            await previous.end(nil, dismissalPolicy: .immediate)
        }
    }

    private func watch() {
        guard watcher == nil else { return }
        let version = generation
        watcher = Task { [weak self] in
            guard let self else { return }
            let quietDeadline = ContinuousClock.now + .seconds(4)
            defer { if generation == version { watcher = nil } }
            while !Task.isCancelled {
                let response = try? await StudyBackend.call(StudyRequest(operation: "live_status"), as: LiveState.self)
                guard !Task.isCancelled, generation == version else { return }
                if let response, let date = response.date, date != lastSnapshotAt {
                    if await display(response.value, at: date) { lastSnapshotAt = date }
                }
                if solveTask == nil && activity == nil && ContinuousClock.now > quietDeadline { return }
                try? await Task.sleep(for: .milliseconds(activity == nil ? 200 : 750))
            }
        }
    }

    private func display(_ state: State?, at date: Date) async -> Bool {
        needsAttention = state?.needsAttention ?? false
        guard let state, state.isActive else {
            let finished = activity
            activity = nil
            await finished?.end(nil, dismissalPolicy: .immediate)
            return true
        }
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return true }
        let staleDate = state.running ? date.addingTimeInterval(8) : nil
        let content = ActivityContent(state: state, staleDate: staleDate,
                                      relevanceScore: state.needsAttention ? 100 : 50)
        if let activity, activity.activityState != .dismissed && activity.activityState != .ended {
            // Leave enough time for WidgetKit to render the initial view between telemetry heartbeats.
            if let lastActivityUpdateAt, date.timeIntervalSince(lastActivityUpdateAt) < 4,
               state.matchesPresentation(of: activity.content.state) { return true }
            lastActivityUpdateAt = date
            await activity.update(content)
        } else {
            guard UIApplication.shared.applicationState == .active else { return false }
            do {
                activity = try Activity.request(attributes: StudyActivityAttributes(), content: content)
                lastActivityUpdateAt = date
            } catch {
                logger.error("Could not start Live Activity: \(error.localizedDescription, privacy: .public)")
            }
        }
        return true
    }

    private func updateBackgroundTime() {
        if solveTask != nil || signRequests > 0 {
            guard backgroundTask == .invalid else { return }
            backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "StudyActivity") { [weak self] in
                self?.endBackgroundTime()
            }
        } else {
            endBackgroundTime()
        }
    }

    private func endBackgroundTime() {
        guard backgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTask)
        backgroundTask = .invalid
    }

    private struct LiveState: Decodable, Sendable {
        let value: State?
        let date: Date?

        private enum CodingKeys: String, CodingKey { case ts }

        init(from decoder: any Decoder) throws {
            let container = try decoder.singleValueContainer()
            if container.decodeNil() {
                value = nil
                date = nil
            } else {
                value = try container.decode(State.self)
                let fields = try decoder.container(keyedBy: CodingKeys.self)
                date = Date(timeIntervalSince1970: try fields.decode(Double.self, forKey: .ts))
            }
        }
    }
}
