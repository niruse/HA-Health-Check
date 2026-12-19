"""Time-pattern automations: the interval is read whole, and only fast ones get advice.

Run from the repo root (standard library only, no network):
    python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ha_memory_audit as audit  # noqa: E402

_ns = {}
exec(audit.TIME_PATTERN_PY, _ns)
scan = _ns["scan_time_patterns"]


def automation(alias, seconds=None):
    trigger = "  - platform: state\n    entity_id: input_boolean.demo\n"
    if seconds is not None:
        trigger = "  - platform: time_pattern\n    seconds: %s\n" % seconds
    return "- id: '1'\n  alias: %s\n  trigger:\n%s  action: []\n" % (alias, trigger)


class ScanTimePatterns(unittest.TestCase):
    def test_reads_the_whole_interval(self):
        txt = (automation("Every second", "/1") + automation("Quoted five", "'/5'")
               + automation("Every ten", '"/10"') + automation("Every thirty", "/30")
               + automation("State only"))
        self.assertEqual(scan(txt), [["Every second", 1], ["Quoted five", 5],
                                     ["Every ten", 10], ["Every thirty", 30]])

    def test_fastest_trigger_of_an_automation_counts(self):
        txt = ("- id: '1'\n  alias: Two triggers\n  trigger:\n"
               "  - platform: time_pattern\n    seconds: /30\n"
               "  - platform: time_pattern\n    seconds: /1\n  action: []\n")
        self.assertEqual(scan(txt), [["Two triggers", 1]])
        self.assertEqual(scan(automation("Zero", "/0")), [])

    def test_no_time_pattern(self):
        self.assertEqual(scan(automation("State only")), [])
        self.assertEqual(scan(""), [])

    def test_runs_as_part_of_the_container_script(self):
        self.assertTrue(audit.FILES_PY.startswith(audit.TIME_PATTERN_PY))
        compile(audit.FILES_PY, "FILES_PY", "exec")


class FastAutomationAdvice(unittest.TestCase):
    def test_slow_patterns_get_no_advice(self):
        self.assertIsNone(audit.fast_automation_advice([["Every ten", 10], ["Every thirty", 30]]))
        self.assertIsNone(audit.fast_automation_advice([]))

    def test_every_second(self):
        title, detail, items = audit.fast_automation_advice([["A", 1], ["B", 1], ["Slow", 30]])
        self.assertEqual(title, "2 automation(s) fire every second")
        self.assertIn("time_pattern /1 creates ~86,400 trigger evaluations/day each", detail)
        self.assertEqual(items, ["A  (every 1 s)", "B  (every 1 s)"])

    def test_every_five_seconds(self):
        title, detail, items = audit.fast_automation_advice([["Quoted five", 5]])
        self.assertEqual(title, "1 automation(s) fire every 5 seconds or faster")
        self.assertIn("time_pattern /5 creates ~17,280 trigger evaluations/day each", detail)
        self.assertEqual(items, ["Quoted five  (every 5 s)"])

    def test_mixed_fast_intervals(self):
        title, detail, _ = audit.fast_automation_advice([["A", 1], ["B", 5]])
        self.assertEqual(title, "2 automation(s) fire every 5 seconds or faster")
        self.assertIn("time_pattern /1 to /5 creates ~17,280 to ~86,400 trigger evaluations/day each", detail)

    def test_advice_points_at_the_automations_screen(self):
        title, detail, _ = audit.fast_automation_advice([["B", 5]])
        self.assertIn("Automations & Scenes", audit.ha_location(title + " " + detail))


if __name__ == "__main__":
    unittest.main()
