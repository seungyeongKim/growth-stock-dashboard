"""KST publication policy for a Windows clock and a GitHub rescue clock. No trading API."""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

import growth_krx_calendar as krx

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[2]
REPO = "seungyeongKim/growth-stock-dashboard"
JOBS = {"tracking": "daily-growth-tracking.yml", "scan": "market-growth-discovery.yml",
        "review": "daily-valuation-review.yml"}
WINDOW_END = time(8, 30)
FALLBACK = time(21, 37)
SLOTS = {"tracking": time(19, 37), "scan": time(20, 11), "review": time(20, 43)}
DAILY = "data/daily-growth-tracking.json"
WEEKLY = "data/financial-snapshots.json"
SCREEN = "data/market-growth-scan.json"
REVIEW = "data/daily-valuation-review.json"


def session(now):
    """A late cron belongs to the preceding evening, never the new morning."""
    now = now.astimezone(KST)
    if now.time() < WINDOW_END:
        return now.date() - timedelta(days=1)
    if now.time() >= SLOTS["tracking"]:
        return now.date()
    return None


def due(now, origin, calendar):
    now = now.astimezone(KST)
    target = session(now)
    if not target or (origin == "github" and now.date() == target and now.time() < FALLBACK):
        return []
    state = krx.state(target, calendar)
    if state == "closed":
        return []
    if state != "scheduled":
        raise ValueError("unknownMarketCalendar")
    return [job for job, at in SLOTS.items() if (job != "scan" or target.weekday() == 2)
            and now >= datetime.combine(target, at, KST)]


def local(stamp):
    stamp = datetime.fromisoformat(stamp)
    # The two JS updaters emit a timezone-less Korean civil time.
    return stamp.astimezone(KST) if stamp.tzinfo else stamp.replace(tzinfo=KST)


def published(job, target, read, *, scope=None):
    """Compare complete publications, not an Actions conclusion or an update date alone."""
    start = datetime.combine(target, time(16), KST)
    stop = datetime.combine(target + timedelta(days=1), WINDOW_END, KST)
    if job == "review":
        feed = read(REVIEW)
        if (feed.get("schema") != 1 or feed.get("executionEnabled") is not False or
                feed.get("mode") != "dailyCollection" or not feed.get("companies")):
            raise ValueError("unverifiedReview")
        as_of = date.fromisoformat(feed["asOf"])
        if local(feed["observedAt"]).date() != as_of:
            raise ValueError("reviewSessionMismatch")
        return as_of >= target
    if job == "scan":
        scan = read(SCREEN)
        at = local(scan["updatedAt"])
        if at < start:
            return False
        if at >= stop:
            return True  # a newer publication must not be replaced
        prices = [local(r["priceTime"]) for t in scan["tracks"].values() for r in t["items"]]
        return bool(prices) and all(start <= x <= at and x.date() == target for x in prices)
    if job != "tracking":
        raise ValueError("unknownJob")
    daily = read(DAILY)
    done = bool(daily["targets"]) and local(daily["updatedAt"]) >= start
    if scope == "daily" or (scope is None and target.weekday() != 0):
        return done
    weekly = read(WEEKLY)
    full = bool(weekly["companies"]) and local(weekly["updatedAt"]) >= start
    return full if scope == "weekly" else done and full


def request_for(job, target, read):
    if published(job, target, read):
        return None
    day = target.isoformat()
    if job == "tracking":
        scope = "daily"
        if target.weekday() == 0:
            scope = "weekly" if published(job, target, read, scope="daily") else (
                "daily" if published(job, target, read, scope="weekly") else "all")
        return {"scope": scope, "publication_day": day}
    if job == "scan":
        return {"mode": "publish", "publication_day": day}
    return {"mode": "collect", "session_date": day}


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, check=True, text=True, encoding="utf-8",
                          timeout=50).stdout.strip()


def remote(path):
    # No local checkout or cached data are used to decide that main is missing.
    return json.loads(gh("api", "-H", "Accept: application/vnd.github.raw+json",
                         f"repos/{REPO}/contents/{path}?ref=main"))


def running():
    jobs = json.loads(gh("run", "list", "--repo", REPO, "--branch", "main", "--limit", "60",
                         "--json", "workflowName,status"))
    if not jobs:
        raise ValueError("unconfirmedHistory")
    writers = {"Market growth discovery", "Growth stock tracking", "Daily growth valuation review"}
    return any(j["workflowName"] in writers and j["status"] != "completed" for j in jobs)


def dispatch(job, fields):
    args = [arg for k,v in fields.items() for arg in ("-f", f"{k}={v}")]
    return gh("workflow", "run", JOBS[job], "--repo", REPO, "--ref", "main", *args)


def emit(**event):
    print(json.dumps(event | {"executionEnabled": False}, ensure_ascii=True), flush=True)


