import importlib
from datetime import datetime, timedelta
import unittest
from unittest.mock import Mock


backup = importlib.import_module("request-growth-review-backup")


class BackupDecision(unittest.TestCase):
    day = "2026-12-15"
    older = {"asOf": "2026-12-14", "mode": "dailyCollection", "executionEnabled": False, "schema": 1}
    now = datetime.fromisoformat("2026-12-15T21:35:00+09:00")

    def test_wednesday_recovers_only_a_missing_publication_and_request(self):
        import json
        now = datetime.fromisoformat("2026-12-30T21:35:00+09:00")
        run = {"createdAt":"2026-12-23T17:52:44Z","event":"schedule","status":"completed",
               "displayTitle":"Market growth discovery"}
        prior="2026-12-24T02:52:58+09:00"
        def check(rows, stamp=prior, dry=False, clock=now):
            cli=Mock(side_effect=[json.dumps(rows), stamp, ""])
            result=backup.check_weekly_scan(clock,dry_run=dry,cli=cli)
            return result,[c.args[:2] for c in cli.call_args_list if c.args[0]=="workflow"]
        self.assertEqual(check([run]),("scanRequested",[("workflow","run")]))
        self.assertEqual(check([run],dry=True),("wouldDispatchScan",[]))
        self.assertEqual(check([run],clock=now+timedelta(days=1)),("outsideScanWindow",[]))
        self.assertEqual(check([run],clock=now.replace(hour=20)),("outsideScanWindow",[]))
        self.assertEqual(check([run],"2026-12-30T20:15:00+09:00"),("scanAlreadyPublished",[]))
        self.assertEqual(check([run|{"status":"queued"}]),("scanActive",[]))
        today=run|{"createdAt":"2026-12-30T11:15:00Z","event":"workflow_dispatch"}
        self.assertEqual(check([today]),("scanAlreadyAttempted",[]))
        self.assertEqual(check([today|{"displayTitle":"Growth industry read-only diagnostic"}],dry=True),
                         ("wouldDispatchScan",[]))
        for rows, stamp in [([],prior),([run],"unavailable"),([run],"2026-12-30T20:11:00")]:
            with self.assertRaises((ValueError,TypeError)):
                check(rows,stamp)

    def dated(self, conclusion="failure", updated="2026-12-15T21:32:00+09:00"):
        return {"event": "workflow_dispatch", "displayTitle": f"Daily growth valuation review for {self.day}",
                "status": "completed", "conclusion": conclusion, "updatedAt": updated}

    def test_no_duplicate_when_current_is_published_or_any_job_running(self):
        self.assertEqual(backup.decide(self.older | {"asOf": self.day}, [], self.day, self.now), "alreadyPublished")
        self.assertEqual(backup.decide(self.older, [{"status": "queued", "event": "schedule"}], self.day, self.now),
                         "workflowActive")

    def test_failed_or_nonpublishing_dated_dispatch_can_retry_once(self):
        dated = self.dated()
        self.assertEqual(backup.decide(self.older, [dated], self.day, self.now), "retry")
        self.assertEqual(backup.decide(self.older, [dated, self.dated("success")], self.day, self.now), "attemptLimitReached")
        self.assertEqual(backup.decide(self.older, [self.dated("success", self.now.isoformat())], self.day, self.now),
                         "workflowSettling")
        self.assertEqual(backup.decide(self.older, [dated | {"event": "schedule"}], self.day, self.now), "dispatch")

    def run_monitor(self, read, dispatch, **options):
        clock = [self.now]
        events = []

        def pause(seconds):
            clock[0] += timedelta(seconds=seconds)

        exit_code = backup.monitor(clock=lambda: clock[0], read=read, dispatch=dispatch, pause=pause,
                                   emit=events.append, **options)
        return exit_code, [e["status"] for e in events]

    def test_monitor_waits_for_visibility_then_retries_only_until_fresh_feed(self):
        active = self.dated() | {"status": "in_progress", "conclusion": None}
        read = Mock(side_effect=[(self.older, []), (self.older, []), (self.older, [active]),
                                 (self.older, [self.dated()]), (self.older | {"asOf": self.day}, [self.dated("success")])])
        dispatch = Mock(return_value="run")
        self.assertEqual(self.run_monitor(read, dispatch), (0, ["dispatched", "awaitingDispatchVisibility", "workflowActive",
                                                               "retried", "publicationVerified"]))
        self.assertEqual(dispatch.call_count, 2)

    def test_monitor_does_not_repeat_an_unconfirmed_dispatch_and_dry_run_never_writes(self):
        read = Mock(return_value=(self.older, []))
        dispatch = Mock(side_effect=OSError("network"))
        self.assertEqual(self.run_monitor(read, dispatch), (1, ["dispatchUnconfirmed", "awaitingDispatchVisibility",
                                                               "publicationNotVerifiedBeforeDeadline"]))
        dispatch.assert_called_once()
        dispatch.reset_mock()
        self.assertEqual(self.run_monitor(read, dispatch, dry_run=True), (0, ["wouldDispatch"]))
        dispatch.assert_not_called()

    def test_replay_is_not_a_published_daily_collection(self):
        feed = self.older | {"asOf": self.day, "mode": "archivedVerification"}
        self.assertEqual(backup.decide(feed, [], self.day, self.now), "dispatch")
        with self.assertRaises(ValueError):
            backup.decide(feed | {"executionEnabled": True}, [], self.day, self.now)
