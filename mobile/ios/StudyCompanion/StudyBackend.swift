import Foundation
import WebKit

struct StudyCookie: Encodable, Equatable, Sendable {
    let name: String
    let value: String
    let domain: String
    let path: String
    let secure: Bool
}

struct StudyRequest: Encodable, Sendable {
    let operation: String
    var cookies: [StudyCookie] = []
    var arguments: [String] = []
    var force = false
    var provider: String?
    var key: String?
    var model: String?
}

enum StudyBackend {
    static func call<Response: Decodable & Sendable>(
        _ request: StudyRequest,
        as type: Response.Type
    ) async throws -> Response {
        let response = try await callJSON(JSONEncoder().encode(request))
        return try JSONDecoder().decode(type, from: response)
    }

    static func callJSON(_ request: Data, browser: StudyBrowserHandler? = nil) async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                continuation.resume(with: Result {
                    var error: NSError?
                    guard let response = StudyPythonCallWithBrowser(String(decoding: request, as: UTF8.self),
                                                                    browser, &error) else {
                        throw error ?? StudyFailure(message: "Python 后端未返回结果。")
                    }
                    return Data(response.utf8)
                })
            }
        }
    }

    static func studyURL(_ raw: String?) -> URL? {
        guard let raw, var components = URLComponents(string: raw),
              let host = components.host, isStudyDomain(host),
              components.user == nil, components.password == nil else { return nil }
        if components.scheme?.lowercased() == "http" { components.scheme = "https" }
        return components.scheme?.lowercased() == "https" ? components.url : nil
    }

    static func isStudyDomain(_ host: String) -> Bool {
        let normalized = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
        return normalized == "chaoxing.com" || normalized.hasSuffix(".chaoxing.com")
    }
}

struct StudyFailure: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

struct StudyResult: Decodable, Sendable {
    let ok: Bool
    var loggedIn: Bool?
    var rateLimited: Bool?
    var error: String?
    var courses: [StudyCourse]?
    var homeworks: [StudyHomework]?
    var messages: [StudyMessage]?
    var lastValue: String?
    var webUrl: String?
    var tasks: [StudyActivity]?
    var chapters: [StudyChapter]?
    var exams: [StudyExam]?
    var extraLinks: [StudyPageLink]?
    var examListUrl: String?
    var workListUrl: String?
    var chapterListUrl: String?
    var completedTasks: Int?
    var unfinishedTasks: Int?
    var totalTasks: Int?
    var progressLoaded: Bool?
    var firstUnfinishedChapterUrl: String?
    var firstUnfinishedChapterTitle: String?
    var firstChapterUrl: String?

    func validated() throws -> Self {
        guard ok else {
            throw StudyFailure(message: error ?? "获取数据失败，请重试。")
        }
        return self
    }
}

struct StudyCourse: Codable, Sendable, Identifiable {
    let courseId: String
    let classId: String
    let cpi: String
    let name: String
    let teacher: String
    let school: String
    let className: String
    var description: String?
    let coverUrl: String
    let courseUrl: String
    var completedTasks: Int
    var unfinishedTasks: Int
    var totalTasks: Int
    var progressLoaded: Bool
    var firstUnfinishedChapterUrl: String?
    var firstUnfinishedChapterTitle: String?
    var firstChapterUrl: String?

    var id: String { "\(courseId)_\(classId)" }
    var descriptionLine: String {
        if let description, !description.isEmpty { return description }
        return [teacher, className, school].filter { !$0.isEmpty }.joined(separator: " · ")
    }
    var detailArguments: [String] { [courseId, classId, cpi, name, courseUrl] }
    var progressArguments: [String] { [courseId, classId, cpi, courseUrl] }
    var progressFraction: Double {
        totalTasks > 0 ? min(1, max(0, Double(completedTasks) / Double(totalTasks))) : 1
    }
    var progressRank: Int {
        guard progressLoaded else { return 1 }
        guard totalTasks > 0 else { return 3 }
        return unfinishedTasks > 0 ? 0 : 2
    }

    mutating func updateProgress(_ result: StudyResult) {
        completedTasks = result.completedTasks ?? completedTasks
        unfinishedTasks = result.unfinishedTasks ?? unfinishedTasks
        totalTasks = result.totalTasks ?? totalTasks
        progressLoaded = result.progressLoaded ?? true
        firstUnfinishedChapterUrl = result.firstUnfinishedChapterUrl ?? firstUnfinishedChapterUrl
        firstUnfinishedChapterTitle = result.firstUnfinishedChapterTitle ?? firstUnfinishedChapterTitle
        firstChapterUrl = result.firstChapterUrl ?? firstChapterUrl
    }
}

struct StudyHomework: Codable, Sendable, Identifiable {
    let id: String
    let title: String
    let courseName: String
    let statusGroup: Int
    let statusLabel: String
    let remainingText: String
    let score: String
    let url: String
}

struct StudyMessage: Codable, Sendable, Identifiable {
    let id: String
    let title: String
    let sender: String
    let courseName: String
    let courseId: String
    let classId: String
    let targetId: String
    let targetTitle: String
    let summary: String
    let content: String
    let timeText: String
    let unread: Bool
    let url: String
}

struct StudyActivity: Decodable, Sendable, Identifiable {
    let id: String
    let title: String
    let typeLabel: String
    let statusLabel: String
    let subtitle: String
    let timeText: String
    let url: String
    var ongoing: Bool?
}

struct StudyChapter: Decodable, Sendable, Identifiable {
    let chapterId: String
    let label: String
    let title: String
    let layer: Int
    let unfinishedCount: Int
    let completed: Bool
    let studyUrl: String
    var id: String { chapterId }
    var displayTitle: String { [label, title].filter { !$0.isEmpty }.joined(separator: " ") }
}

struct StudyExam: Decodable, Sendable, Identifiable {
    let id: String
    let title: String
    let statusLabel: String
    let timeText: String
    let score: String
    let mobileHint: Bool
    let url: String
}

struct StudyPageLink: Decodable, Sendable, Identifiable {
    let key: String
    let label: String
    let url: String
    var id: String { key }
}
