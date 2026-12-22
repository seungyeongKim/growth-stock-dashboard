"""Reconcile retained annual investment and signed accounting evidence without orders."""

import argparse
import base64
from datetime import datetime
from hashlib import sha256
import importlib
import json
from pathlib import Path
import subprocess
import sys

import growth_fundamental_history as history
import growth_issuer_sector_reference as reference
import growth_filing_notes as notes


ROOT = Path(__file__).resolve().parents[2]
BASELINE = "4bd2c7f"
SEED_DAY = "2026-12-22"
SOURCE_STATE = "https://github.com/seungyeongKim/growth-stock-dashboard/actions/runs/48533774902"


def read(path):
    return json.loads(path.read_bytes())


def file_hash(p):
    return sha256(p.read_bytes()).hexdigest()


def annual_investments(folder):
    known = reference.load()["auditedAnnualSeries"]
    result = {}
    for code, filename in (("000660","growth-hynix-cycle-valuation-results.json"),("089970","growth-vm-cycle-value-results.json")):
        path = folder/filename
        original = read(path)
        baseline = known[code]
        if file_hash(path) != baseline["sourceSha256"]:
            raise ValueError("Annual research hash differs from published reference")
        hashes = original.get("hashes") or original["sourceHashes"]
        if not all(file_hash(folder/name) == digest for name,digest in hashes.items()):
            raise ValueError("Source evidence hash mismatch")
        points = []
        for p in baseline["points"]:
            f = original["annual"][str(p["year"])]
            if code == "000660":
                sales, op, cfo, capex = (f[k] for k in ("sales","operatingProfit","operatingCash","tangibleCashPurchases"))
            else:
                sales, op, cfo, capex = f["profit"]["sales"][0],f["profit"]["op"][0],f["cfoWon"][0],f["grossTangibleCapexWon"][0]
            if (sales,op,cfo-capex) != (p["salesWon"],p["operatingWon"],p["cashAfterTangibleWon"]):
                raise ValueError("Reported annual amounts differ")
            points.append(p | {"cfoWon":cfo,"grossTangibleSpendWon":capex})
        result[code] = {"corp":baseline["corp"],"scope":baseline["scope"],"asOf":baseline["asOf"],
                        "sourceSha256":baseline["sourceSha256"],"usedForValuation":False,"points":points}
    return result


def historical_seed(path, prior_zip):
    paper = importlib.import_module("run-growth-paper")
    state = paper.read(path)
    when = datetime.fromisoformat("2026-12-10T21:30:00+09:00")
    registry = paper.read(ROOT/"scripts/shadow/growth-paper-evidence.json")
    policy = paper.read(ROOT/"scripts/shadow/growth-paper-policy.json")
    r = paper.replay_valuation(state,registry,policy,when)["results"]["005690"]
    if r["reviewCeilingWon"] != 2400:
        raise ValueError("Archived price basis changed")
    facts = state["report"]["filingAudit"]["issuerFacts"]["005690"]
    hashes = {d["receipt"]:d["documentSha256"] for d in facts["originalNotes"]["documents"] if d["scope"] == facts["scope"]}
    receipt = facts["priorPeriodReceipt"]
    raw = prior_zip.read_bytes()
    docs = {receipt:{"receipt":receipt,"archiveSha256":notes.sha(raw),"zipBase64":base64.b64encode(raw).decode("ascii")}}
    observed = notes.inspect_item(docs,receipt,facts["scope"])
    if not observed["statementNotesLocated"]:
        raise ValueError("Prior report scope not verified")
    hashes[receipt] = observed["documentSha256"]
    feed = json.loads(subprocess.check_output(["git","show",f"{BASELINE}:data/daily-valuation-review.json"],cwd=ROOT))
    checkpoints = feed["filingNoteCheckpoint"]["issuers"]["005690"]["documents"]
    if not all(checkpoints[k]["documentSha256"] == v and checkpoints[k]["scope"] == facts["scope"] for k,v in hashes.items()):
        raise ValueError("Archived original identities differ")
    p = history.capture("005690","00145163",facts,registry["valuationReviews"]["005690"],hashes,when,policy,paper.engine,
                        observed_on=SEED_DAY,archive_proof={"source":SOURCE_STATE,"sealedStateSha256":state["sha256"]})
    if p is None:
        raise ValueError("Reviewed accounting evidence not reproducible")
    return p


