import java.io.File
import java.security.MessageDigest
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// ==================== Monorepo Single-Source-of-Truth Auto-Sync ====================
// Root workspace (e.g. D:\project\xuexitong_cracked) holds the sole authoritative core/ and web/ trees.
// Every Android build automatically mirrors them without duplicating source files in Git.
val repoRootDir = rootProject.projectDir.parentFile.parentFile
val mobileDir = rootProject.projectDir.parentFile
val generatedNeoAssetsDir = layout.buildDirectory.get().dir("generated/neo_assets").asFile
val generatedMobilePyDir = layout.buildDirectory.get().dir("generated/mobile_python").asFile

val syncSharedNeoPayload by tasks.registering(Sync::class) {
    description = "Syncs shared root core/ and web/ into Android assets for zero-drift dual-platform updates."
    into(generatedNeoAssetsDir.resolve("neo_payload"))
    from(repoRootDir.resolve("core")) {
        into("core")
        exclude("**/__pycache__/**", "**/*.pyc", "**/*.pyo")
    }
    from(repoRootDir.resolve("web")) {
        into("web")
    }
    doLast {
        // Write deterministic SHA-256 fingerprint so AssetRuntimeSyncer updates filesDir only when core/web changed
        val payloadDir = generatedNeoAssetsDir.resolve("neo_payload")
        val digest = MessageDigest.getInstance("SHA-256")
        val fileList = mutableListOf<String>()
        payloadDir.walkTopDown()
            .filter { it.isFile && it.name != "bundle_manifest.txt" && it.name != "bundle_hash.txt" }
            .sortedBy { it.relativeTo(payloadDir).invariantSeparatorsPath }
            .forEach { file ->
                val rel = file.relativeTo(payloadDir).invariantSeparatorsPath
                fileList.add(rel)
                digest.update(rel.toByteArray(Charsets.UTF_8))
                digest.update(file.readBytes())
            }
        val hashHex = digest.digest().joinToString("") { "%02x".format(it) }
        payloadDir.resolve("bundle_hash.txt").writeText(hashHex, Charsets.UTF_8)
        payloadDir.resolve("bundle_manifest.txt").writeText(fileList.joinToString("\n"), Charsets.UTF_8)
    }
}

val syncMobilePythonBridge by tasks.registering(Sync::class) {
    description = "Syncs mobile Python adapters & on-device CLI plugin builder into Chaquopy Python sources."
    into(generatedMobilePyDir)
    from(mobileDir) {
        include("android_bridge.py", "android_cli_arm64.py", "android_study_data.py", "android_plugin_builder.py")
    }
    from(mobileDir.resolve("scripts")) {
        include("fetch_linux_arm64_clis.py")
    }
}

val pluginTemplatesWorkDir = layout.buildDirectory.get().dir("generated/plugin_templates_work").asFile
val persistentPluginKeystore = file("plugin_signer.p12")