def monitor(origin, calendar, *, dry=False, clock=lambda:datetime.now(KST), read=remote, active=running,
            send=dispatch, pause=sleep, limit=32*60, log=emit):
    start = clock().astimezone(KST)
    day = session(start)
    requested = set()
    deadline = monotonic()+limit
    last = None
    while monotonic()<deadline:
        now = clock().astimezone(KST)
        if session(now)!=day or not (jobs:=due(now,origin,calendar)):
            log(status="outsideSessionOrClosed",origin=origin)
            return 0
        cache = {}
        def latest(path):
            if path not in cache:
                cache[path] = read(path)
            return cache[path]
        missing = [(k, options) for k in jobs if (options:=request_for(k,day,latest))]
        if not missing:
            log(status="publicationVerified", session=str(day), origin=origin, verified=jobs)
            return 0
        busy = active()
        left = [k for k,_ in missing]
        state = ("workflowActive" if busy else "missing", tuple(left))
        if state != last:
            log(status=state[0], session=str(day), origin=origin, missing=left,
                verified=[k for k in jobs if k not in left])
            last = state
        if dry:
            return 0
        if not busy and session(clock())==day and monotonic()<deadline:
            # Do not post twice even if the first POST timed out or visibility is delayed.
            next_job = next(((k,f) for k,f in missing if k not in requested), None)
            if next_job:
                k, fields = next_job
                requested.add(k)
                try:
                    link=send(k,fields)
                    log(status="requested", job=k, session=str(day), run=link,origin=origin)
                except (subprocess.SubprocessError, OSError):
                    log(status="dispatchUnconfirmed", job=k,session=str(day),origin=origin)
            elif deadline-monotonic() < 60:
                break
        pause(60)
    log(status="publicationUnconfirmed", session=str(day),origin=origin)
    return 1


def guard(job, requested, scope, now, read):
    """Second check under the existing writer lock, on a fresh main checkout."""
    target = date.fromisoformat(requested)
    return session(now)==target and job in due(now,"windows",load_calendar(target)) and not published(
        job, target, read, scope=scope)


def load_calendar(day):
    with Path(__file__).with_name("growth-publication-calendar.json").open(encoding="utf-8") as stream:
        calendar=json.load(stream)
    krx.validate(calendar)
    if day and day.weekday()<5 and str(day.year) not in calendar:
        calendar[str(day.year)] = krx.fetch(day.year, datetime.now(KST))
    return calendar


def skipped_scan():
    """A successful no-op scan must not replay the previous rank sample or follow-up."""
    if os.getenv("GITHUB_EVENT_NAME") != "workflow_run":
        return False
    event=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    run=event["workflow_run"]
    if (run["head_repository"]["full_name"]!=os.environ["GITHUB_REPOSITORY"] or
            run["head_branch"]!="main" or type(run["id"]) is not int or type(run["run_attempt"]) is not int):
        raise ValueError("unknownUpstream")
    jobs=json.loads(gh("api", f"repos/{REPO}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs"))["jobs"]
    steps=[step for job in jobs if job["name"]=="scan" for step in job["steps"]]
    # Older successful runs have no guard; the original timestamp and hash checks still apply.
    return (any(step["name"]=="Check the requested session against latest main" and
                step["conclusion"]=="success" for step in steps) and
            any(step["name"]=="Test screener" and step["conclusion"]=="skipped" for step in steps))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin",choices=("windows","github"),default="windows")
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--verify-day",type=date.fromisoformat,help="Read main only; never dispatch a workflow")
    parser.add_argument("--guard",choices=JOBS)
    parser.add_argument("--follow-scan",action="store_true")
    parser.add_argument("--day")
    parser.add_argument("--scope",choices=("daily","weekly","all"))
    args=parser.parse_args()
    now=datetime.now(KST)
    if args.verify_day:
        day=args.verify_day
        if day>now.date() or args.guard:
            parser.error("only a current or past day may be checked")
        cal=load_calendar(day)
        jobs=due(datetime.combine(day,FALLBACK,KST),args.origin,cal)
        missing=[k for k in jobs if not published(k,day,remote)]
        emit(status="readOnly",session=str(day),missing=missing,
             verified=[k for k in jobs if k not in missing],dispatches=0)
        return int(bool(missing))
    if args.guard or args.follow_scan:
        # A blank day preserves the existing explicit diagnostic and research commands.
        proceed=not skipped_scan() if args.follow_scan else not args.day or guard(args.guard,args.day,args.scope,now,
                    lambda p:json.loads((ROOT/p).read_text(encoding="utf-8")))
        emit(status="run" if proceed else "alreadyPublishedOrExpired",job=args.guard,session=args.day)
        with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as out:
            print("publish="+str(proceed).lower(),file=out)
        return 0
    return monitor(args.origin,load_calendar(session(now)),dry=args.dry_run)


if __name__=="__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        emit(status="checkFailed",reason=type(error).__name__)
        sys.exit(1)
