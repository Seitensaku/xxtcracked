"""Regression checks for the macOS AppKit/WKWebView shell and shared core/web parity."""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from core.bridge import PipelineController
from core.cli_manager import CLIInstallManager
from core.server import NeoAppServer
from desktop.macos_shell import (
    MacWKWebViewBridge,
    read_macos_theme_info,
    stitch_pngs_vertically_quartz,
)


class MacOSShellRegression(unittest.TestCase):
    def test_bridge_contract_and_frame_registry(self):
        bridge = MacWKWebViewBridge()
        self.assertEqual(bridge.platform_name, "macos_wkwebview")
        self.assertFalse(bridge.is_available())

        dummy_frame = object()
        bridge.register_frame("f_1", dummy_frame, name="iframe_quiz", url="https://mooc1.chaoxing.com/work")
        frames = bridge.list_frames()
        self.assertEqual(len(frames), 2)
        self.assertTrue(frames[0].is_main)
        self.assertEqual(frames[1].frame_id, "f_1")
        self.assertEqual(frames[1].name, "iframe_quiz")

        bridge.unregister_frame("f_1")
        self.assertEqual(len(bridge.list_frames()), 1)

    @unittest.skipUnless(sys.platform == "darwin", "macOS-only Quartz and AppKit checks")
    def test_theme_info_schema_and_quartz_stitch(self):
        info = read_macos_theme_info()
        self.assertEqual(info["platform"], "macos")
        self.assertIn(info["theme"], ("dark", "light"))
        self.assertIn(info["material"], ("mica", "acrylic"))
        self.assertIsInstance(info["transparent"], bool)
        self.assertIsInstance(info["animations"], bool)
        self.assertTrue(info["primary"].startswith("#"))
        self.assertEqual(len(info["primary_rgb"].split(",")), 3)

        # Stitch two 1x1 PNGs vertically via Quartz and confirm valid PNG header + 2px height
        png_1x1 = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a7x8AAAAASUVORK5CYII="
        )
        stitched = stitch_pngs_vertically_quartz([png_1x1, png_1x1])
        self.assertIsNotNone(stitched)
        assert stitched is not None
        self.assertTrue(stitched.startswith(b"\x89PNG\r\n\x1a\n"))
        # PNG IHDR width/height at bytes 16..24 (big-endian uint32)
        width = int.from_bytes(stitched[16:20], "big")
        height = int.from_bytes(stitched[20:24], "big")
        self.assertEqual((width, height), (1, 2))

    def test_server_serves_macos_css_and_platform_bootstrap(self):
        bridge = MacWKWebViewBridge()
        controller = PipelineController(bridge)
        server = NeoAppServer(controller)
        server.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            try:
                conn.request("GET", "/macos.css")
                r1 = conn.getresponse()
                body1 = r1.read().decode("utf-8")
                self.assertEqual(r1.status, 200)
                self.assertIn(':root[data-platform="macos"]', body1)

                conn.request("GET", "/api/bootstrap")
                r2 = conn.getresponse()
                data = json.loads(r2.read().decode("utf-8"))
                self.assertEqual(r2.status, 200)
                self.assertEqual(data["platform"], "macos_wkwebview")
                self.assertEqual(data["theme_info"]["platform"], "macos")
            finally:
                conn.close()
        finally:
            server.stop()

    @unittest.skipUnless(sys.platform == "darwin", "macOS-only CLI tarball extractor test")
    def test_macos_cli_tar_extractor_picks_primary_binary_and_sets_exec_bit(self):
        with tempfile.TemporaryDirectory(prefix="xxt-cli-tar-") as td:
            archive = Path(td) / "codex-aarch64-apple-darwin.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                for name, data in [
                    ("codex-exec-server", b"aux" * 100),
                    ("codex-aarch64-apple-darwin", b"#!/bin/sh\necho ok\n"),
                ]:
                    info = tarfile.TarInfo(name=name)
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))
            dest = Path(td) / "codex"
            mgr = CLIInstallManager()
            mgr._extract_tar_binary(archive, dest, {"codex-aarch64-apple-darwin", "codex"})
            mgr._finalize_macos_binary(dest)
            self.assertEqual(dest.read_bytes(), b"#!/bin/sh\necho ok\n")
            self.assertTrue(bool(dest.stat().st_mode & stat.S_IXUSR))


if __name__ == "__main__":
    unittest.main()
