"""Regression tests for V2 interpretation and production chaining."""
from datetime import timedelta
from pathlib import Path
import unittest

from kb.engine import forward_chain, load
from kb.v2 import QUESTIONS, STEP, evaluate_v2, event_facts, instant, overlapping_pairs, rows, tick_facts


DEMO = Path(__file__).resolve().parents[1] / "demo-v2"
RULES = load("v2_rules.json")


class ForwardChainTest(unittest.TestCase):
    def test_priority_tie_conflict_and_cycle(self):
        def rule(identifier, priority, conditions, result, value=True):
            return {"id": identifier, "priority": priority, "when": conditions,
                    "derive": result, "value": value, "knowledge": []}

        rules = [
            rule("C", 10, {"input": True}, "a", False),
            rule("B", 20, {"input": True}, "a", False),
            rule("A", 20, {"input": True}, "a"),
            rule("NEXT", 40, {"a": True}, "b"),
            rule("FINAL", 40, {"b": True}, "c"),
            rule("BACK", 50, {"c": True}, "a", False),
            rule("MISSING", 100, {"missing": None}, "bad"),
        ]
        supplied = {"input": True}
        memory, trace = forward_chain(rules, supplied)
        self.assertEqual(supplied, {"input": True})
        self.assertEqual(memory, {"input": True, "a": True, "b": True, "c": True})
        self.assertEqual([step["rule_id"] for step in trace], ["A", "NEXT", "FINAL"])
        self.assertEqual(trace[0]["conflict_set"], ["A", "B", "C"])
        self.assertEqual(trace[0]["suppressed"], ["B", "C"])
        self.assertEqual(forward_chain(rules, memory), (memory, []))


class V2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.answers = {row["question"]: row["results"] for row in evaluate_v2(DEMO, QUESTIONS)}

    def find(self, question, group, timestamp):
        return next(row for row in self.answers[question] if
                    (row["explanation"]["input_facts"]["group"],
                     row["explanation"]["input_facts"]["timestamp"]) == (group, timestamp))

    def test_all_three_pairs_and_authoritative_vote(self):
        for states, expected in (
            (("positive", "positive", "negative"), {"rb"}),
            (("positive", "negative", "positive"), {"ri2"}),
            (("negative", "positive", "positive"), {"bi2"}),
            (("positive", "positive", "positive"), {"rb", "ri2", "bi2"}),
        ):
            with self.subTest(states=states):
                facts = dict(zip(("r", "b", "i2"), states))
                memory, _ = forward_chain(RULES, {**facts, "vote": "positive"})
                self.assertEqual(memory.keys() & {"rb", "ri2", "bi2"}, expected)
                memory, _ = forward_chain(RULES, {**facts, "vote": "unknown"})
                self.assertFalse(memory.keys() & {"rb", "ri2", "bi2"})

    def test_unknown_coverage_and_negative_are_distinct(self):
        sample = next(rows(DEMO / "evidence.ndjson"))
        raw = sample["raw"]
        raw["r"]["state"] = "unknown"
        raw["r"]["reason"] = "incomplete_group"
        temporal = sample["temporal"]
        temporal["local_i2"].update(state="unknown", available=17, reason="missing_local_results")
        for vote in ("unknown", "negative", "positive"):
            with self.subTest(vote=vote):
                facts = tick_facts(raw, {**temporal, "vote": vote}, None, None)
                memory, trace = forward_chain(RULES, facts)
                self.assertIn("raw_coverage", memory)
                self.assertEqual(memory["local_i2"]["available"], 17)
                ids = {step["rule_id"] for step in trace}
                self.assertEqual("R-V2-UNKNOWN" in ids, vote == "unknown")
                self.assertEqual("R-V2-NEGATIVE" in ids, vote == "negative")
                self.assertNotIn("action", memory)

    def test_past_r_witness_and_multistep_action(self):
        row = self.find("Q12", "a14", "2022-01-18T08:10:40Z")
        witness = row["answer"]["localization"]
        facts = row["explanation"]["input_facts"]
        self.assertEqual(facts["raw_states"]["r"], "negative")
        self.assertEqual(facts["r"], "positive")
        self.assertEqual(facts["raw_states"]["i2"], "negative")
        self.assertEqual(facts["vote"], "positive")
        self.assertEqual(facts["delta_seconds"], 30)
        self.assertEqual(witness["timestamp"], "2022-01-18T08:10:30Z")
        self.assertGreaterEqual(len(witness["hosts"]), 2)
        trace = {step["rule_id"]: step for step in row["explanation"]["trace"]}
        self.assertIn("R-V2-CARRY", trace)
        self.assertIn("R-V2-RB", trace)
        self.assertEqual(trace["R-V2-RB"]["conditions"][0]["actual"],
                         trace["R-V2-R"]["conclusion"]["r_deviation"])
        self.assertIn({"fact": "rb", "expected": True, "actual": True, "passed": True},
                      trace["R-V2-LOCALIZE"]["conditions"])
        self.assertEqual(trace["R-V2-CHECK-MEASUREMENTS"]["conditions"][0]["actual"],
                         trace["R-V2-LOCALIZE"]["conclusion"]["localization"])
        self.assertEqual(row["explanation"]["input_facts"]["event_id"], next(
            item["id"] for item in rows(DEMO / "events.ndjson") if item["group"] == "a14"
        ))
        other = self.find("Q12", "a11", "2022-01-18T08:10:40Z")
        trace = [step["rule_id"] for step in other["explanation"]["trace"]]
        chain = ["R-V2-R", "R-V2-RI2", "R-V2-LOCALIZE", "R-V2-CHECK-MEASUREMENTS"]
        self.assertEqual([rule for rule in trace if rule in chain], chain)

    def test_event_duration_and_boundaries(self):
        event = next(rows(DEMO / "events.ndjson"))
        facts = event_facts(event)
        self.assertEqual(facts["duration_seconds"], 40)
        self.assertEqual(forward_chain(RULES, facts)[0]["tick_class"], "multiple_ticks")
        event.update(last_positive=event["detected"], positive_ticks=1, duration_seconds=10,
                     closed=(instant(event["detected"]) + 2 * STEP).isoformat(),
                     right_censored_by_missing=True)
        facts = event_facts(event)
        self.assertEqual(forward_chain(RULES, facts)[0]["tick_class"], "one_tick")
        self.assertTrue(facts["right_censored_by_missing"])
        self.assertEqual(instant(facts["positive_end_exclusive"]), instant(event["detected"]) + STEP)
        with self.assertRaises(ValueError):
            event_facts({**event, "duration_seconds": 0})
        with self.assertRaises(ValueError):
            event_facts({**event, "closed": event["detected"]})
        with self.assertRaises(ValueError):
            instant("2022-01-18T08:10:31Z")

    def test_overlap_and_touching_endpoints(self):
        first, second = [row["answer"] for row in self.answers["Q13"]]
        overlap, = self.answers["Q14"]
        self.assertEqual(overlap["answer"]["groups"], ["a11", "a14"])
        self.assertEqual(instant(overlap["answer"]["end_exclusive"]) -
                         instant(overlap["answer"]["start"]), timedelta(seconds=40))
        self.assertEqual(len(overlap["explanation"]["events"]), 2)
        boundary = first["positive_end_exclusive"]
        self.assertFalse(list(overlapping_pairs([
            first, {**second, "detected": boundary,
                    "positive_end_exclusive": (instant(boundary) + STEP).isoformat()}
        ])))
        self.assertFalse(list(overlapping_pairs([first, {**second, "run_id": "other"}])))
        self.assertFalse(list(overlapping_pairs([first, {**second, "group": first["group"]}])))
