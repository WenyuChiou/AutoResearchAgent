"""A run grant revoked during a job is refused at the next snapshot reuse point.

Real run grant, saved authorization receipt and records fixture; the guard is
called directly as the job's admissions would. ``run_adapter.check_permit``
is where a revoked grant takes effect, and reuse points must still call it.
"""

import unittest

from research_workspace_native.session_api import SessionApiError
from test_project_model_run import authorize, setup_case
from test_workspace_project_intake import bound_body

JOB = ("job", "revoked-reuse-job")


class RevokedRunGrantReuseTests(unittest.TestCase):
    def test_revoked_run_grant_is_refused_at_the_next_reuse_point(self):
        with setup_case() as (case, fx, model, issuer, grant, consent, derived, *_):
            ref = fx["ref"]
            body, token = authorize(case, fx, model, consent, derived)
            saved = model.authorize("alice-token", ref, body, run_authorization=token)
            self.assertTrue(saved.get("connected"), saved)
            state = case.intake._load("alice", ref)
            offer = state["model_operations"]["offers"][saved["offer"]["offer_ref"]]
            self.assertIn("run_request", offer["context"])  # a 1.1.0 run permit
            key = (ref, offer["offer_ref"], JOB)

            model._guard(ref, offer, scope=JOB, reuse=False)
            self.assertIn(key, model._snapshot_evidence_cache)
            model._guard(ref, offer, scope=JOB, reuse=True)  # reused while valid

            issuer.revoke(
                "alice-token",
                ref,
                {
                    **bound_body(case.intake.read("alice-token", ref), "revoke"),
                    "grant_ref": grant["grant_ref"],
                    "grant_sha256": grant["grant_sha256"],
                },
            )
            with self.assertRaises(SessionApiError) as refused:
                model._guard(ref, offer, scope=JOB, reuse=True)
            self.assertEqual(refused.exception.code, "stage1-run-grant-revoked")


if __name__ == "__main__":
    unittest.main()
