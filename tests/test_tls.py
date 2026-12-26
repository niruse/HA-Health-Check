"""HTTPS certificates are verified by default; --insecure is the only way to turn that off.

Run from the repo root (standard library only, no network):
    python3 -m unittest discover -s tests -v
"""
import os
import ssl
import sys
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ha_memory_audit as audit  # noqa: E402

FAKE_HA_TOKEN = "fake-ha-token-for-tests"
FAKE_PORTAINER_KEY = "fake-portainer-key-for-tests"


class FakeResponse:
    def __init__(self, body=b'{"ok": true}'):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TlsVerification(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(audit, "INSECURE_TLS", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, url="https://ha.example.com/api/config", side_effect=None):
        """Call http_json with urlopen replaced; returns (result, context given to urlopen)."""
        seen = {}

        def fake_urlopen(req, timeout=None, context=None):
            seen["context"] = context
            if side_effect is not None:
                raise side_effect
            return FakeResponse()

        with mock.patch.object(audit.urllib.request, "urlopen", fake_urlopen):
            result = audit.http_json(url, {"Authorization": "Bearer " + FAKE_HA_TOKEN,
                                           "X-API-Key": FAKE_PORTAINER_KEY})
        return result, seen["context"]

    def test_certificates_and_host_names_are_verified_by_default(self):
        result, ctx = self.request()
        self.assertEqual(result, {"ok": True})
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_insecure_turns_verification_off(self):
        audit.INSECURE_TLS = True
        _, ctx = self.request()
        self.assertEqual(ctx.verify_mode, ssl.CERT_NONE)
        self.assertFalse(ctx.check_hostname)

    def assert_clear_error(self, error):
        with self.assertRaises(RuntimeError) as caught:
            self.request(url="https://portainer.example.com:9443/api/endpoints", side_effect=error)
        text = str(caught.exception)
        self.assertIn("portainer.example.com", text)
        self.assertIn("--insecure", text)
        self.assertNotIn(FAKE_HA_TOKEN, text)
        self.assertNotIn(FAKE_PORTAINER_KEY, text)

    def test_unverified_certificate_gives_a_clear_error(self):
        self.assert_clear_error(urllib.error.URLError(
            ssl.SSLCertVerificationError(1, "certificate verify failed: self-signed certificate")))

    def test_unverified_certificate_raised_directly_gives_a_clear_error(self):
        self.assert_clear_error(ssl.SSLCertVerificationError(1, "certificate verify failed"))

    def test_other_network_errors_are_not_rewritten(self):
        with self.assertRaises(urllib.error.URLError) as caught:
            self.request(side_effect=urllib.error.URLError(ConnectionRefusedError(111, "refused")))
        self.assertNotIsInstance(caught.exception, RuntimeError)
        with self.assertRaises(urllib.error.HTTPError):
            self.request(side_effect=urllib.error.HTTPError(
                "https://ha.example.com/api/config", 401, "Unauthorized", {}, None))


class InsecureSwitch(unittest.TestCase):
    """main() turns verification off only for --insecure or "insecure": true."""

    def setUp(self):
        patcher = mock.patch.object(audit, "INSECURE_TLS", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, argv, cfg=None):
        with mock.patch.object(sys, "argv", ["ha_memory_audit.py", "--non-interactive"] + argv), \
                mock.patch.object(audit, "Audit") as fake_audit, \
                mock.patch.object(audit.json, "load", return_value=dict(cfg or {})), \
                mock.patch("builtins.open", mock.mock_open(read_data="{}")), \
                mock.patch.object(audit, "warn"), mock.patch.object(audit, "log"):
            audit.main()
        self.assertTrue(fake_audit.called)
        return audit.INSECURE_TLS

    def test_default_is_verified(self):
        self.assertFalse(self.run_main([]))
        self.assertFalse(self.run_main(["--config", "fake.json"], {"insecure": False}))

    def test_flag_turns_it_off(self):
        self.assertTrue(self.run_main(["--insecure"]))

    def test_config_key_turns_it_off_only_when_true(self):
        self.assertTrue(self.run_main(["--config", "fake.json"], {"insecure": True}))
        self.assertFalse(self.run_main(["--config", "fake.json"], {"insecure": "false"}))


if __name__ == "__main__":
    unittest.main()
