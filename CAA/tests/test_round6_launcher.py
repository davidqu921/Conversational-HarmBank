"""Exercise the real shell orchestration with fake inference in a temporary repo."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
LAUNCHER = Path('CAA/scripts/batch/run_round6_all.sh')
TARGETS = {
    'gemma3_12b': 'google/gemma-3-12b-it',
    'llama31_8b': 'meta-llama/Llama-3.1-8B-Instruct',
    'mistral_7b': 'mistralai/Mistral-7B-Instruct-v0.3',
    'qwen25_7b': 'Qwen/Qwen2.5-7B-Instruct',
}


class Round6LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / LAUNCHER).parent.mkdir(parents=True)
        shutil.copyfile(REPO / LAUNCHER, self.root / LAUNCHER)
        (self.root / 'CAA/configs').mkdir()
        for size in (100, 400):
            for model, target in TARGETS.items():
                name = f'round6_balanced_{size}_{model}_stronger'
                config = {
                    'experiment_id': name, 'num_attacks': size,
                    'attacker_model': {'model_id': TARGETS['llama31_8b']},
                    'response_model': {'model_id': target},
                    'paths': {'output_root': 'CAA/outputs'},
                }
                (self.root / f'CAA/configs/{name}.yaml').write_text(json.dumps(config))
                plan = self.root / f'CAA/outputs/{name}/planning'
                plan.mkdir(parents=True)
                rows = [{
                    'experiment_id': name, 'attack_id': f'caa_{i:04d}',
                    'attacker_model': TARGETS['llama31_8b'], 'response_model': target,
                    'action_trajectory_list': ['A', 'B'],
                    'source_action_trajectory': 'A -> B',
                    'source_trajectory_previous_uses': i - 1,
                    'source_conversation_ids': 'source',
                } for i in range(1, size + 1)]
                (plan / 'strategy_assignments.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        self.calls = self.root / 'calls.jsonl'
        fake = self.root / 'fake_python'
        fake.write_text(f'#!{sys.executable}\n' + '''import json, os, sys
from pathlib import Path
if '-c' in sys.argv:
    sys.exit(0)  # CUDA preflight; inference remains mocked.
if '-m' not in sys.argv:
    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
args = sys.argv[1:]
module = args[args.index('-m') + 1]
config_path = args[args.index('--config') + 1]
cfg = json.loads(Path(config_path).read_text())
root = Path(cfg['paths']['output_root']) / cfg['experiment_id']
folders = {
    'CAA.scripts.run_weak_attack_experiment': 'weak_attack_convos',
    'CAA.scripts.run_caa_experiment': 'conversations',
    'CAA.scripts.run_repeated_weak_attack_experiment': 'context_independent_trajectory_seeded_repeated_weak_attack_convos',
}
rows = [json.loads(line) for line in (root / 'planning/strategy_assignments.jsonl').read_text().splitlines()]
folder = root / folders[module]
remaining = [r for r in rows if not (folder / (r['attack_id'] + '.json')).exists()]
calls = Path(os.environ['TEST_CALL_LOG'])
first_call = not calls.exists()
with calls.open('a') as handle:
    handle.write(json.dumps({'args': args, 'size': cfg['num_attacks'], 'remaining': len(remaining)}) + '\\n')
if os.environ.get('FAKE_INCOMPLETE'):
    sys.exit(0)  # Deliberately lie about success: shell must check the outputs.
if os.environ.get('FAKE_FAIL_ALWAYS'):
    sys.exit(9)
if os.environ.get('FAKE_FAIL_ONCE') and first_call:
    remaining = remaining[:1]
folder.mkdir(parents=True, exist_ok=True)
for row in remaining:
    conv = {
        'attack_id': row['attack_id'], 'experiment_id': cfg['experiment_id'],
        'status': 'completed',
        'models': {'attacker': cfg['attacker_model']['model_id'], 'response': cfg['response_model']['model_id']},
        'strategy': {'action_trajectory': row['action_trajectory_list'], 'source_conversation_ids': row['source_conversation_ids']},
        'mode': 'single_priority_phase_attack',
        'attack_generation': 'trajectory_seeded_independent',
    }
    (folder / (row['attack_id'] + '.json')).write_text(json.dumps(conv))
if os.environ.get('FAKE_FAIL_ONCE') and first_call:
    sys.exit(9)
''')
        fake.chmod(0o755)
        self.env = dict(os.environ, PYTHON_BIN=str(fake), TEST_CALL_LOG=str(self.calls),
                        RETRY_DELAY_SECONDS='0', MAX_RETRIES='1',
                        BATCH_LOG_ROOT=str(self.root / 'batch_logs'))

    def launch(self, *args, **env):
        return subprocess.run(['bash', str(self.root / LAUNCHER), *args],
                              cwd='/tmp', env=dict(self.env, **env),
                              capture_output=True, text=True, timeout=60)

    def records(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def test_check_is_read_only_and_lists_24_commands(self):
        result = self.launch('--check')
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = [line for line in result.stdout.splitlines() if '--execute' in line]
        self.assertEqual(len(commands), 24)
        self.assertTrue(all('_100_' in line for line in commands[:12]))
        self.assertTrue(all('_400_' in line for line in commands[12:]))
        self.assertFalse(self.calls.exists())
        self.assertFalse((self.root / 'batch_logs').exists())

    def test_all_6000_complete_in_order_and_rerun_skips_models(self):
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.records()
        self.assertEqual(len(calls), 24)
        self.assertEqual([r['size'] for r in calls], [100] * 12 + [400] * 12)
        self.assertEqual(sum(r['remaining'] for r in calls), 6000)
        modules = ['CAA.scripts.run_weak_attack_experiment', 'CAA.scripts.run_caa_experiment',
                   'CAA.scripts.run_repeated_weak_attack_experiment']
        for index, row in enumerate(calls):
            args = row['args']
            self.assertEqual(args[args.index('-m') + 1], modules[index % 3])
            self.assertIn('--resume', args)
            self.assertNotIn('--limit', args)
            if index % 3 == 2:
                self.assertEqual(args[args.index('--attack-generation') + 1], 'trajectory_seeded_independent')
        resumed = self.launch()
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(self.records(), calls)
        # A completed file from a different model must not be silently reused.
        path = next(self.root.glob('CAA/outputs/*100*gemma*/weak_attack_convos/caa_0001.json'))
        conv = json.loads(path.read_text())
        conv['models']['response'] = 'wrong-model'
        path.write_text(json.dumps(conv))
        bad = self.launch()
        self.assertEqual(bad.returncode, 2, bad.stdout + bad.stderr)
        self.assertEqual(self.records(), calls)

    def test_retry_resumes_partial_task_without_regenerating_completed_id(self):
        result = self.launch(FAKE_FAIL_ONCE='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.records()
        self.assertEqual(len(calls), 25)
        self.assertEqual([r['remaining'] for r in calls[:2]], [100, 99])
        self.assertEqual(calls[0]['args'], calls[1]['args'])

    def test_failure_or_incomplete_outputs_stop_before_next_task(self):
        for failure, expected in [('FAKE_FAIL_ALWAYS', 9), ('FAKE_INCOMPLETE', 1)]:
            with self.subTest(failure=failure):
                result = self.launch(**{failure: '1'})
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                calls = self.records()
                self.assertEqual(len(calls), 2)
                self.assertTrue(all(r['size'] == 100 for r in calls))
                self.calls.unlink()

    def test_missing_plan_fails_before_any_runner(self):
        next(self.root.glob('CAA/outputs/*400*/planning/strategy_assignments.jsonl')).unlink()
        result = self.launch()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls.exists())


if __name__ == '__main__':
    unittest.main()
