"""Confirm a dated, no-order publication with at most two backup dispatches."""

from datetime import date, datetime, time, timedelta, timezone
import argparse
import json
import subprocess
from time import sleep


REPO = "seungyeongKim/growth-stock-dashboard"
WORKFLOW = "daily-valuation-review.yml"
KST = timezone(timedelta(hours=9))
ACTIVE = {"requested", "waiting", "queued", "pending", "in_progress"}
ATTEMPT_LIMIT = 2
WAIT_LIMIT = timedelta(minutes=40)
SETTLING_TIME = timedelta(seconds=90)
POLL_SECONDS = 75


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8", timeout=45).stdout.strip()


def dated_attempts(runs, target):
    expected_title = f"Daily growth valuation review for {target}"
    return [run for run in runs if run.get("event") == "workflow_dispatch" and run.get("displayTitle") == expected_title]


def decide(feed, runs, target, now):
    if feed.get("executionEnabled") is not False or feed.get("schema") != 1 or not isinstance(feed.get("asOf"), str):
        raise ValueError("The current published feed could not be validated.")
    published_day = date.fromisoformat(feed["asOf"])
    if feed["asOf"] != published_day.isoformat():
        raise ValueError("The publication day is not in ISO format.")
    if published_day >= date.fromisoformat(target) and feed.get("mode") == "dailyCollection":
        return "alreadyPublished"
    if any(run.get("status") in ACTIVE for run in runs):
        return "workflowActive"
    attempts = dated_attempts(runs, target)
    if not attempts:
        return "dispatch"
    for run in attempts:
        if run.get("status") != "completed" or not run.get("conclusion"):
            return "workflowActive"
        try:
            finished = datetime.fromisoformat(run.get("updatedAt", ""))
            if now - finished < SETTLING_TIME:
                return "workflowSettling"
        except (TypeError, ValueError):
            return "attemptStatusUnverified"
    return "attemptLimitReached" if len(attempts) >= ATTEMPT_LIMIT else "retry"


def current_state():
    feed = json.loads(gh("api", "-H", "Accept: application/vnd.github.raw+json",
                         f"repos/{REPO}/contents/data/daily-valuation-review.json?ref=main"))
    runs = json.loads(gh("run", "list", "--repo", REPO, "--workflow", WORKFLOW, "--branch", "main", "--limit", "40",
                         "--json", "event,displayTitle,status,conclusion,updatedAt"))
    return feed, runs


def request(day):
    return gh("workflow", "run", WORKFLOW, "--repo", REPO, "--ref", "main", "-f", "mode=collect",
              "-f", f"session_date={day}")


def monitor(*, dry_run=False, clock=lambda: datetime.now(KST), read=current_state, dispatch=request,
            pause=sleep, emit=lambda record: print(json.dumps(record), flush=True)):
    now = clock()
    if now.weekday() >= 5 or not time(21, 30) <= now.time() < time(23, 50):
        emit({"status": "outsideBackupWindow"})
        return 0
    day = now.date().isoformat()
    deadline = min(now + WAIT_LIMIT, now.replace(hour=23, minute=50, second=0, microsecond=0))
    visible_after_request = 0
    last_status = None
    while (now := clock()) < deadline:
        try:
            feed, runs = read()
            decision = decide(feed, runs, day, now)
        except (OSError, ValueError, subprocess.SubprocessError):
            decision = "publicationCheckUnavailable"
        output = {"asOf": day, "status": decision}
        if dry_run:
            output["status"] = {"dispatch": "wouldDispatch", "retry": "wouldRetry"}.get(decision, decision)
            emit(output)
            return int(decision == "publicationCheckUnavailable")
        if decision == "alreadyPublished":
            output["status"] = "publicationVerified" if visible_after_request else "alreadyPublished"
            emit(output)
            return 0
        if decision == "attemptLimitReached":
            emit(output)
            return 1
        if decision in {"dispatch", "retry"}:
            count = len(dated_attempts(runs, day))
            if count >= visible_after_request and clock() < deadline:
                visible_after_request = count + 1
                try:
                    output["run"] = dispatch(day)
                    output["status"] = "retried" if count else "dispatched"
                except (OSError, subprocess.SubprocessError):
                    # The server might have accepted the request; require visibility before retrying.
                    output["status"] = "dispatchUnconfirmed"
            else:
                output["status"] = "awaitingDispatchVisibility"
        if output["status"] != last_status or "run" in output:
            emit(output)
            last_status = output["status"]
        pause(min(POLL_SECONDS, max(0, (deadline - clock()).total_seconds())))
    emit({"asOf": day, "status": "publicationNotVerifiedBeforeDeadline", "lastStatus": last_status})
    return 1


def check_weekly_scan(now, *, dry_run=False, cli=gh):
    """One Wednesday fallback. Never repeat an existing publication or an uncertain dispatch."""
    now = now.astimezone(KST)
    if now.weekday() != 2 or not time(21, 30) <= now.time() < time(23, 50):
        return "outsideScanWindow"
    workflow = "market-growth-discovery.yml"
    runs = json.loads(cli("run", "list", "--repo", REPO, "--workflow", workflow, "--branch", "main",
                         "--limit", "40", "--json", "event,displayTitle,status,createdAt"))
    if not isinstance(runs, list) or not runs:
        raise ValueError("Scan history unavailable")
    slot = now.replace(hour=20, minute=11, second=0, microsecond=0)
    for run in runs:
        if run["status"] != "completed":
            return "scanActive"
        if run["event"] not in ("schedule", "workflow_dispatch") or run["displayTitle"] != "Market growth discovery":
            continue
        started = datetime.fromisoformat(run["createdAt"])
        if started >= slot:
            return "scanAlreadyAttempted"
    # Recheck main last; never issue a write after a failed or ambiguous API response.
    stamp = cli("api", "-H", "Accept: application/vnd.github.raw+json",
                f"repos/{REPO}/contents/data/market-growth-scan.json?ref=main", "--jq", ".updatedAt")
    published = datetime.fromisoformat(stamp)
    if published >= slot:
        return "scanAlreadyPublished"
    if dry_run:
        return "wouldDispatchScan"
    cli("workflow", "run", workflow, "--repo", REPO, "--ref", "main", "-f", "mode=publish")
    return "scanRequested"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        status = check_weekly_scan(datetime.now(KST), dry_run=args.dry_run)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        status = "scanCheckOrDispatchUnconfirmed"
    if status != "outsideScanWindow":
        print(json.dumps({"stage": "weeklyBackup", "status": status, "executionEnabled": False}), flush=True)
    # The existing daily monitor has its own independent publication check.
    return monitor(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
