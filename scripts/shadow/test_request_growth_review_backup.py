import importlib
import unittest


backup = importlib.import_module("request-growth-review-backup")


class BackupDecision(unittest.TestCase):
    day = "2026-12-15"
    older = {"asOf": "2026-12-14", "mode": "dailyCollection", "executionEnabled": False, "schema": 1}

    def test_no_duplicate_when_current_is_published_or_any_job_running(self):
        self.assertEqual(backup.decide(self.older | {"asOf": self.day}, [], self.day), "alreadyPublished")
        self.assertEqual(backup.decide(self.older, [{"status": "queued", "event": "schedule"}], self.day),
                         "workflowActive")

    def test_dated_dispatch_is_attempted_only_once(self):
        dated = {"event": "workflow_dispatch", "displayTitle": f"Daily growth valuation review for {self.day}",
                 "status": "completed"}
        self.assertEqual(backup.decide(self.older, [dated], self.day), "datedRunAlreadyRequested")
        self.assertEqual(backup.decide(self.older, [dated | {"event": "schedule"}], self.day), "dispatch")

    def test_replay_is_not_a_published_daily_collection(self):
        feed = self.older | {"asOf": self.day, "mode": "archivedVerification"}
        self.assertEqual(backup.decide(feed, [], self.day), "dispatch")
        with self.assertRaises(ValueError):
            backup.decide(feed | {"executionEnabled": True}, [], self.day)
