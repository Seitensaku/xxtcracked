package com.xxtcracked.neo.runtime

import android.content.Context
import com.android.apksig.ApkSigner
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.KeyStore
import java.security.PrivateKey
import java.security.cert.X509Certificate
import java.util.zip.CRC32
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/**
 * On-device headless Android CLI plugin APK assembler & v2/v3 signer.
 *
 * Takes a pre-compiled ~2.5 KB aapt2 template APK (assets/plugin_templates/plugin_template_<target>.apk),
 * streams staged native ARM64 .so libraries and optional asset files into an unsigned APK using fast
 * zero-CPU ZipEntry.STORED streaming (avoiding OOM even on ~180 MB binaries like Claude Code),
 * and signs the result using Google's official com.android.apksig.ApkSigner (APK Signature
 * Scheme v2 + v3, minSdk 26) so Android 10-17 PackageInstaller accepts and extracts the native
 * libraries cleanly into executable read-only nativeLibraryDir.
 */
object AndroidApkPluginPacker {

    private const val KEYSTORE_ASSET = "plugin_templates/plugin_signer.p12"
    private const val KEYSTORE_PASS = "neoPlugin2026"
    private const val IO_BUF_SIZE = 128 * 1024

    fun packAndSignPluginApk(
        context: Context,
        target: String,
        stageDir: File,
        outSignedApk: File,
        targetVersionCode: Int = 1,
        onProgress: (percent: Int, message: String) -> Unit,
    ) {
        val key = target.trim().lowercase()
        val templateAsset = "plugin_templates/plugin_template_$key.apk"
        val unsignedApk = File(outSignedApk.parentFile, "${outSignedApk.name}.unsigned.apk")
        outSignedApk.parentFile?.mkdirs()

        try {
            onProgress(84, "正在本地封装插件安装包...")
            buildUnsignedApk(context, templateAsset, stageDir, unsignedApk, targetVersionCode.coerceAtLeast(1))

            onProgress(92, "正在对插件进行 Android v2 签名...")
            signApkV2V3(context, unsignedApk, outSignedApk)

            onProgress(99, "打包签名完成，正在拉起系统安装器...")
        } finally {
            runCatching { unsignedApk.delete() }
        }
    }

    private fun buildUnsignedApk(
        context: Context,
        templateAsset: String,
        stageDir: File,
        unsignedApk: File,
        targetVersionCode: Int,
    ) {
        val buf = ByteArray(IO_BUF_SIZE)
        val writtenNames = HashSet<String>()

        ZipOutputStream(BufferedOutputStream(FileOutputStream(unsignedApk), IO_BUF_SIZE)).use { zos ->
            // 1. Copy compiled binary AndroidManifest.xml (and any resource table) from aapt2 template APK
            context.assets.open(templateAsset).use { rawTemplate ->
                ZipInputStream(BufferedInputStream(rawTemplate)).use { zis ->
                    var entry = zis.nextEntry
                    while (entry != null) {
                        val name = entry.name
                        if (!entry.isDirectory &&
                            !name.startsWith("META-INF/") &&
                            writtenNames.add(name)
                        ) {
                            val rawBytes = zis.readBytes()
                            val bytes = if (name == "AndroidManifest.xml" && targetVersionCode > 1) {
                                patchBinaryManifestVersionCode(rawBytes, targetVersionCode)
                            } else {
                                rawBytes
                            }
                            writeStoredEntry(zos, name, bytes)
                        }
                        zis.closeEntry()
                        entry = zis.nextEntry
                    }
                }
            }

            // 2. Stream staged jniLibs/arm64-v8a/*.so -> lib/arm64-v8a/*.so (STORED for 10x speed & low RAM)
            val jniDir = File(stageDir, "jniLibs/arm64-v8a")
            val soFiles = jniDir.listFiles()
                ?.filter { it.isFile && it.name.endsWith(".so") }
                ?.sortedBy { it.name }
                .orEmpty()
            require(soFiles.isNotEmpty()) { "暂存目录中未找到任何 .so 执行文件" }

            for (soFile in soFiles) {
                val entryName = "lib/arm64-v8a/${soFile.name}"
                if (writtenNames.add(entryName)) {
                    writeStoredFile(zos, entryName, soFile, buf)
                }
            }

            // 3. Stream optional assets/* (e.g. glibc_soname_map.json for agy)
            val assetsDir = File(stageDir, "assets")
            if (assetsDir.isDirectory) {
                assetsDir.walkTopDown()
                    .filter { it.isFile }
                    .sortedBy { it.relativeTo(assetsDir).invariantSeparatorsPath }
                    .forEach { assetFile ->
                        val rel = assetFile.relativeTo(assetsDir).invariantSeparatorsPath
                        val entryName = "assets/$rel"
                        if (writtenNames.add(entryName)) {
                            writeStoredFile(zos, entryName, assetFile, buf)
                        }
                    }
            }
        }
    }

