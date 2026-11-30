"""Regression checks using an isolated user root; never import real user data."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

_sandbox = tempfile.TemporaryDirectory(prefix="xxt-appearance-tests-")
_previous_user_root = os.environ.get("XXTCRACKED_USER_ROOT")
os.environ["XXTCRACKED_USER_ROOT"] = _sandbox.name

from core import config, wallpaper
from core.bridge import NullBrowserBridge, PipelineController
from core.paths import DATA_DIR
from core.server import NeoAppServer


def tearDownModule():
    logging.shutdown()
    _sandbox.cleanup()
    if _previous_user_root is None:
        os.environ.pop("XXTCRACKED_USER_ROOT", None)
    else:
        os.environ["XXTCRACKED_USER_ROOT"] = _previous_user_root


class AppearanceRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.controller = PipelineController(NullBrowserBridge())
        cls.server = NeoAppServer(cls.controller)
        cls.server.start()
        cls.auth_patch = patch("core.server.get_local_cli_auth_hint", return_value={"logged_in": False})
        cls.auth_patch.start()
        cls.scan_patch = patch("core.wallpaper._scan_uncached", return_value={
            "items": [], "we": {"installed": False}, "error": "",
        })
        cls.scan_patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.auth_patch.stop()
        cls.scan_patch.stop()

    def setUp(self):
        config.CONFIG_FILE.write_text(json.dumps({**config.DEFAULT_CONFIG,
            "onboarding_completed": True, "ai_provider": "千问 API",
            "qwen_api_key": "fake-key-for-regression", "qwen_model": "qwen-plus",
            "saved_accounts": [{"username": "test-user", "password": "fake-password", "remark": "test"}],
            "last_login_username": "test-user",
        }), encoding="utf-8")
        wallpaper._cache.update(ts=0.0, items=[], by_id={}, we={}, error="")

    def request(self, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        try:
            hdrs = dict(headers or {})
            if body is not None:
                hdrs["Content-Type"] = "application/json"
            conn.request("POST" if body is not None else "GET", path,
                         json.dumps(body) if body is not None else None, hdrs)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def post(self, path, body):
        status, _, raw = self.request(path, body)
        self.assertEqual(status, 200, raw)
        return json.loads(raw)

    def install_workshop_fixture(self):
        folder = Path(_sandbox.name) / "workshop-fixture"
        folder.mkdir(exist_ok=True)
        (folder / "video.mp4").write_bytes(b"0123456789")
        (folder / "preview.png").write_bytes(b"preview")
        item = wallpaper._make_item({"title": "Fixture", "type": "video", "file": "video.mp4", "preview": "preview.png"}, folder, "workshop", "workshop-1")
        import time
        wallpaper._cache.update(ts=time.time(), items=[item], by_id={item["id"]: item}, we={"installed": True, "count": 1}, error="")
        return folder

    def test_old_config_defaults_to_mica_without_changing_ai_or_accounts(self):
        cfg = json.loads(config.CONFIG_FILE.read_text("utf-8"))
        for key in list(cfg):
            if key.startswith("wallpaper_") or key == "ui_material":
                cfg.pop(key)
        config.CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")
        loaded = config.load_config()
        self.assertEqual(loaded["ui_material"], "mica")
        self.assertFalse(loaded["wallpaper_enabled"])
        self.assertEqual(loaded["qwen_api_key"], "fake-key-for-regression")
        self.assertEqual(loaded["saved_accounts"][0]["username"], "test-user")

    def test_material_roundtrip_preserves_existing_features(self):
        for material in ["acrylic", "mica", "acrylic"]:
            cfg = self.post("/api/appearance", {"material": material})["config"]
            self.assertEqual(config.load_config()["ui_material"], material)
            self.assertEqual(cfg["ai_provider"], "千问 API")
            self.assertEqual(cfg["saved_accounts"][0]["password"], "fake-password")
            self.assertTrue(cfg["browser_muted"])
        self.assertEqual(self.request("/api/appearance", {"material": "unknown"})[0], 400)

    def test_partial_and_concurrent_saves_do_not_reset_other_settings(self):
        jobs = [{"ui_material": "acrylic"}, {"wallpaper_blur": 13}, {"wallpaper_pos_x": 0}, {"kimi_model": "test-kimi"}]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(config.save_config, jobs))
        cfg = config.load_config()
        for patch_value in jobs:
            for key, value in patch_value.items():
                self.assertEqual(cfg[key], value)
        self.assertEqual(cfg["qwen_api_key"], "fake-key-for-regression")
        self.post("/api/config", {"qwen_model": "test-model", "_log_save": False})
        cfg = config.load_config()
        self.assertEqual(cfg["wallpaper_blur"], 13)
        self.assertEqual(cfg["ui_material"], "acrylic")

    def test_upload_uses_isolated_data_root_and_preserves_ai_settings(self):
        # A minimal valid 1x1 PNG, requiring no imaging dependency.
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a7x8AAAAASUVORK5CYII=")
        res = self.post("/api/wallpaper/upload", {"name": "test.png", "data": base64.b64encode(png).decode()})
        path = wallpaper.custom_file(res["file"])
        self.assertEqual(path.parent, DATA_DIR / "wallpaper_custom")
        self.assertEqual(path.read_bytes(), png)
        self.assertEqual(res["config"]["qwen_api_key"], "fake-key-for-regression")
        self.assertEqual(res["config"]["wallpaper_fit"], "contain")
        self.assertEqual(self.request("/api/wallpaper/custom/" + res["file"])[2], png)
        self.post("/api/wallpaper/config", {"enabled": False})
        self.assertFalse(config.load_config()["wallpaper_enabled"])
        self.assertTrue(path.exists())
        self.post("/api/wallpaper/config", {"enabled": True})
        self.assertEqual(wallpaper.current_summary()["source"], "custom")

    def test_wallpaper_selection_switches_from_custom_to_workshop(self):
        self.install_workshop_fixture()
        config.save_config({"wallpaper_source": "custom", "ui_material": "acrylic"})
        res = self.post("/api/wallpaper/select", {"id": "workshop-1"})
        self.assertEqual(res["config"]["wallpaper_source"], "we")
        self.assertEqual(res["config"]["ui_material"], "acrylic")
        self.assertEqual(res["item"]["type"], "video")
        self.assertEqual(self.request("/api/wallpaper/select", {"id": "missing"})[0], 404)

    def test_wallpaper_config_clamps_values_and_handles_invalid_numbers(self):
        cfg = self.post("/api/wallpaper/config", {"scrim": 999, "blur": -10, "fps": 500, "pos_x": 0, "pos_y": "oops"})["config"]
        self.assertEqual((cfg["wallpaper_scrim"], cfg["wallpaper_blur"], cfg["wallpaper_fps"], cfg["wallpaper_pos_x"]), (90, 0, 60, 0))
        self.post("/api/wallpaper/config", {"blur": float("inf")})
        self.assertEqual(config.load_config()["wallpaper_blur"], 0)

    def test_media_streams_ranges_without_loading_entire_file(self):
        self.install_workshop_fixture()
        url = "/api/wallpaper/dir/workshop-1/video.mp4"
        for range_value, expected in [("bytes=2-5", b"2345"), ("bytes=-3", b"789"), ("bytes=7-", b"789")]:
            status, hdrs, raw = self.request(url, headers={"Range": range_value})
            self.assertEqual(status, 206)
            self.assertEqual(raw, expected)
            self.assertEqual(hdrs["Cache-Control"], "no-store")
        for invalid in ["bytes=99-", "bytes=-0", "bytes=5-3"]:
            self.assertEqual(self.request(url, headers={"Range": invalid})[0], 416)
        self.assertEqual(self.request(url, headers={"Range": "bytes=-5-9"})[0], 200)

    def test_wallpaper_paths_cannot_escape_their_directories(self):
        folder = self.install_workshop_fixture()
        (folder.parent / "outside.txt").write_text("outside", encoding="utf-8")
        self.assertIsNone(wallpaper.item_file("workshop-1", "../outside.txt"))
        self.assertIsNone(wallpaper.item_file("workshop-1", "..\\outside.txt"))
        self.assertIsNone(wallpaper.custom_file("../config.json"))
        self.assertEqual(self.request("/api/wallpaper/dir/workshop-1/%2e%2e/outside.txt")[0], 404)

    def test_bootstrap_retains_all_eight_providers_and_new_assets(self):
        data = json.loads(self.request("/api/bootstrap")[2])
        self.assertEqual(len(data["presets"]["ai_providers"]), 8)
        for path in ["/", "/appearance.css", "/wallpaper.js", "/wallpaper.html", "/vendor/webwallgl.global.min.js", "/vendor/LICENSE-webwallgl.txt"]:
            self.assertEqual(self.request(path)[0], 200, path)
        self.assertIn("wallpaper_current", data)

    def test_existing_pause_resume_and_log_export_routes_remain_available(self):
        for route, method in [("pause", "pause_solve"), ("resume", "resume_solve"), ("toggle_pause", "toggle_pause_solve")]:
            with patch.object(self.controller, method, return_value=(True, "test")) as callback:
                self.post("/api/solve/" + route, {})
                callback.assert_called_once()
        status, _, raw = self.request("/api/logs/export")
        self.assertEqual(status, 200)
        self.assertNotIn(b"fake-key-for-regression", raw)
        self.assertNotIn(b"fake-password", raw)


if __name__ == "__main__":
    unittest.main()