def verify_seed_against_state(path):
    """Reproduce the accounting values; prior original was hash-checked at seed capture."""
    paper = importlib.import_module("run-growth-paper")
    state=paper.read(path)
    when=datetime.fromisoformat("2026-12-10T21:30:00+09:00")
    registry=paper.read(ROOT/"scripts/shadow/growth-paper-evidence.json")
    policy=paper.read(ROOT/"scripts/shadow/growth-paper-policy.json")
    seed,=read(history.SEED)
    facts=state["report"]["filingAudit"]["issuerFacts"]["005690"]
    hashes={p["receipt"]:p["documentSha256"] for p in seed["periods"].values()}
    if (seed["archiveProof"]["sealedStateSha256"]!=state["sha256"] or
            any(hashes.get(d["receipt"])!=d["documentSha256"] for d in facts["originalNotes"]["documents"])):
        raise ValueError("Seed source state mismatch")
    prior=history.capture("005690","00145163",facts,registry["valuationReviews"]["005690"],hashes,when,policy,paper.engine,
                          observed_on=SEED_DAY,archive_proof=seed["archiveProof"])
    if prior!=seed or paper.replay_valuation(state,registry,policy,when)["results"]["005690"]["reviewCeilingWon"]!=2400:
        raise ValueError("Archived normalized seed differs")
    return history.summarize([seed],seed["code"],seed["corp"],seed["scope"],SEED_DAY)


def cash_archive():
    # The prior research already stored original rows and API matches.
    sys.path.insert(0,str(ROOT/"scripts"))
    from growth_industry_archive import validate
    identity = validate(read(ROOT/"research/growth-industry-snapshots/2026-12-17.json"),datetime.fromisoformat("2026-12-17").date())
    records = {}
    for commit, observed_on in (("0c8cfa6",SEED_DAY),("e0b3858",SEED_DAY),("4bd2c7f",SEED_DAY),
                                ("4b5f4a8","2026-12-23")):
        revision = subprocess.check_output(["git","rev-parse",commit],cwd=ROOT,text=True).strip()
        feed = json.loads(subprocess.check_output(["git","show",f"{revision}:data/daily-valuation-review.json"],cwd=ROOT))
        if feed["mode"]!="dailyCollection" or feed["executionEnabled"] is not False:
            raise ValueError("Invalid archived operating feed")
        for code,row in feed["companies"].items():
            audit = (row.get("discovery") or {}).get("automaticReview") or {}
            annual = (audit.get("receiptBasis") or {}).get("annual") or {}
            receipt = annual.get("receipt")
            checkpoint = (((feed.get("filingNoteCheckpoint") or {}).get("issuers") or {}).get(code) or {}).get("documents",{}).get(receipt)
            if not checkpoint or code not in identity:
                continue
            gaps = audit.get("comparisonGaps") or {}
            point = history.annual_cash(code,identity[code][2],gaps.get("scope"),gaps.get("periodEnd"),receipt,audit,feed["asOf"],
                                        observed_on=observed_on,checkpoint=checkpoint,archive_revision=revision)
            if point:
                records.setdefault(point["basisId"],point)
    return list(records.values())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--annual-archive",type=Path)
    cli.add_argument("--valuation-archive",type=Path)
    cli.add_argument("--prior-zip",type=Path)
    cli.add_argument("--write-references",action="store_true")
    cli.add_argument("--verify-seed-only",action="store_true")
    args = cli.parse_args()
    output = {"executionEnabled":False,"changesValuation":False}
    if args.verify_seed_only:
        output["summary"]=verify_seed_against_state(args.valuation_archive)
        print(json.dumps(output,ensure_ascii=True))
        return
    if args.annual_archive:
        records = annual_investments(args.annual_archive)
        output["annual"] = {c:history.recovery(r["points"],"cashAfterTangibleWon") for c,r in records.items()}
        if args.write_references:
            (ROOT/"research/growth-annual-investment-reference-2026-12-22.json").write_text(json.dumps(records,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    archived_cash = cash_archive()
    output["annualCashArchive"] = [{"code":p["code"],"periodEnd":p["periodEnd"],"cashWon":p["reportedPostInvestmentWon"],"source":p["archiveRevision"]} for p in archived_cash]
    if args.write_references:
        history.CASH_SEED.write_text(json.dumps(archived_cash,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    if args.valuation_archive and args.prior_zip:
        point = historical_seed(args.valuation_archive,args.prior_zip)
        output["seed"] = point
        output["summary"] = history.summarize([point],point["code"],point["corp"],point["scope"],SEED_DAY)
        if args.write_references:
            history.SEED.write_text(json.dumps([point],ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(output,ensure_ascii=True))


if __name__ == "__main__":
    main()