    /**
     * Patches the 32-bit little-endian `android:versionCode` (attr resource id 0x0101021b) inside an
     * aapt2-compiled binary AndroidManifest.xml in-place so upgraded plugin APKs always carry a
     * strictly higher versionCode than the installed plugin.
     */
    private fun patchBinaryManifestVersionCode(axml: ByteArray, newVersionCode: Int): ByteArray {
        if (axml.size < 16) return axml
        val out = axml.copyOf()
        val bb = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        val rootType = bb.getShort(0).toInt() and 0xFFFF
        if (rootType != 0x0003) return out // RES_XML_TYPE
        val rootHeaderSize = bb.getShort(2).toInt() and 0xFFFF
        var pos = rootHeaderSize
        var versionCodeNameIdx = -1

        while (pos + 8 <= out.size) {
            val chunkType = bb.getShort(pos).toInt() and 0xFFFF
            val headerSize = bb.getShort(pos + 2).toInt() and 0xFFFF
            val chunkSize = bb.getInt(pos + 4)
            if (chunkSize < 8 || pos + chunkSize > out.size) break

            if (chunkType == 0x0180) { // RES_XML_RESOURCE_MAP_TYPE
                val count = (chunkSize - headerSize) / 4
                for (i in 0 until count) {
                    val resId = bb.getInt(pos + headerSize + i * 4)
                    if (resId == 0x0101021b) { // android.R.attr.versionCode
                        versionCodeNameIdx = i
                        break
                    }
                }
            } else if (chunkType == 0x0102 && versionCodeNameIdx >= 0) { // RES_XML_START_ELEMENT_TYPE
                // ResXMLTree_attrExt starts at pos + headerSize (20 bytes before attribute array)
                val extStart = pos + headerSize
                if (extStart + 20 <= pos + chunkSize) {
                    val attrStart = bb.getShort(extStart + 8).toInt() and 0xFFFF
                    val attrSize = bb.getShort(extStart + 10).toInt() and 0xFFFF
                    val attrCount = bb.getShort(extStart + 12).toInt() and 0xFFFF
                    val attrsBase = extStart + attrStart
                    for (i in 0 until attrCount) {
                        val aOff = attrsBase + i * attrSize
                        if (aOff + 20 > pos + chunkSize) break
                        val nameIdx = bb.getInt(aOff + 4)
                        val dataType = out[aOff + 15].toInt() and 0xFF
                        if (nameIdx == versionCodeNameIdx && (dataType == 0x10 || dataType == 0x11)) {
                            bb.putInt(aOff + 16, newVersionCode)
                            return out
                        }
                    }
                }
            }
            pos += chunkSize
        }
        return out
    }

    private fun writeStoredEntry(zos: ZipOutputStream, name: String, data: ByteArray) {
        val crc = CRC32().apply { update(data) }.value
        val entry = ZipEntry(name).apply {
            method = ZipEntry.STORED
            size = data.size.toLong()
            compressedSize = data.size.toLong()
            this.crc = crc
            time = 0L
        }
        zos.putNextEntry(entry)
        zos.write(data)
        zos.closeEntry()
    }

    private fun writeStoredFile(
        zos: ZipOutputStream,
        name: String,
        file: File,
        buf: ByteArray,
    ) {
        val fileLen = file.length()
        val crc = CRC32()
        BufferedInputStream(FileInputStream(file), IO_BUF_SIZE).use { input ->
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                crc.update(buf, 0, n)
            }
        }
        val entry = ZipEntry(name).apply {
            method = ZipEntry.STORED
            size = fileLen
            compressedSize = fileLen
            this.crc = crc.value
            time = 0L
        }
        zos.putNextEntry(entry)
        BufferedInputStream(FileInputStream(file), IO_BUF_SIZE).use { input ->
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                zos.write(buf, 0, n)
            }
        }
        zos.closeEntry()
    }

    private fun signApkV2V3(
        context: Context,
        unsignedApk: File,
        outSignedApk: File,
    ) {
        val ks = KeyStore.getInstance("PKCS12")
        val passChars = KEYSTORE_PASS.toCharArray()
        context.assets.open(KEYSTORE_ASSET).use { input ->
            ks.load(input, passChars)
        }
        val alias = ks.aliases().nextElement()
        val privateKey = ks.getKey(alias, passChars) as PrivateKey
        val cert = ks.getCertificate(alias) as X509Certificate

        val signerConfig = ApkSigner.SignerConfig.Builder(
            "NEOPLUGIN",
            privateKey,
            listOf(cert),
        ).build()

        if (outSignedApk.exists()) {
            outSignedApk.delete()
        }

        ApkSigner.Builder(listOf(signerConfig))
            .setInputApk(unsignedApk)
            .setOutputApk(outSignedApk)
            .setMinSdkVersion(26)
            .setV1SigningEnabled(false)
            .setV2SigningEnabled(true)
            .setV3SigningEnabled(true)
            .build()
            .sign()
    }
}
