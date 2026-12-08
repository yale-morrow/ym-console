"""Unit tests for desktop_app.py configuration, icon generation, and tunnel supervisor."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch

from PIL import Image

# These tests do not initialize the system tray or the embedded browser.
with patch.dict(sys.modules, {name: ModuleType(name) for name in ("pystray", "webview")}):
    import desktop_app


class DesktopAppTests(unittest.TestCase):
    def test_config_urls_and_boot_html(self):
        cfg = desktop_app.AppConfig()
        self.assertEqual(cfg.hub_url, "http://127.0.0.1:8817/hub")
        self.assertEqual(cfg.health_url, "http://127.0.0.1:8817/summary")
        html = desktop_app.render_boot_html("WAITING")
        self.assertIn("YM // CONSOLE", html)
        self.assertIn("WAITING", html)

    def test_icon_factory_generates_rgba_and_ico(self):
        img = desktop_app.IconFactory.create_image(64)
        self.assertEqual(img.size, (64, 64))
        self.assertEqual(img.mode, "RGBA")
        with TemporaryDirectory() as tmp:
            ico = desktop_app.IconFactory.ensure_ico(Path(tmp) / "test.ico")
            self.assertTrue(ico.exists())
            self.assertGreater(ico.stat().st_size, 100)
            with Image.open(ico) as saved_icon:
                self.assertEqual(saved_icon.format, "ICO")

    def test_tunnel_supervisor_probe_healthy(self):
        cfg = desktop_app.AppConfig()
        sup = desktop_app.TunnelSupervisor(cfg, probe_fn=lambda: True)
        self.assertTrue(sup.is_healthy())
        self.assertTrue(sup.ensure_connected(wait_seconds=0.1))
        self.assertEqual(sup.last_error, "")


if __name__ == "__main__":
    unittest.main()
