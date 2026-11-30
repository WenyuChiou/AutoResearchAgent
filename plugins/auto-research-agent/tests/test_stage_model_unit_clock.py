"""StageModel unit clock: deadlines skip local verification measured in a run."""

from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))

from research_workspace_native.process_deadline import SessionLeaseExpired
from research_workspace_native.stage_model import StageModel
from stage1_retrieval import verification_clock
from stage_model_fixtures import StageModelFixture


class FakeMonotonic:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value


class UnitClockTests(unittest.TestCase):
    def setUp(self):
        self.now = FakeMonotonic()
        for target in (
            "research_workspace_native.stage_model.time.monotonic",
            "stage1_retrieval.verification_clock.time.monotonic",
        ):
            patcher = patch(target, self.now)
            patcher.start()
            self.addCleanup(patcher.stop)

    def verify_pass(self, seconds):
        with verification_clock.local_verification(0):
            self.now.value += seconds

    def test_without_meter_it_is_the_raw_clock(self):
        clock = StageModel._unit_clock()
        self.now.value += 5
        self.assertEqual(clock(), 1005.0)

    def test_only_verification_after_the_run_started_is_skipped(self):
        meter = verification_clock.Meter(enforce=False)
        with verification_clock.metering(meter):
            self.verify_pass(3)  # before run(): already in the caller's deadline
            clock = StageModel._unit_clock()
            start = clock()
            self.verify_pass(4)  # during the run: not business time
            self.now.value += 2  # external wait: business time
            self.assertAlmostEqual(clock() - start, 2.0)
            # Inside the enforcing handshake meter the unit keeps its own meter.
            with verification_clock.metering(verification_clock.Meter()):
                self.verify_pass(1)
                self.assertAlmostEqual(clock() - start, 3.0)

    def test_verify_source_deadline_uses_the_given_clock(self):
        model = StageModel.__new__(StageModel)
        model._check_source = lambda: True
        meter = verification_clock.Meter(enforce=False)
        with verification_clock.metering(meter):
            clock = StageModel._unit_clock()
            deadline = time.monotonic() + 10
            # Two measured passes of 6 s: 12 s, exactly the meter allowance
            # (10 s base + 1 s per pass), so all of it is skipped.
            self.verify_pass(6)
            self.verify_pass(6)
            self.assertTrue(model._verify_source(deadline, clock))
            with self.assertRaises(SessionLeaseExpired):
                model._verify_source(deadline)  # raw clock: expired
            self.now.value += 11
            with self.assertRaises(SessionLeaseExpired):
                model._verify_source(deadline, clock)

    def test_skipped_time_is_capped_by_the_meter_allowance(self):
        meter = verification_clock.Meter(enforce=False)
        with verification_clock.metering(meter):
            clock = StageModel._unit_clock()
            start = clock()
            self.verify_pass(30)  # one pass: allowance 11 s
            self.assertAlmostEqual(clock() - start, 19.0)


class UnitClockRunTests(StageModelFixture):
    """A real StageModel.run (real bootstrap, injected channel) under a job meter.

    The broker's admission performs a measured local check of 0.8 s at every
    admission outside the enforcing handshake meter (reserve, spawn, new-session,
    handoff, turn/start), about 4 s in all, against a 3 s unit deadline.
    """

    def run_unit(self):
        job = verification_clock.Meter(enforce=False)
        model = self.model()
        admit = model.admit

        def measured(event):
            if verification_clock.current() is job:
                with verification_clock.local_verification(0):
                    time.sleep(0.8)
            return admit(event)

        model.admit = measured
        with verification_clock.metering(job):
            return model.run(
                "unit-clock", "interpret the controlled sources", time.monotonic() + 3
            )

    def test_measured_admission_checks_do_not_spend_the_unit_deadline(self):
        receipt = self.run_unit()
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertTrue(self.verify(self.instance, receipt)["final_text"])

    def test_raw_unit_clock_would_expire_on_the_same_checks(self):
        # Control: the same run with _unit_clock forced to the raw clock.
        with patch.object(
            StageModel, "_unit_clock", staticmethod(lambda: time.monotonic)
        ):
            receipt = self.run_unit()
        self.assertNotEqual(receipt["status"], "completed", receipt)


if __name__ == "__main__":
    unittest.main()
