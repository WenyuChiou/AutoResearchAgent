"""/v7-case.json says whether the Stage 1 progression route exists, so the page does not ask for a route that is not there."""

# ruff: noqa: E402 -- the plugin and Wiki use repository-local imports.
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PLUGIN = REPO / "plugins" / "auto-research-agent"
sys.path[:0] = [str(HERE), str(PLUGIN / "cli"), str(PLUGIN / "tests")]

import run_v7
import run_v9
import run_v9_progression


class ProgressionMetaTests(unittest.TestCase):
    def test_plain_host_metadata_says_the_route_is_not_registered(self):
        args = SimpleNamespace(
            repo=REPO,
            model="x",
            enable_content_model=False,
            stage1_query_runtime=None,
            enable_public_sources=False,
        )
        meta = run_v7.metadata(args, {}, {}, dict(model_calls=0))
        self.assertIs(meta["stage_progression_registered"], False)

    def test_progression_launcher_registers_it_before_the_metadata_is_served(self):
        seen = {}
        meta = dict(run_limits=dict(model_calls=0), harness_inventory_sha256="b" * 64)
        host = SimpleNamespace()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

        def renderer(_host, _assets, served, _project, _atlas):
            seen.update(served)

        def run_main(_rest):
            run_v7.install_renderer(host, {}, meta, None, None)
            return 0

        with (
            mock.patch.object(run_v7, "install_renderer", renderer),
            mock.patch.object(run_v9, "main", run_main),
            mock.patch("wiki_project_progression_http.install_project_progression"),
        ):
            run_v9_progression.main(
                [
                    "--stage-progression-consent",
                    str(directory / "consent.json"),
                    "--stage-progression-consent-sha256",
                    "a" * 64,
                ]
            )
        self.assertIs(seen["stage_progression_registered"], True)


if __name__ == "__main__":
    unittest.main()