val generatePluginTemplates by tasks.registering {
    description = "Generates 3 tiny (~2.5 KB) headless plugin template APKs via aapt2 + consistent PKCS#12 signing key for on-device plugin assembly."
    val outDir = generatedNeoAssetsDir.resolve("plugin_templates")
    val workDir = pluginTemplatesWorkDir
    val ksFile = persistentPluginKeystore
    val localPropsFile = rootProject.file("local.properties")
    val compileSdkVal = 37

    doLast {
        val isWin = System.getProperty("os.name").lowercase().contains("win")
        val sdkDirFromLocalProps = if (localPropsFile.isFile) {
            Properties().apply {
                localPropsFile.inputStream().use { load(it) }
            }.getProperty("sdk.dir")?.trim()?.takeIf { it.isNotEmpty() }?.let { File(it) }
        } else {
            null
        }
        val sdkDir = listOfNotNull(
            sdkDirFromLocalProps,
            System.getenv("ANDROID_HOME")?.trim()?.takeIf { it.isNotEmpty() }?.let { File(it) },
            System.getenv("ANDROID_SDK_ROOT")?.trim()?.takeIf { it.isNotEmpty() }?.let { File(it) },
            if (isWin) System.getenv("LOCALAPPDATA")?.let { File(it, "Android/Sdk") } else null,
        ).firstOrNull { it.isDirectory }
            ?: error("Could not locate Android SDK directory (checked local.properties, ANDROID_HOME, ANDROID_SDK_ROOT)")

        val buildToolsRoot = sdkDir.resolve("build-tools")
        val aapt2Name = if (isWin) "aapt2.exe" else "aapt2"
        val aapt2Bin = buildToolsRoot.listFiles()
            ?.filter { it.isDirectory }
            ?.sortedByDescending { it.name }
            ?.map { it.resolve(aapt2Name) }
            ?.firstOrNull { it.isFile }
            ?: error("Could not locate $aapt2Name under ${buildToolsRoot.absolutePath}")

        val androidJar = sdkDir.resolve("platforms/android-$compileSdkVal/android.jar").takeIf { it.isFile }
            ?: sdkDir.resolve("platforms").listFiles()
                ?.filter { it.isDirectory }
                ?.sortedByDescending { it.name }
                ?.map { it.resolve("android.jar") }
                ?.firstOrNull { it.isFile }
            ?: error("Could not locate android.jar under ${sdkDir.resolve("platforms").absolutePath}")

        fun runChecked(cmd: List<String>, label: String) {
            val proc = ProcessBuilder(cmd).redirectErrorStream(true).start()
            val out = proc.inputStream.bufferedReader(Charsets.UTF_8).readText()
            val rc = proc.waitFor()
            if (rc != 0) {
                error("$label failed (rc=$rc):\n$out")
            }
        }

        outDir.mkdirs()
        workDir.mkdirs()

        val templates = listOf(
            Triple("agy", "com.xxtcracked.mobile.plugin.agy", "超星助手插件 - Antigravity"),
            Triple("claude", "com.xxtcracked.mobile.plugin.claude", "超星助手插件 - Claude Code"),
            Triple("codex", "com.xxtcracked.mobile.plugin.codex", "超星助手插件 - Codex"),
        )

        for ((target, pkg, label) in templates) {
            val outApk = outDir.resolve("plugin_template_$target.apk")
            if (outApk.isFile && outApk.length() > 512L) continue
            val manifestFile = workDir.resolve("AndroidManifest_$target.xml")
            manifestFile.writeText(
                """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="$pkg"
    android:versionCode="1"
    android:versionName="1.0.0">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="$compileSdkVal" />
    <application
        android:allowBackup="false"
        android:extractNativeLibs="true"
        android:hasCode="false"
        android:label="$label" />
</manifest>
""",
                Charsets.UTF_8,
            )
            runChecked(
                listOf(
                    aapt2Bin.absolutePath,
                    "link",
                    "-I", androidJar.absolutePath,
                    "--manifest", manifestFile.absolutePath,
                    "-o", outApk.absolutePath,
                    "--min-sdk-version", "26",
                    "--target-sdk-version", compileSdkVal.toString(),
                ),
                "aapt2 link plugin_template_$target.apk",
            )
        }

        // Generate a single deterministic PKCS#12 RSA-2048 keystore once so all distributed builds sign
        // plugin APKs with the same certificate (enabling seamless in-place plugin upgrades).
        if (!ksFile.isFile || ksFile.length() < 512L) {
            val keytoolName = if (isWin) "keytool.exe" else "keytool"
            val javaHome = File(System.getProperty("java.home"))
            val keytoolBin = listOf(
                javaHome.resolve("bin/$keytoolName"),
                javaHome.parentFile?.resolve("bin/$keytoolName"),
            ).firstOrNull { it != null && it.isFile }
                ?: File(keytoolName)
            runChecked(
                listOf(
                    keytoolBin.absolutePath,
                    "-genkeypair",
                    "-keystore", ksFile.absolutePath,
                    "-storetype", "PKCS12",
                    "-alias", "neoplugin",
                    "-keyalg", "RSA",
                    "-keysize", "2048",
                    "-sigalg", "SHA256withRSA",
                    "-validity", "10000",
                    "-storepass", "neoPlugin2026",
                    "-keypass", "neoPlugin2026",
                    "-dname", "CN=xxtcracked Plugin, OU=Mobile, O=xxtcracked, C=CN",
                ),
                "keytool generate plugin_signer.p12",
            )
        }
        ksFile.copyTo(outDir.resolve("plugin_signer.p12"), overwrite = true)
    }
}

// ==================== Slim Main APK (Plugin Mode Default) ====================
// By default, the main APK stays slim (~25-35 MB) and loads ARM64 CLIs from standalone plugin APKs
// (:plugin-agy / :plugin-claude / :plugin-codex) installed on demand via Android PackageInstaller.
// Pass -PbundleAgy=true (and optional -PbundleCliTargets=agy,claude,codex) to build an all-in-one APK.
val shouldBundleAgyCli = (findProperty("bundleAgy")?.toString()?.toBooleanStrictOrNull()) ?: false
val pluginBaseUrlProp = (findProperty("pluginBaseUrl")?.toString() ?: "").trim().trimEnd('/')
val bundleCliTargets = (findProperty("bundleCliTargets")?.toString() ?: "agy,claude,codex")
    .split(",", " ")
    .map { it.trim().lowercase() }
    .filter { it in setOf("agy", "claude", "codex") }
    .ifEmpty { listOf("agy", "claude", "codex") }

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

