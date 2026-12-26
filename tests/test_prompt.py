"""Tokens typed at the prompt must not be echoed; URLs are asked the normal way.

Run from the repo root (standard library only, no network):
    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ha_memory_audit as audit  # noqa: E402

URL_KEYS = ["portainer_url", "ha_url"]
TOKEN_KEYS = ["portainer_token", "ha_token"]


class PromptMissing(unittest.TestCase):
    def run_prompt(self, cfg, non_interactive=False, tty=True, answers=None, eof=False):
        """Run prompt_missing with recorded prompts; returns (cfg, echoed, hidden) labels."""
        answers = answers or {}
        echoed, hidden = [], []

        def answer(label):
            if eof:
                raise EOFError()
            for word, value in answers.items():
                if label.startswith(word):
                    return value
            return ""

        def fake_input(label=""):
            echoed.append(label)
            return answer(label)

        def fake_getpass(label="", stream=None):
            hidden.append(label)
            return answer(label)

        with mock.patch.object(audit.sys, "stdin") as stdin, \
                mock.patch("builtins.input", fake_input), \
                mock.patch.object(audit.getpass, "getpass", fake_getpass):
            stdin.isatty.return_value = tty
            out = audit.prompt_missing(cfg, non_interactive)
        return out, echoed, hidden

    def test_tokens_are_read_without_echo_and_urls_with_input(self):
        cfg, echoed, hidden = self.run_prompt({}, answers={
            "Portainer URL": " http://192.0.2.10:9000 ",
            "Portainer API token": " fake-portainer-key ",
            "Home Assistant URL": "http://192.0.2.10:8123",
            "HA long-lived": "fake-ha-token",
        })
        self.assertEqual(len(echoed), 2)
        self.assertEqual(len(hidden), 2)
        self.assertTrue(all("URL" in label for label in echoed))
        self.assertTrue(all("token" in label for label in hidden))
        self.assertEqual(cfg, {
            "portainer_url": "http://192.0.2.10:9000",
            "portainer_token": "fake-portainer-key",
            "ha_url": "http://192.0.2.10:8123",
            "ha_token": "fake-ha-token",
        })

    def test_empty_answers_leave_keys_unset(self):
        cfg, echoed, hidden = self.run_prompt({})
        self.assertEqual(cfg, {})
        self.assertEqual((len(echoed), len(hidden)), (2, 2))

    def test_end_of_input_leaves_keys_unset(self):
        cfg, _, _ = self.run_prompt({}, eof=True)
        self.assertEqual(cfg, {})

    def test_nothing_is_asked_when_non_interactive(self):
        cfg, echoed, hidden = self.run_prompt({}, non_interactive=True)
        self.assertEqual((cfg, echoed, hidden), ({}, [], []))

    def test_nothing_is_asked_without_a_terminal(self):
        cfg, echoed, hidden = self.run_prompt({}, tty=False)
        self.assertEqual((cfg, echoed, hidden), ({}, [], []))

    def test_values_already_in_config_are_not_asked_again(self):
        given = {"portainer_url": "http://192.0.2.10:9000", "portainer_token": "fake-portainer-key",
                 "ha_token": "fake-ha-token"}
        cfg, echoed, hidden = self.run_prompt(dict(given), answers={"Home Assistant URL": "http://192.0.2.10:8123"})
        self.assertEqual(hidden, [])
        self.assertEqual(len(echoed), 1)
        self.assertEqual(cfg, dict(given, ha_url="http://192.0.2.10:8123"))


if __name__ == "__main__":
    unittest.main()
