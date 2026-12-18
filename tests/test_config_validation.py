import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import server  # noqa: E402


class ValidationTests(unittest.TestCase):
    def test_schedule_defaults_and_validation(self):
        s = server.validate_schedule({})
        self.assertEqual(s["archive"]["minute"], 5)
        self.assertEqual(s["digest_am"]["time"], "08:00")
        with self.assertRaises(server.ApiError):
            server.validate_schedule({"digest_am": {"time": "8:00"}})
        with self.assertRaises(server.ApiError):
            server.validate_schedule({"archive": {"minute": 99}})
        with self.assertRaises(server.ApiError):
            server.validate_schedule({"weekly": {"weekday": 9, "time": "20:00"}})

    def test_report_validation(self):
        r = server.validate_report({})
        self.assertEqual(r["digest"]["per_section"], 10)
        with self.assertRaises(server.ApiError):
            server.validate_report({"digest": {"per_section": 0}})

    def test_brief_modules(self):
        b = server.validate_brief({"location": {"city": "X", "latitude": 1, "longitude": 2},
                                   "modules": {"weather": False}})
        self.assertFalse(b["modules"]["weather"])
        self.assertTrue(b["modules"]["watchlist"])
        with self.assertRaises(server.ApiError):
            server.validate_brief({"location": {"latitude": 999, "longitude": 0}})

    def test_mail_keeps_secret(self):
        old = {"smtp": "smtp.example.com", "port": 587, "user": "a@example.com", "code": "SECRET",
               "to": ["b@example.com"]}
        new = server.validate_mail({"smtp": "smtp.example.com", "port": 587, "user": "a@example.com",
                                    "code": "", "to": "b@example.com, c@example.com"}, old)
        self.assertEqual(new["code"], "SECRET")
        self.assertEqual(new["to"], ["b@example.com", "c@example.com"])
        masked = server.mask_mail(new)
        self.assertEqual(masked["code"], "")
        self.assertTrue(masked["has_code"])

    def test_sources_enabled_bool(self):
        base = {"sources": [{"name": "a", "url": "https://x", "section": "s", "enabled": False}]}
        self.assertFalse(server.validate_sources(base)["sources"][0]["enabled"])
        bad = {"sources": [{"name": "a", "url": "https://x", "section": "s", "enabled": "no"}]}
        with self.assertRaises(server.ApiError):
            server.validate_sources(bad)


if __name__ == "__main__":
    unittest.main()
