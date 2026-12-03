import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("adb_pair_gui", Path("termux/adb_pair_gui.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class ValidationTests(unittest.TestCase):
    def test_frontend_assets_and_button_wiring(self):
        html = Path("termux/adb_pair_gui.html").read_text()
        js = Path("termux/adb_pair_gui.js").read_text()
        for button_id in ("btnTest","btnSettings","btnPair","btnConnect","btnRefresh","btnDisconnect","btnReset"):
            self.assertIn(f'id="{button_id}"', html)
            self.assertIn(f"$('#" + button_id + "').addEventListener", js)
        self.assertIn("function boot()", js)
        self.assertIn("boot();", js)

    def test_host(self):
        self.assertTrue(m.valid_host("127.0.0.1"))
        self.assertTrue(m.valid_host("10.0.0.2"))
        self.assertFalse(m.valid_host("10.0.0.2;rm -rf /"))

    def test_port(self):
        self.assertTrue(m.valid_port("5555"))
        self.assertFalse(m.valid_port("0"))
        self.assertFalse(m.valid_port("70000"))

    def test_pair_code(self):
        self.assertTrue(m.valid_code("123456"))
        self.assertFalse(m.valid_code("12345"))
        self.assertFalse(m.valid_code("1234567"))

if __name__ == "__main__":
    unittest.main()
