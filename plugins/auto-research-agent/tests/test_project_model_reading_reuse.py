"""Run query-owned reading-job scenarios in fresh raw-source test processes.

Each scenario builds a real query-owned project (bootstrap, query, screening,
registered saved source) and runs one reading job, so each gets its own child
process and its own inner timeout.
"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planned_query_raw_runner import run_cases

CASES = "project_model_reading_reuse_cases.ReadingReuseCases."


class ProjectModelReadingReuseTests(unittest.TestCase):
    def test_research_hub_cli_job_and_kept_full_snapshot_points(self):
        run_cases(
            CASES
            + "test_research_hub_cli_job_fits_half_the_pass_bound_with_kept_full_points",
            self,
        )

    def test_plain_manifest_job(self):
        run_cases(
            CASES + "test_plain_manifest_handshake_fits_half_the_pass_bound", self
        )

    def test_replay_cost_leaves_the_permit_window(self):
        run_cases(
            CASES + "test_measured_replay_cost_leaves_the_600_second_permit_window",
            self,
        )

    def test_same_size_ledger_rewrite_refused_at_turn_start(self):
        run_cases(
            CASES + "test_same_size_ledger_rewrite_is_refused_at_turn_start", self
        )

    def test_ordinary_ledger_rewrite_refused_at_the_next_reuse_point(self):
        run_cases(
            CASES + "test_ordinary_ledger_rewrite_is_refused_at_the_next_reuse_point",
            self,
        )

    def test_same_size_materials_rewrite_refused_before_draft_files(self):
        run_cases(
            CASES + "test_same_size_materials_rewrite_is_refused_before_draft_files",
            self,
        )


if __name__ == "__main__":
    unittest.main()
