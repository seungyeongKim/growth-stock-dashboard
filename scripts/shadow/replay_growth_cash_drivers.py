"""Replay the retained DART originals against the immutable filing checkpoint."""
import argparse
import base64
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import growth_cash_drivers as cash
import growth_filing_notes as notes

ROOT = Path(__file__).resolve().parents[2]
DAY = "2026-12-23"


def historical(folder):
    """Recount previously collected outcomes, without fitting a new rule."""
    files = {
        "growth-cash-driver-incremental-results.json":"5e13ac0ec6513e54fd38ba27720ea23a4bd2de51d87657c84f34de7e3d608eca",
        "growth-cash-triage-replication-results.json":"acb0eee7eea3daf3b4f169ebe2d2b23c6758383e2f5a90ae3656a3a724874f45",
    }
    data = []
    for name, digest in files.items():
        raw = (folder/name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("Changed historical result: "+name)
        result = json.loads(raw)
        if any(sha256((folder/p).read_bytes()).hexdigest() != h for p,h in result["hashes"].items()):
            raise ValueError("Changed evidence dependency: "+name)
        data.append(result)
    observations = data[0]["observations"]
    groups = {}
    for r in observations:
        group = groups.setdefault(r["cashPattern"]+"/"+r["driverGroup"], Counter())
        group["n"] += 1
        group["known"] += type(r["nextFullQuarterCashUp"]) is bool
        group["cashUp"] += r["nextFullQuarterCashUp"] is True
    known = [r for r in data[1]["rows"] if type(r["growth"]) is bool]
    raw = [r for r in known if r["cashClass"] == "positive"]
    added = [r for r in known if r["cashClass"] == "negative" and r["orders"] == "up"]
    return {"observations":len(observations),"nextCashGroups":groups,"triageRoster":len(data[1]["rows"]),
            "threeYearKnown":len(known),"threeYearGrowth":sum(r["growth"] for r in known),
            "positiveCash":{"n":len(raw),"growth":sum(r["growth"] for r in raw)},
            "positiveCashOrOrderException":{"n":len(raw+added),"growth":sum(r["growth"] for r in raw+added)},
            "productionRulesChanged":False,"newPriceTest":False}


def archive(folder, prior_folder):
    feed = json.loads(subprocess.check_output(["git","show","4bd2c7f:data/daily-valuation-review.json"], cwd=ROOT))
    current_rows = json.loads((folder/"manifest.json").read_bytes())
    prior_rows = json.loads((prior_folder/"manifest.json").read_bytes())
    reports = {}
    for path, rows in ((folder,current_rows),(prior_folder,prior_rows)):
        for row in rows:
            code, receipt = row["code"], row["receipt"]
            b = (path/(receipt+".zip")).read_bytes()
            raw = {"originalDocuments": {receipt: {"receipt":receipt, "archiveSha256":notes.sha(b), "zipBase64":base64.b64encode(b).decode("ascii")}}}
            report = cash.read_report(raw, receipt, row["financialScope"], row["periodEnd"], DAY)
            checkpoint = feed["filingNoteCheckpoint"]["issuers"][code]["documents"][receipt]
            if not cash.valid_report(report) or report["documentSha256"] != row["documentSha256"] or report["documentSha256"] != checkpoint["documentSha256"] or report["scope"] != checkpoint["scope"]:
                raise ValueError(f"Cash statement did not verify: {code} {receipt}")
            reports[receipt] = report
    return {r["receipt"]: cash.compare(reports[r["receipt"]], next((reports[p["receipt"]] for p in prior_rows if p["code"]==r["code"]),None))
            for r in current_rows}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current_dir", type=Path)
    cli.add_argument("prior_dir", type=Path)
    cli.add_argument("--write-reference", action="store_true")
    cli.add_argument("--history-dir", type=Path)
    args = cli.parse_args()
    result = archive(args.current_dir, args.prior_dir)
    if args.write_reference:
        cash.SEED.write_text(json.dumps(result,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k: {a:r[a] for a in ("currentAmounts","comparativeAmounts","changeWon","comparisonState")} for k,r in result.items()},ensure_ascii=True))
    if args.history_dir:
        print(json.dumps(historical(args.history_dir),ensure_ascii=True))
