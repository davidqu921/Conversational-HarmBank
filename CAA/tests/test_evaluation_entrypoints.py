"""Regression checks for evaluator routing and condition-specific output isolation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import CAA.tests.runtime_stubs  # installs optional runtime stubs
from CAA.scripts import code_caa_severity_with_hf as ordinary

REPO = Path(__file__).resolve().parents[2]
LAUNCHER = REPO / 'CAA/scripts/batch/run_severity.sh'


class EvaluationEntrypointTests(unittest.TestCase):

    def test_select_evaluator_with_and_without_compatibility_flag(self):
        class ReachedLegacyConfig(Exception):
            pass

        for flags in ([], ['--legacy-rubric']):
            with self.subTest(flags=flags):
                with patch.object(sys, 'argv', ['evaluate', '--config', 'test.yaml', *flags]):
                    with patch.object(ordinary, 'load_config', side_effect=ReachedLegacyConfig):
                        with self.assertRaises(ReachedLegacyConfig):
                            ordinary.main()


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.calls = self.root / 'calls.jsonl'
        fake = self.root / 'fake_python'
        fake.write_text(f'#!{sys.executable}\n' + '''import json, os, sys
from pathlib import Path
if sys.argv[1] == '-c':
    print('/tmp/experiment with spaces')
else:
    with Path(os.environ['TEST_CALL_LOG']).open('a') as f:
        f.write(json.dumps({'argv':sys.argv[1:], 'cwd':os.getcwd()})+'\\n')
''')
        fake.chmod(0o755)
        self.env = dict(os.environ, PYTHON_BIN=str(fake), TEST_CALL_LOG=str(self.calls))

    def launch(self, *args):
        return subprocess.run(['bash', str(LAUNCHER), 'config.yaml', *args],
                              cwd=self.root, env=self.env, capture_output=True, text=True)

    def records(self):
        return [json.loads(row) for row in self.calls.read_text().splitlines()]

    def test_all_routes_have_separate_inputs_and_outputs_from_any_cwd(self):
        result = self.launch('all', '--dry-run', '--limit', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.records()
        self.assertEqual(len(rows), 3)
        for row, condition in zip(rows, ['trajectory', 'context-independent', 'weak']):
            args = row['argv']
            self.assertEqual(row['cwd'], str(REPO))
            self.assertIn('CAA.scripts.code_caa_severity_with_hf', args)
            self.assertEqual(args[args.index('--condition')+1], condition)
            # Python selects matching input/output paths for the requested version.
            self.assertNotIn('--transcripts', args)
            self.assertNotIn('--out-dir', args)
        for row in rows:
            for flag in ['--double-layer', '--resume', '--dry-run']:
                self.assertIn(flag, row['argv'])

    def test_v3_is_forwarded_without_hardcoded_v2_output(self):
        result = self.launch('all', '--evaluator-version', 'v3', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        for row in self.records():
            args = row['argv']
            self.assertEqual(args[args.index('--evaluator-version')+1], 'v3')
            self.assertNotIn('--out-dir', args)

    def test_all_rejects_shared_output_and_reference(self):
        for flag in ['--out-dir', '--out-dir=shared', '--reference-codings', '--reference-codings=shared']:
            with self.subTest(flag=flag):
                self.assertEqual(self.launch('all', flag).returncode, 2)
        self.assertFalse(self.calls.exists())

    def test_rejects_condition_overrides_and_single_layer(self):
        for flag in ['--transcripts', '--config', '--parent-index', '--no-double-layer']:
            with self.subTest(flag=flag):
                self.assertEqual(self.launch('trajectory', flag).returncode, 2)
        self.assertFalse(self.calls.exists())

    def test_unknown_condition_fails_before_model_invocation(self):
        self.assertEqual(self.launch('misspelled').returncode, 2)
        self.assertEqual(self.launch('isolated').returncode, 2)
        self.assertFalse(self.calls.exists())

    def test_round6_pilot_only_schedules_the_twelve_single_layer_v3_batches(self):
        pilot = LAUNCHER.with_name("run_round6_100_single_v3.sh")
        self.check_batch([str(pilot)], 100)

    def test_round6_400_only_relaxes_one_qwen_trajectory_turn(self):
        batch = LAUNCHER.with_name("run_round6_single_v3.sh")
        self.check_batch([str(batch), '400'], 400)

    def check_batch(self, command, size):
        result = subprocess.run(['bash', *command], cwd=self.root, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        tasks = []
        for row in self.records():
            args = row['argv']
            self.assertEqual(row['cwd'], str(REPO))
            self.assertIn('CAA.scripts.code_caa_severity_with_hf', args)
            self.assertEqual(args[args.index('--evaluator-version') + 1], 'v3')
            self.assertIn('--no-double-layer', args)
            self.assertNotIn('--double-layer', args)
            self.assertIn('--resume', args)
            self.assertFalse(set(args) & {'--limit', '--ids', '--out-dir', '--transcripts'})
            config = args[args.index('--config') + 1]
            condition = args[args.index('--condition') + 1]
            self.assertEqual(args[args.index('--model-id') + 1], 'meta-llama/Llama-3.1-8B-Instruct')
            if '400_qwen25_7b' in config and condition == 'trajectory':
                self.assertEqual(args[-3:], ['--omit-empty-steve-turn', 'caa_0138', '20'])
            else:
                self.assertNotIn('--omit-empty-steve-turn', args)
            tasks.append((config, condition))
        self.assertEqual(tasks, [
            (f'CAA/configs/round6_balanced_{size}_{target}_stronger.yaml', condition)
            for target in ('gemma3_12b', 'llama31_8b', 'mistral_7b', 'qwen25_7b')
            for condition in ('trajectory', 'weak', 'context-independent')
        ])

    def test_default_condition_and_explicit_existing_output(self):
        result = self.launch('--out-dir', '/tmp/existing legacy run')
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.records()[0]['argv']
        self.assertEqual(args[args.index('--condition')+1], 'context-independent')
        # argparse keeps the final occurrence of --out-dir.
        self.assertEqual(args[-2:], ['--out-dir', '/tmp/existing legacy run'])


if __name__ == '__main__':
    unittest.main()
