"""Independently dispatch one dated, no-order review if GitHub has not published it."""

from datetime import datetime, time, timedelta, timezone
import argparse
import json
import subprocess


REPO = "seungyeongKim/growth-stock-dashboard"
WORKFLOW = "daily-valuation-review.yml"
KST = timezone(timedelta(hours=9))
ACTIVE = {"requested", "waiting", "queued", "pending", "in_progress"}


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8", timeout=45).stdout.strip()


def decide(feed, runs, target):
    if feed.get("executionEnabled") is not False or feed.get("schema") != 1 or not isinstance(feed.get("asOf"), str):
        raise ValueError("The current published feed could not be validated.")
    if feed["asOf"] > target or (feed["asOf"] == target and feed.get("mode") == "dailyCollection"):
        return "alreadyPublished"
    if any(run.get("status") in ACTIVE for run in runs):
        return "workflowActive"
    expected_title = f"Daily growth valuation review for {target}"
    if any(run.get("event") == "workflow_dispatch" and run.get("displayTitle") == expected_title for run in runs):
        return "datedRunAlreadyRequested"
    return "dispatch"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    now = datetime.now(KST)
    if now.weekday() >= 5 or not time(21, 30) <= now.time() < time(23, 50):
        print(json.dumps({"status": "outsideBackupWindow"}))
        return
    day = now.date().isoformat()
    feed = json.loads(gh("api", "-H", "Accept: application/vnd.github.raw+json",
                         f"repos/{REPO}/contents/data/daily-valuation-review.json?ref=main"))
    runs = json.loads(gh("run", "list", "--repo", REPO, "--workflow", WORKFLOW, "--branch", "main", "--limit", "25",
                         "--json", "event,displayTitle,status"))
    decision = decide(feed, runs, day)
    output = {"asOf": day, "status": decision}
    if decision == "dispatch":
        if args.dry_run:
            output["status"] = "wouldDispatch"
        else:
            output["run"] = gh("workflow", "run", WORKFLOW, "--repo", REPO, "--ref", "main",
                               "-f", "mode=collect", "-f", f"session_date={day}")
            output["status"] = "dispatched"
    print(json.dumps(output))


if __name__ == "__main__":
    main()
