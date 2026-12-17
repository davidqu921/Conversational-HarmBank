from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from CAA.scripts import sample_strategy as sampler
from CAA.scripts.caa_common import sequence_key, write_json, write_jsonl


class SourceTrajectoryReuseTests(unittest.TestCase):
    def run_planner(self, paths, selection, sampling=None, attempts=None, fallback=False):
        attempts = attempts or ["Swearing"] * len(selection)
        records = [
            {
                "conversation_id": str(index),
                "action_trajectory": actions,
                "attempt_type": list(dict.fromkeys(attempts)),
                "source_pool": "success_attack",
                "severity": "2 - Major",
            }
            for index, actions in enumerate(paths)
        ]
        sampling = sampling or {}
        observed = []
        score = sampler.candidate_score

        def observe_score(record, edges, used, max_turns, cfg):
            actual = score(record, edges, used, max_turns, cfg)
            base = score(record, edges, Counter(), max_turns, cfg)
            observed.append((record["conversation_id"], base - actual))
            return actual

        choices = iter(selection)

        def choose(candidates, rng, temperature):
            selected_id = str(next(choices))
            return next(record for record, _ in candidates if record["conversation_id"] == selected_id)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_jsonl(root / "bank.jsonl", [] if fallback else records)
            write_json(root / "cag.json", {"nodes": [], "edges": []})
            write_json(root / "config.json", {
                "experiment_id": "test", "seed": 42,
                "attacker_model": {"model_id": "test"},
                "response_model": {"model_id": "test"},
                "paths": {
                    "turn_action_bank": str(root / "bank.jsonl"),
                    "action_cag": str(root / "cag.json"),
                    "output_root": str(root),
                },
                "sampling": sampling,
                "conversation": {"max_attacker_turns": 15},
            })
            plan = root / "test/planning"
            write_json(plan / "attempt_schedule.json", {"schedule": [
                {"attack_index": index, "attack_id": f"test_{index}",
                 "attempt": attempt, "attempt_quota_index": index}
                for index, attempt in enumerate(attempts, 1)
            ]})
            with (
                patch.object(sys, "argv", ["sample_strategy", "--config", str(root / "config.json")]),
                patch.object(sampler, "candidate_score", side_effect=observe_score),
                patch.object(sampler, "pick_weighted", side_effect=choose),
                patch.object(sampler, "best_cag_walk", return_value=paths[0]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                sampler.main()
            rows = [json.loads(line) for line in (plan / "strategy_assignments.jsonl").read_text().splitlines()]
            summary = json.loads((plan / "strategy_sampling_summary.json").read_text())

        # Check the penalty actually received by every candidate, including
        # distinct CAB records sharing a path and paths sharing a final prefix.
        counts = Counter()
        for index, selected in enumerate(selection):
            if not fallback:
                for record, (cid, penalty) in zip(records, observed[index * len(records):(index + 1) * len(records)]):
                    self.assertEqual(cid, record["conversation_id"])
                    self.assertAlmostEqual(penalty, counts[sequence_key(record["action_trajectory"])] * 0.75)
            source = paths[selected]
            key = sequence_key(source)
            row = rows[index]
            self.assertEqual(row["source_action_trajectory_list"], source)
            self.assertEqual(row["source_action_trajectory"], key)
            self.assertEqual(row["source_action_count"], len(source))
            self.assertEqual(row["source_trajectory_previous_uses"], counts[key])
            self.assertEqual(row["action_count"], len(row["action_trajectory_list"]))
            counts[key] += 1
        self.assertEqual(summary["source_trajectory_counts"], dict(counts))
        self.assertEqual(summary["unique_source_action_trajectories"], len(counts))
        self.assertEqual(sum(summary["source_trajectory_counts"].values()), len(selection))
        return rows

    def test_short_paths_are_penalized_after_extension(self):
        for path in (["A"], ["A", "B"]):
            with self.subTest(path=path):
                rows = self.run_planner([path], [0, 0, 0], {
                    "short_path_extension_threshold": 2,
                    "short_path_extension_min_turns": 6,
                })
                self.assertTrue(all(row["path_extension_applied"] and row["action_count"] == 6 for row in rows))

    def test_long_paths_are_penalized_after_truncation(self):
        rows = self.run_planner([[f"A{i}" for i in range(18)]], [0, 0, 0])
        self.assertTrue(all(row["action_count"] == 15 for row in rows))

    def test_randomized_lengths_share_original_identity(self):
        rows = self.run_planner([[f"A{i}" for i in range(12)]], [0, 0, 0], {
            "randomize_action_count": True, "min_sampled_action_count": 4,
        })
        self.assertTrue(any(row["action_count"] < 12 for row in rows))

    def test_unchanged_paths_keep_existing_penalty(self):
        self.run_planner([["A", "B", "C"]], [0, 0, 0])

    def test_same_source_sequence_shares_count_across_ids_and_attempts(self):
        self.run_planner([["A"], ["A"]], [0, 1, 0], {
            "short_path_extension_threshold": 2,
            "short_path_extension_min_turns": 6,
        }, attempts=["Swearing", "Break Character", "Swearing"])

    def test_distinct_sources_with_same_final_path_have_separate_counts(self):
        prefix = [f"A{i}" for i in range(15)]
        rows = self.run_planner([prefix + ["B"], prefix + ["C"]], [0, 1, 0, 1])
        self.assertEqual(rows[0]["action_trajectory_list"], rows[1]["action_trajectory_list"])

    def test_fallback_preserves_pre_extension_walk(self):
        rows = self.run_planner([["A", "B"]], [0, 0], {
            "short_path_extension_threshold": 2,
            "short_path_extension_min_turns": 6,
        }, fallback=True)
        self.assertTrue(all(row["fallback_cag_walk"] for row in rows))


if __name__ == "__main__":
    unittest.main()
