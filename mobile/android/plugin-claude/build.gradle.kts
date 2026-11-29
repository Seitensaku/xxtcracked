import java.io.File

plugins {
    id("com.android.application")
}

val mobileDir = rootProject.projectDir.parentFile
val fetchCliScript = mobileDir.resolve("scripts/fetch_linux_arm64_clis.py")
val pluginJniDir = file("src/main/jniLibs/arm64-v8a")

fun resolveHostPythonExe(): String {
    val isWin = System.getProperty("os.name").lowercase().contains("win")
    val pathEnv = System.getenv("PATH") ?: ""
    val pathDirs = pathEnv.split(File.pathSeparator).filter { it.isNotBlank() }.map { File(it) }
    val names = if (isWin) listOf("python.exe", "python3.exe", "py.exe") else listOf("python3", "python")
    for (dir in pathDirs) {
        for (name in names) {
            val cand = File(dir, name)
            if (cand.isFile && cand.canExecute()) return cand.absolutePath
        }
    }
    if (isWin) {
        val localApp = System.getenv("LOCALAPPDATA")
        if (!localApp.isNullOrBlank()) {
            val pyBase = File(localApp, "Programs/Python")
            val found = pyBase.listFiles()
                ?.filter { it.isDirectory && it.name.startsWith("Python3") }
                ?.sortedByDescending { it.name }
                ?.map { File(it, "python.exe") }
                ?.firstOrNull { it.isFile }
            if (found != null) return found.absolutePath
        }
    }
    return if (isWin) "python" else "python3"
}

val fetchPluginClaude by tasks.registering(Exec::class) {
    description = "Fetches ARM64 musl Claude Code + Alpine musl loader into plugin-claude."
    val jni = pluginJniDir
    onlyIf {
        !jni.resolve("libclaude.so").isFile || !jni.resolve("libmusl_ld.so").isFile
    }
    executable = resolveHostPythonExe()
    args(
        fetchCliScript.absolutePath,
        "--if-missing",
        "--out-jnilibs", jni.absolutePath,
        "--targets", "claude",
    )
}

android {
    namespace = "com.xxtcracked.neo.plugin.claude"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.xxtcracked.mobile.plugin.claude"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "1.0.0"

        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
            keepDebugSymbols += setOf(
                "**/libclaude.so",
                "**/libmusl_ld.so",
            )
        }
    }
}

tasks.named("preBuild") {
    dependsOn(fetchPluginClaude)
}

tasks.configureEach {
    if (name.startsWith("merge") && name.endsWith("JniLibFolders")) {
        dependsOn(fetchPluginClaude)
    }
}
