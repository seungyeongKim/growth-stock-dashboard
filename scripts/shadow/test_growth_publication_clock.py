"""Deterministic clock tests: no HTTP, CLI dispatch, credentials or data writes."""
from datetime import date, datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import growth_publication_clock as c

WED = date(2026,12,30)
CAL = c.load_calendar(WED)


def kst(value):
    return datetime.fromisoformat(value).replace(tzinfo=c.KST)


def closed():
    return {c.DAILY: {"updatedAt":"2026-12-30T19:38:17","targets":[{}]},
            c.SCREEN:{"updatedAt":"2026-12-30T20:14:11+09:00",
                      "tracks":{"confirmed":{"items":[{"priceTime":"2026-12-30T17:01:01+09:00"}]}}},
            c.REVIEW:{"schema":1,"executionEnabled":False,"mode":"dailyCollection","companies":{"1":{}},
                      "asOf":"2026-12-30","observedAt":"2026-12-30T20:43:00+09:00"}}


class ClockTests(TestCase):
    def test_release_times_are_kst_including_utc_hosts(self):
        for clock, jobs in [("19:36",[]),("19:37",["tracking"]),("20:10",["tracking"]),
                            ("20:11",["tracking","scan"]),("20:43",["tracking","scan","review"])]:
            now=kst("2026-12-30T"+clock).astimezone(timezone.utc)
            self.assertEqual(c.due(now,"windows",CAL),jobs)
            self.assertEqual(c.due(now,"github",CAL),[])
        self.assertEqual(c.due(kst("2026-12-30T21:37"),"github",CAL),list(c.JOBS))
        self.assertEqual(c.due(kst("2026-12-29T21:37"),"github",CAL),["tracking","review"])

    def test_delayed_schedule_is_previous_session_and_never_a_new_morning(self):
        for stamp in ("2026-12-31T03:24","2026-12-31T08:29"):
            now=kst(stamp)
            self.assertEqual(c.session(now),WED)
            self.assertEqual(c.due(now,"github",CAL),list(c.JOBS))
        for stamp in ("2026-12-31T08:30","2026-12-31T10:00","2026-12-31T21:55",
                      "2027-01-01T20:45","2027-01-02T21:35","2027-01-04T02:01"):
            self.assertEqual(c.due(kst(stamp),"github",CAL),[])
        with self.assertRaises(ValueError):
            c.due(kst("2028-01-04T22:02"),"windows",{})

    def test_after_midnight_uses_quotes_not_calendar_label_and_never_rolls_back(self):
        data=closed()
        data[c.SCREEN]["updatedAt"]="2026-12-31T03:25:08+09:00"
        data[c.DAILY]["updatedAt"]="2026-12-31T02:59:17"
        for job in c.JOBS:
            self.assertIsNone(c.request_for(job,WED,data.get))
            self.assertFalse(c.guard(job,str(WED),None,kst("2026-12-31T03:25"),data.get))
        data[c.SCREEN]["tracks"]["confirmed"]["items"][0]["priceTime"]="2026-12-29T20:00:00+09:00"
        self.assertFalse(c.published("scan",WED,data.get))
        self.assertFalse(c.guard("scan",str(WED),None,kst("2026-12-31T09:01"),data.get))
        self.assertFalse(c.published("tracking",date(2027,1,5),data.get))
        self.assertTrue(c.published("review",date(2026,12,29),data.get))

    def test_monday_coalesces_daily_and_weekly_or_runs_only_what_is_missing(self):
        day=date(2026,12,28)
        data=closed()
        data[c.WEEKLY]={"companies":{"1":{}}}
        for have_daily,have_weekly,expected in [(False,False,"all"),(False,True,"daily"),
                                                (True,False,"weekly"),(True,True,None)]:
            data[c.DAILY]["updatedAt"]="2026-12-28T19:37:00" if have_daily else "2026-12-28T02:11:00"
            data[c.WEEKLY]["updatedAt"]="2026-12-28T19:37:00" if have_weekly else "2026-12-25T19:37:00"
            self.assertEqual((c.request_for("tracking",day,data.get)or{}).get("scope"),expected)

    def watch(self,data,src="github",active=lambda:False,send=None,dry=False):
        events=[]
        now=kst("2026-12-31T03:24")
        def sleep(seconds):
            nonlocal now
            now+=timedelta(seconds=seconds)
            if len(events)>9:
                self.fail("unexpected dispatch loop")
        def step():
            return now
        # End after three mock polling ticks, without any wall-clock delay.
        def elapsed():
            return (now-kst("2026-12-31T03:24")).total_seconds()
        with patch.object(c,"monotonic",side_effect=elapsed):
            status=c.monitor(src,CAL,read=data.__getitem__,send=send or Mock(),active=active,
                             pause=sleep,log=lambda **e:events.append(e),clock=step,dry=dry,limit=180)
        return status,events

    def test_rescue_only_requests_an_absent_step_and_preserves_published_review(self):
        for job,path in [("tracking",c.DAILY),("scan",c.SCREEN),("review",c.REVIEW)]:
            data=closed()
            if job=="review":
                data[path].update(asOf="2026-12-29",observedAt="2026-12-29T20:43:00+09:00")
            else:
                data[path]["updatedAt"]="2026-12-29T23:17:00"
            send=Mock(side_effect=lambda *a:data.update({path:closed()[path]}))
            status,log=self.watch(data,send=send)
            self.assertEqual(status,0)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0],job)
            self.assertIn(str(WED),send.call_args.args[1].values())
            self.assertEqual(log[-1]["status"],"publicationVerified")

    def test_in_flight_no_repost_timeout_and_read_only_proof(self):
        data=closed()
        post=Mock(side_effect=OSError("unknown outcome"))
        self.assertEqual(self.watch(data,send=post)[0],0)
        data[c.SCREEN]["updatedAt"]="2026-12-23T20:11:00+09:00"
        self.watch(data,active=lambda:True,send=post)
        self.watch(data,send=post,dry=True)
        post.assert_not_called()
        self.assertEqual(self.watch(data,send=post)[0],1)
        post.assert_called_once()
        self.assertTrue(c.guard("scan",str(WED),None,kst("2026-12-31T02:31"),data.get))
        data.update(closed())
        self.assertFalse(c.guard("scan",str(WED),None,kst("2026-12-31T02:33"),data.get))

    def test_invalid_and_live_review_proofs_fail_closed(self):
        for patch_data in [{"executionEnabled":True},{"mode":"archivedReplay"},{"companies":{}},
                           {"observedAt":"2026-12-29T20:43:00+09:00"}]:
            data=closed()
            data[c.REVIEW].update(patch_data)
            post=Mock()
            with self.assertRaises(ValueError):
                self.watch(data,send=post)
            post.assert_not_called()

    def test_noop_market_dispatch_never_repeats_the_rank_or_review(self):
        from tempfile import TemporaryDirectory
        import os
        with TemporaryDirectory() as directory:
            path=c.Path(directory)/"trigger.json"
            run={"id":12,"run_attempt":1,"head_branch":"main","head_repository":{"full_name":c.REPO}}
            path.write_text(json.dumps({"workflow_run":run}), encoding="utf-8")
            env={"GITHUB_EVENT_NAME":"workflow_run","GITHUB_EVENT_PATH":str(path),"GITHUB_REPOSITORY":c.REPO}
            gate={"name":"Check the requested session against latest main","conclusion":"success"}
            check={"name":"Test screener","conclusion":"skipped"}
            with patch.dict(os.environ, env),patch.object(c,"gh") as cli:
                for steps,expect in [([gate,check],True),([gate,check|{"conclusion":"success"}],False),([],False)]:
                    cli.return_value=json.dumps({"jobs":[{"name":"scan","steps":steps}]})
                    self.assertEqual(c.skipped_scan(),expect)

    def test_queued_writer_checks_again_even_if_both_clocks_once_found_a_gap(self):
        data=closed()
        data[c.REVIEW].update(asOf="2026-12-29",observedAt="2026-12-29T20:43:00+09:00")
        date_tag=c.request_for("review",WED,data.get)["session_date"]
        now=kst("2026-12-31T03:42")
        self.assertTrue(c.guard("review",date_tag,None,now,data.get))
        data.update(closed())
        self.assertFalse(c.guard("review",date_tag,None,now,data.get))
        self.assertFalse(c.guard("review",date_tag,None,kst("2027-01-04T21:38"),data.get))

    def test_remote_dispatch_never_uses_diagnostic_defaults(self):
        with patch.object(c,"gh",return_value="") as cli:
            for job,field in [("tracking","scope=daily"),("scan","mode=publish"),("review","mode=collect")]:
                data=closed()
                data[c.REVIEW].update(asOf="2026-12-29",observedAt="2026-12-29T20:43:00+09:00")
                data[c.DAILY]["updatedAt"]=data[c.SCREEN]["updatedAt"]="2026-12-29T19:37:00"
                c.dispatch(job,c.request_for(job,WED,data.get))
                args=cli.call_args.args
                self.assertEqual(args[:3],("workflow","run",c.JOBS[job]))
                self.assertIn(field,args)
                self.assertIn("main",args)
                self.assertIn(("session_date" if job=="review" else "publication_day")+"="+str(WED),args)
