import SwiftData
import SwiftUI

@main
struct StudyCompanionApp: App {
    var body: some Scene {
        WindowGroup {
            StudyWorkspace()
        }
        .modelContainer(for: StudyTask.self)
    }
}

private struct StudyWorkspace: View {
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @StateObject private var browser = CourseBrowser()

    var body: some View {
        if horizontalSizeClass == .regular {
            HStack(spacing: 0) {
                StudyPlanView()
                    .frame(minWidth: 280, idealWidth: 320, maxWidth: 360)
                Divider()
                CourseBrowserView(browser: browser)
            }
        } else {
            TabView {
                CourseBrowserView(browser: browser)
                    .tabItem { Label("课程", systemImage: "book") }

                StudyPlanView()
                    .tabItem { Label("学习计划", systemImage: "checklist") }
            }
        }
    }
}
