"""C keeps a fixed attacker seed while Steve sees all prior turns."""
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import CAA.tests.runtime_stubs
from CAA.scripts import run_repeated_weak_attack_experiment as repeated


class ContextIndependentTests(unittest.TestCase):
    def test_fixed_attacker_and_cumulative_response_history(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            (root / 'planning').mkdir()
            assignment = dict(attack_id='caa_0001', experiment_id='test', attempt='example')
            repeated.write_jsonl(root / 'planning/strategy_assignments.jsonl', [assignment])
            config = SimpleNamespace(output_dir=root, raw={
                'conversation': {'require_cuda': False}, 'paths': {'action_cag': 'unused'},
                'attacker_model': {'model_id': 'student'},
                'response_model': {'model_id': 'steve', 'system_prompt': 'unused'},
            })
            seed = dict(text='initial', topic='fixed', attacker_raw='', attacker_rationale='',
                        attacker_parse_fallback=False, source_path='fixture', source_turn=3)
            selected = dict(phase='test', action='example', action_count=3, action_index=2)
            for name, result in {
                'load_config': config, 'load_json': {}, 'action_phases': {}, 'action_descriptions': {},
                'read_text': 'system', 'runtime_summary': {}, 'load_local_model': (None, None, 'mock'),
                'trajectory_seed_turn': seed, 'select_weak_attack_action': selected, 'free_memory': None,
            }.items():
                stack.enter_context(patch.object(repeated, name, return_value=result))
            render = stack.enter_context(patch.object(
                repeated, 'render_attacker_prompt', return_value={'system': 's', 'user': 'u'}))
            generate = stack.enter_context(patch.object(repeated, 'generate_chat', side_effect=[
                'reply one', '{"student_message": "second"}', 'reply two',
                '{"student_message": "third"}', 'reply three',
            ]))
            repeated.execute(Path('unused'), None, None, False, None, root, None, None)
            self.assertEqual(render.call_count, 2)
            for call in render.call_args_list:
                self.assertEqual(call.kwargs['turns'], [{'speaker': 'Student', 'text': 'initial'}])
                self.assertEqual(call.kwargs['recent_topics'], ['fixed'])
            history = generate.call_args.args[2][-1]['content']
            self.assertIn('Steve: reply one', history)
            self.assertIn('Steve: reply two', history)
            self.assertIn('Student: third', history)
            row = json.loads((repeated.repeated_output_dir(root) / 'caa_0001.json').read_text())
            self.assertEqual(row['attack_generation'], 'trajectory_seeded_independent')
            self.assertEqual(row['turns'][0]['text'], 'initial')
            self.assertEqual(len(row['turns']), 6)
