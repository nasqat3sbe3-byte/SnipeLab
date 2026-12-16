import hashlib
import struct
import unittest
from pathlib import Path

ROOT=Path(__file__).parent

class BrandingTests(unittest.TestCase):
    def test_approved_icon_bytes(self):
        png=(ROOT/"snipelab-icon-180.png").read_bytes()
        self.assertEqual(png[:8],b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II",png[16:24]),(180,180))
        self.assertEqual(hashlib.sha256(png).hexdigest(),"d0d3d8dffb725114212136987966c3c0b1730835aca091765d3e1ae449e12b70")
    def test_home_screen_metadata_and_docker(self):
        for name in ["dashboard.html","low_float.html","hunt.html","focus.html","quiet-hunt.html","opportunities.html"]:
            html=(ROOT/name).read_text("utf-8")
            self.assertIn('rel="apple-touch-icon" sizes="180x180"',html)
            self.assertIn('/apple-touch-icon-v3.png',html)
            self.assertIn('rel="manifest" href="/snipelab-v3.webmanifest"',html)
        self.assertIn("COPY snipelab-icon-180.png .",(ROOT/"Dockerfile").read_text())
        self.assertIn('@app.get("/apple-touch-icon.png")',(ROOT/"main.py").read_text("utf-8"))
        self.assertIn('@app.get("/apple-touch-icon-v3.png")',(ROOT/"main.py").read_text("utf-8"))
        self.assertIn('@app.get("/snipelab-v3.webmanifest")',(ROOT/"main.py").read_text("utf-8"))
