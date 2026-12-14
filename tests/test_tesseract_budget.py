import threading
import time
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

from audit_core.extraction.tesseract_budget import (
    OcrBackpressureState,
    TesseractBudgetCancelled,
    TesseractProcessBudget,
)
from audit_core.extraction.tesseract_runner import run_tesseract


class TesseractProcessBudgetTests(unittest.TestCase):
    def test_budget_is_fifo_and_limits_active_processes(self):
        budget = TesseractProcessBudget(capacity=1)
        order = []
        started = threading.Event()
        release = threading.Event()

        def hold():
            with budget.acquire():
                order.append("first")
                started.set()
                release.wait(2)

        first = threading.Thread(target=hold)
        first.start()
        self.assertTrue(started.wait(1))

        def wait_for_slot():
            with budget.acquire():
                order.append("second")

        second = threading.Thread(target=wait_for_slot)
        second.start()
        time.sleep(0.05)
        self.assertEqual(["first"], order)
        self.assertEqual(1, budget.snapshot()["waiting_processes"])
        release.set()
        first.join(1)
        second.join(1)
        self.assertEqual(["first", "second"], order)
        self.assertEqual(0, budget.snapshot()["active_processes"])

    def test_waiting_for_budget_can_be_cancelled(self):
        budget = TesseractProcessBudget(capacity=1)
        release = threading.Event()

        def hold():
            with budget.acquire():
                release.wait(2)

        holder = threading.Thread(target=hold)
        holder.start()
        while budget.snapshot()["active_processes"] != 1:
            time.sleep(0.01)
        with self.assertRaises(TesseractBudgetCancelled):
            with budget.acquire(cancel=lambda: True):
                pass
        release.set()
        holder.join(1)

    def test_backpressure_enters_global_cooldown(self):
        now = [100.0]
        state = OcrBackpressureState(
            timeout_threshold=2, aggregation_window_seconds=60,
            cooldown_seconds=30, clock=lambda: now[0],
        )
        state.record_timeout()
        state.record_timeout()
        self.assertEqual(30, state.cooldown_remaining())
        now[0] += 31
        self.assertEqual(0, state.cooldown_remaining())


class TesseractRunnerTests(unittest.TestCase):
    def test_budget_wait_is_not_counted_as_process_timeout(self):
        budget = TesseractProcessBudget(capacity=1)
        release = threading.Event()
        acquired = threading.Event()

        def hold():
            with budget.acquire():
                acquired.set()
                release.wait(2)

        holder = threading.Thread(target=hold)
        holder.start()
        self.assertTrue(acquired.wait(1))

        def fake_run(*args, **kwargs):
            time.sleep(0.02)
            return CompletedProcess(args[0], 0, stdout=b"ok", stderr=b"")

        with patch("audit_core.extraction.tesseract_runner.subprocess.run", fake_run):
            result_box = {}

            def run_waiting():
                result_box["result"] = run_tesseract(
                    ["tesseract"], payload=b"input", timeout=0.05,
                    process_budget=budget,
                )

            worker = threading.Thread(target=run_waiting)
            worker.start()
            time.sleep(0.1)
            release.set()
            holder.join(1)
            worker.join(1)

        result = result_box["result"]
        self.assertTrue(result.ok)
        self.assertGreaterEqual(result.budget_wait_seconds, 0.05)
        self.assertLess(result.duration_seconds, 0.05)


if __name__ == "__main__":
    unittest.main()
