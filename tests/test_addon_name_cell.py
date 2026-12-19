"""The add-on name cell of the container table must render in HTML, not show tags as text.

Run from the repo root (standard library only, no network):
    python3 -m unittest discover -s tests -v
"""
import glob
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ha_memory_audit as audit  # noqa: E402


class AddonNameCell(unittest.TestCase):
    def test_friendly_name_with_container_name(self):
        self.assertEqual(audit.addon_cell("Frigate NVR", "addon_x_frigate"),
                         "Frigate NVR (`addon_x_frigate`)")

    def test_name_alone_when_friendly_adds_nothing(self):
        self.assertEqual(audit.addon_cell("ESPHome", "addon_x_esphome"), "ESPHome")
        self.assertEqual(audit.addon_cell("", "hassio_dns"), "hassio_dns")
        self.assertEqual(audit.addon_cell(None, "hassio_dns"), "hassio_dns")

    def test_html_report_has_no_escaped_tags(self):
        md = "\n".join([
            "# Report",
            "## T1 - Containers",
            "| app / add-on | mem (real) |",
            "|---|---:|",
            "| %s | 512 MB |" % audit.addon_cell("Frigate NVR", "addon_x_frigate"),
        ])
        html = audit.md_to_html(md)
        self.assertIn("Frigate NVR (<code>addon_x_frigate</code>)", html)
        self.assertNotIn("&lt;br&gt;", html)
        self.assertNotIn("&lt;small&gt;", html)

    def test_example_reports_have_no_raw_or_escaped_tags_in_cells(self):
        paths = glob.glob(os.path.join(ROOT, "examples", "ha_memory_report.example.*"))
        self.assertEqual(len(paths), 2)
        for path in paths:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for bad in ("&lt;br&gt;", "&lt;small&gt;", "<br><small>"):
                self.assertNotIn(bad, text, "%s in %s" % (bad, os.path.basename(path)))


if __name__ == "__main__":
    unittest.main()