val agyBundledBin = file("src/main/jniLibs/arm64-v8a/libagy_va39.so")
val agyBundledLd = file("src/main/jniLibs/arm64-v8a/libagy_ld.so")
val agySonameMap = file("src/main/assets/glibc_soname_map.json")
val claudeBundledBin = file("src/main/jniLibs/arm64-v8a/libclaude.so")
val muslBundledLd = file("src/main/jniLibs/arm64-v8a/libmusl_ld.so")
val codexBundledBin = file("src/main/jniLibs/arm64-v8a/libcodex.so")
val fetchCliScript = mobileDir.resolve("scripts/fetch_linux_arm64_clis.py")

val bundleAndroidAgyCli by tasks.registering(Exec::class) {
    description = "Auto-fetches VA39-patched Antigravity (agy) + Android Termux glibc into jniLibs/arm64-v8a/."
    val targets = bundleCliTargets
    val enabledFlag = shouldBundleAgyCli
    val agyBin = agyBundledBin
    val agyLd = agyBundledLd
    val sonameMap = agySonameMap
    val claudeBin = claudeBundledBin
    val muslLd = muslBundledLd
    val codexBin = codexBundledBin
    onlyIf {
        if (!enabledFlag) return@onlyIf false
        val needAgy = "agy" in targets && (!agyBin.isFile || !agyLd.isFile || !sonameMap.isFile)
        val needClaude = "claude" in targets && (!claudeBin.isFile || !muslLd.isFile)
        val needCodex = "codex" in targets && !codexBin.isFile
        needAgy || needClaude || needCodex
    }
    executable = resolveHostPythonExe()
    args(listOf(fetchCliScript.absolutePath, "--if-missing", "--targets") + targets)
}

android {
    namespace = "com.xxtcracked.neo"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.xxtcracked.mobile"
        minSdk = 26
        targetSdk = 36
        versionCode = 218
        versionName = "2.1.8"

        val escapedPluginBaseUrl = pluginBaseUrlProp.replace("\\", "\\\\").replace("\"", "\\\"")
        buildConfigField("String", "PLUGIN_BASE_URL", "\"$escapedPluginBaseUrl\"")

        ndk {
            // Chaquopy 17 + Python 3.12+ targets 64-bit ABIs (including 16 KB page-size Android 15-17 devices)
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    sourceSets {
        getByName("main") {
            assets.srcDir(generatedNeoAssetsDir)
        }
    }

    packaging {
        jniLibs {
            // Required so optional Linux ARM64 CLIs placed in jniLibs/arm64-v8a/lib*.so
            // are extracted to nativeLibraryDir and permitted to execute under Android 10-17 W^X SELinux rules.
            useLegacyPackaging = true
            // When plugin mode is active (default), exclude any previously cached CLI .so files from the main APK
            // so the main APK stays slim while plugin APKs (:plugin-agy / :plugin-claude / :plugin-codex) carry them.
            if (!shouldBundleAgyCli) {
                excludes += setOf(
                    "**/libagy_va39.so",
                    "**/libagy_ld.so",
                    "**/libagy.so",
                    "**/libglibc_*.so",
                    "**/libmusl_ld.so",
                    "**/libclaude.so",
                    "**/libcodex.so",
                )
            }
            // Never strip bundled Go/Rust/glibc/musl CLI ELF binaries (stripping breaks Go runtime & ld-linux)
            keepDebugSymbols += setOf(
                "**/libagy_va39.so",
                "**/libagy_ld.so",
                "**/libagy.so",
                "**/libglibc_*.so",
                "**/libmusl_ld.so",
                "**/libclaude.so",
                "**/libcodex.so",
            )
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
    }
    sourceSets {
        getByName("main") {
            srcDir(generatedMobilePyDir)
        }
    }
}

tasks.named("preBuild") {
    dependsOn(syncSharedNeoPayload, syncMobilePythonBridge, bundleAndroidAgyCli, generatePluginTemplates)
}

tasks.configureEach {
    if (name.startsWith("merge") && name.endsWith("Assets")) {
        dependsOn(syncSharedNeoPayload, bundleAndroidAgyCli, generatePluginTemplates)
    }
    if (name.startsWith("merge") && name.endsWith("JniLibFolders")) {
        dependsOn(bundleAndroidAgyCli)
    }
    if (name.contains("Python", ignoreCase = true) && name != "syncMobilePythonBridge") {
        dependsOn(syncMobilePythonBridge)
    }
}

dependencies {
    // Google official pure-Java APK Signature Scheme v2/v3 signer for on-device plugin APK assembly (~400 KB)
    implementation("com.android.tools.build:apksig:9.1.1")

    // Jetpack Compose BOM + Material 3 Expressive (Android 17 UI guidelines)
    implementation(platform("androidx.compose:compose-bom:2026.02.00"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3:1.5.0")
    implementation("androidx.compose.material3:material3-window-size-class:1.5.0")
    implementation("androidx.compose.material:material-icons-extended")

    // Core AndroidX / Activity / Lifecycle / Edge-to-Edge / WebKit
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.9.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.0")
    implementation("androidx.webkit:webkit:1.14.0")

    // Coroutines for non-blocking backend & Live Updates state streaming
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
}
