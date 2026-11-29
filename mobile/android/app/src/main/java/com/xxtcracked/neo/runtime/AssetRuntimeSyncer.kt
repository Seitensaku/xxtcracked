package com.xxtcracked.neo.runtime

import android.content.Context
import java.io.File

/**
 * Unpacks Gradle-synced ``core/`` and ``web/`` from APK assets into writable
 * ``context.filesDir/neo_runtime/`` whenever the shared bundle SHA-256 hash changes.
 *
 * Why this matters:
 * - ``core/paths.py`` computes ``NEO_ROOT = Path(__file__).resolve().parent.parent`` and
 *   writes ``config.json`` and ``data/`` underneath it.
 * - By extracting ``core/`` and ``web/`` into ``filesDir/neo_runtime/``, ``core/paths.py``
 *   requires ZERO edits and remains 100% identical to Windows!
 * - User data (``config.json``, ``data/``, ``tools/``, ``home/``) is NEVER overwritten
 *   when ``core/`` and ``web/`` update.
 */
object AssetRuntimeSyncer {
    private const val ASSET_PREFIX = "neo_payload"
    private const val HASH_FILE = "bundle_hash.txt"
    private const val MANIFEST_FILE = "bundle_manifest.txt"

    fun ensureSynced(context: Context): File {
        val runtimeRoot = File(context.filesDir, "neo_runtime").apply { mkdirs() }
        val assets = context.assets

        val bundledHash = runCatching {
            assets.open("$ASSET_PREFIX/$HASH_FILE").bufferedReader().use { it.readText().trim() }
        }.getOrDefault("")

        val stampFile = File(runtimeRoot, ".bundle_hash")
        val existingHash = if (stampFile.isFile) stampFile.readText().trim() else ""

        val coreDir = File(runtimeRoot, "core")
        val webDir = File(runtimeRoot, "web")
        syncOptionalAsset(assets, "glibc_soname_map.json", File(runtimeRoot, "glibc_soname_map.json"))
        if (bundledHash.isNotEmpty() && bundledHash == existingHash && coreDir.isDirectory && webDir.isDirectory) {
            return runtimeRoot
        }

        // Clean only code directories (core/ & web/), preserving user config.json, data/, tools/, home/
        coreDir.deleteRecursively()
        webDir.deleteRecursively()

        val manifestLines = assets.open("$ASSET_PREFIX/$MANIFEST_FILE")
            .bufferedReader()
            .useLines { seq -> seq.map { it.trim() }.filter { it.isNotEmpty() }.toList() }

        for (relPath in manifestLines) {
            val outFile = File(runtimeRoot, relPath)
            outFile.parentFile?.mkdirs()
            assets.open("$ASSET_PREFIX/$relPath").use { input ->
                outFile.outputStream().use { output ->
                    input.copyTo(output)
                }
            }
        }

        if (bundledHash.isNotEmpty()) {
            stampFile.writeText(bundledHash)
        }
        return runtimeRoot
    }

    private fun syncOptionalAsset(assets: android.content.res.AssetManager, assetName: String, outFile: File) {
        runCatching {
            assets.open(assetName).use { input ->
                outFile.parentFile?.mkdirs()
                outFile.outputStream().use { output -> input.copyTo(output) }
            }
        }
    }
}
