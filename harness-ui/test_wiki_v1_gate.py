"""Run the Wiki V1 language and write-gate Node checks in CI (ubuntu, windows, macos).

The CI job runs ``python -m unittest discover -s harness-ui -p "test_*.py"``; the Node checks have no runner of their
own, so this file calls every ``test_wiki_v1_*.cjs`` with ``node``, the way ``test_wiki_shell.py`` calls its check.
They read the shipped modules, use fake DOMs and make no request; ``test_wiki_v1_write_inventory.cjs`` also has a
Playwright part that stays off unless V1_PLAYWRIGHT and V1_ORIGIN are set (no new CI dependency).
"""
from pathlib import Path
import os
import shutil
import subprocess
import unittest

HERE = Path(__file__).resolve().parent
CHECKS = sorted(HERE.glob('test_wiki_v1_*.cjs'))


class WikiV1GateTests(unittest.TestCase):
    def test_the_node_checks_exist(self):
        names = {path.name for path in CHECKS}
        for required in ('test_wiki_v1_text.cjs', 'test_wiki_v1_card_gate.cjs', 'test_wiki_v1_write_inventory.cjs',
                         'test_wiki_v1_write_guard.cjs', 'test_wiki_v1_nested_cards.cjs',
                         'test_wiki_v1_write_flow.cjs', 'test_wiki_v1_trigger_scope.cjs', 'test_wiki_v1_request_snapshot.cjs'):
            self.assertIn(required, names)

    def test_every_wiki_v1_node_check_passes(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node is required for the Wiki V1 checks')
        env = dict(os.environ)
        for name in ('V1_PLAYWRIGHT', 'V1_ORIGIN', 'V1_INVENTORY_OUT'):
            env.pop(name, None)  # CI never needs a browser or a preview server
        for path in CHECKS:
            with self.subTest(check=path.name):
                run = subprocess.run([node, str(path)], capture_output=True, text=True, encoding='utf-8',
                                     timeout=180, env=env, cwd=str(HERE))
                self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-3000:])


if __name__ == '__main__':
    unittest.main()
