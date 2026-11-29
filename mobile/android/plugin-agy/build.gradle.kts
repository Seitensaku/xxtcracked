import java.io.File

plugins {
    id("com.android.application")
}

val mobileDir = rootProject.projectDir.parentFile
val fetchCliScript = mobileDir.resolve("scripts/fetch_linux_arm64_clis.py")
val pluginJniDir = file("src/main/jniLibs/arm64-v8a")
val pluginAssetsDir = file("src/main/assets")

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

val fetchPluginAgy by tasks.registering(Exec::class) {
    description = "Fetches VA39-patched Antigravity (agy) + Termux glibc into plugin-agy."
    val jni = pluginJniDir
    val assets = pluginAssetsDir
    onlyIf {
        !jni.resolve("libagy_va39.so").isFile ||
            !jni.resolve("libagy_ld.so").isFile ||
            !assets.resolve("glibc_soname_map.json").isFile
    }
    executable = resolveHostPythonExe()
    args(
        fetchCliScript.absolutePath,
        "--if-missing",
        "--out-jnilibs", jni.absolutePath,
        "--out-assets", assets.absolutePath,
        "--targets", "agy",
    )
}

android {
    namespace = "com.xxtcracked.neo.plugin.agy"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.xxtcracked.mobile.plugin.agy"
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
                "**/libagy_va39.so",
                "**/libagy_ld.so",
                "**/libagy.so",
                "**/libglibc_*.so",
            )
        }
    }
}

tasks.named("preBuild") {
    dependsOn(fetchPluginAgy)
}

tasks.configureEach {
    if ((name.startsWith("merge") && name.endsWith("JniLibFolders")) ||
        (name.startsWith("merge") && name.endsWith("Assets"))
    ) {
        dependsOn(fetchPluginAgy)
    }
}
