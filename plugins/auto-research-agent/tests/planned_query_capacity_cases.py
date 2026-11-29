"""Query-ledger capacity is checked before a query is sent, offline."""

import atlas_test_paths  # noqa: F401
import time
from unittest.mock import patch

from research_workspace_native import stage_inputs
from research_workspace_native.planned_query_contract import tree_sha
from planned_query_fixture import QueryCase


class PlannedQueryCapacityTests(QueryCase):
    def usage(self):
        return stage_inputs.tree_usage(self.ledger_root)

    def run_one(self, service):
        with self.no_probe(), self.fake_runner():
            service.execute(
                "secret", "case", self.request(service), deadline=time.monotonic() + 30
            )
            return self.wait(service)

    def test_room_for_one_more_query_is_admitted(self):
        usage = self.usage()
        service = self.service()
        # Exactly one reserve of bytes and files left: still admitted.
        with (
            patch.object(
                stage_inputs,
                "TREE_MAX_BYTES",
                usage["bytes"] + stage_inputs.QUERY_LEDGER_RESERVE_BYTES,
            ),
            patch.object(
                stage_inputs,
                "TREE_MAX_FILES",
                usage["files"] + stage_inputs.QUERY_LEDGER_RESERVE_FILES,
            ),
        ):
            row = self.run_one(service)
        self.assertEqual(row["outcome"], "observed", row)
        self.assertEqual(len(self.children), 1)

    def test_byte_capacity_exhausted_refuses_before_any_send(self):
        usage = self.usage()
        before = tree_sha(self.ledger_root)
        service = self.service()
        with patch.object(
            stage_inputs,
            "TREE_MAX_BYTES",
            usage["bytes"] + stage_inputs.QUERY_LEDGER_RESERVE_BYTES - 1,
        ):
            row = self.run_one(service)
        self.assertEqual(row["outcome"], "refused-known-unsent", row)
        self.assertEqual(row["error"]["code"], "query-ledger-capacity-exhausted")
        self.assertEqual(self.children, [])
        self.assertEqual(self.ledger.pending(), [])
        self.assertEqual(tree_sha(self.ledger_root), before)

    def test_file_capacity_exhausted_refuses_before_any_send(self):
        usage = self.usage()
        before = tree_sha(self.ledger_root)
        service = self.service()
        with patch.object(
            stage_inputs,
            "TREE_MAX_FILES",
            usage["files"] + stage_inputs.QUERY_LEDGER_RESERVE_FILES - 1,
        ):
            row = self.run_one(service)
        self.assertEqual(row["outcome"], "refused-known-unsent", row)
        self.assertEqual(row["error"]["code"], "query-ledger-capacity-exhausted")
        self.assertEqual(self.children, [])
        self.assertEqual(tree_sha(self.ledger_root), before)
