"""Reconcile retained original balance sheets and income statements."""
import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import growth_asset_efficiency as efficiency
import growth_filing_notes as notes

ROOT = Path(__file__).resolve().parents[2]
DAY = "2026-12-23"
HISTORY = ROOT/"research/growth-asset-efficiency-history-2026-12-23.json"


def extract(path, receipt, scope):
    b = path.read_bytes()
    raw = {"originalDocuments":{receipt:{"receipt":receipt,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    return efficiency.read_report(raw,receipt,scope,receipt[:4]+"-09-30",DAY)


def archive(folder, prior_folder):
    feed = json.loads(subprocess.check_output(["git","show","4bd2c7f:data/daily-valuation-review.json"], cwd=ROOT))
    current_rows = json.loads((folder/"manifest.json").read_bytes())
    prior_rows = json.loads((prior_folder/"manifest.json").read_bytes())
    reports = {}
    for path, rows in ((folder,current_rows),(prior_folder,prior_rows)):
        for row in rows:
            code, receipt = row["code"], row["receipt"]
            b = (path/(receipt+".zip")).read_bytes()
            raw = {"originalDocuments":{receipt:{"receipt":receipt,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
            report = efficiency.read_report(raw,receipt,row["financialScope"],row["periodEnd"],DAY)
            checkpoint = feed["filingNoteCheckpoint"]["issuers"][code]["documents"][receipt]
            if (not efficiency.valid_report(report) or report["documentSha256"] != row["documentSha256"] or
                    report["documentSha256"] != checkpoint["documentSha256"] or report["scope"] != checkpoint["scope"]):
                raise ValueError(f"Original asset/income statements did not verify: {code} {receipt}")
            reports[receipt] = report
    return {r["receipt"]:efficiency.compare(reports[r["receipt"]],next((reports[p["receipt"]] for p in prior_rows if p["code"]==r["code"]),None))
            for r in current_rows}


def additional(outputs):
    """Four other previously downloaded originals, tied to archived API amounts."""
    folder = outputs/"dashboard-growth-evidence-45570685282"
    snapshot = (folder/"data/financial-snapshots.json").read_bytes()
    if sha256(snapshot).hexdigest() != "6c7ed37dad0f8e978d57fe6f9c083bf47fe312bd6e289605a4625269f357fc3d":
        raise ValueError("Changed financial snapshot")
    rows = json.loads(snapshot)["companies"]
    out = {}
    for code, name in (("214450","pharma"),("062040","sanil"),("257720","silicon"),("207940","samsung-biologics")):
        row = rows[code]
        c,p = row["latestInterim"],row["priorInterim"]
        path = folder/"evidence-filings"/f'{name}-base-{c["receipt"]}.zip' if code!="207940" else outputs/"dashboard-growth-evidence-eps-45571840985"/"evidence-filings"/f'{name}-{c["receipt"]}.zip'
        current = extract(path,c["receipt"],c["fsDiv"])
        prior = None if code == "207940" else extract(folder/"evidence-filings"/f'{name}-prior-{p["receipt"]}.zip',p["receipt"],p["fsDiv"])
        def matches(report, api, col, field):
            v = efficiency.amounts(report,"income",col)
            return all(abs(v[k]-api["growthQuality"][a][field])*2 <= report["income"]["unitWon"]
                       for k,a in (("sales","sales"),("operating","operatingProfit")))
        if (not efficiency.valid_report(current) or not matches(current,c,"current","current") or
                not matches(current,c,"comparative","prior") or code!="207940" and
                (not efficiency.valid_report(prior) or not matches(prior,p,"current","current"))):
            raise ValueError("Original/snapshot mismatch: "+code)
        out[c["receipt"]] = efficiency.compare(current,prior)
    return out


def historical(outputs):
    """Recount six selected prior case studies; not an independent screen backtest."""
    folder = outputs/"growth-case-filings-45567450555"
    manifest = (folder/"manifest.json").read_bytes()
    if sha256(manifest).hexdigest() != "f206e5d186e5152fffa1fdf455e3e405327caaf5f4b4bd8e48c17fde4822dfa1":
        raise ValueError("Changed original archive manifest")
    items = json.loads(manifest)
    refs = json.loads((ROOT/"research/growth-issuer-sector-basis-2026-12-17.json").read_bytes())
    cohorts = {}
    for ref in refs["sources"]:
        year = ref["year"]
        raw = (outputs/"long-growth-45557103694"/str(year)/f"cohort-{year}.json").read_bytes()
        if sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("Changed cohort")
        cohorts[year] = json.loads(raw)["rows"]
    cases = []
    for m in (r for r in items if r["stage"]=="base"):
        year = int(m["receipt"][:4])
        rows = [r for r in cohorts[year] if r["base"]["receipt"]==m["receipt"]]
        if len(rows)!=1:
            raise ValueError("Unmatched historical issuer")
        row = rows[0]
        files = {i["stage"]:i for i in items if i["case"]==m["case"]}
        reports = {}
        for k,v in files.items():
            path = folder/v["file"]
            if path.stat().st_size != v["bytes"]:
                raise ValueError("Changed archive file")
            reports[k] = extract(path,v["receipt"],row["scope"])
        a,b,p = reports["base"],reports["later"],reports.get("prior")
        for report,witness in ((a,row["base"]),(b,row["y5"])):
            if (not efficiency.valid_report(report) or report["receipt"]!=witness["receipt"] or
                    any(abs(efficiency.amounts(report,"income","current")[k]-int(witness[j]))*2 > report["income"]["unitWon"]
                        for k,j in (("sales","sales"),("operating","op")))):
                raise ValueError("Historical original/cohort mismatch "+m["case"])
        start,finish = efficiency.period(a),efficiency.period(b)
        cmp = efficiency.compare(a,p)
        cases.append({"case":m["case"],"code":row["code"],"corp":row["corp"],"year":year,"scope":row["scope"],
                      "base":a,"exit":b,"directPrior":p,"baselineComparison":cmp["comparisonState"],
                      "baselinePriorPeriod":cmp.get("priorPeriod"),"basePeriod":start,"exitPeriod":finish,
                      "fiveYearOperatingBridge":efficiency.bridge(finish,start),
                      "cohortFiveYearSuccess":row["outcomes"]["5"]["success"],
                      "bothAtLeast10PctCagr":all(start[k]>0 and finish[k]*10**5 >= start[k]*11**5 for k in ("salesWon","operatingWon"))})
    return {"asOf":DAY,"basis":"selectedHistoricalCases","manifestSha256":sha256(manifest).hexdigest(),
            "cohortSources":[{"year":r["year"],"sha256":r["sha256"]} for r in refs["sources"]],
            "usedForValuation":False,"changesSelection":False,"independentSample":False,"cases":cases}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current_dir",type=Path)
    cli.add_argument("prior_dir",type=Path)
    cli.add_argument("--write-reference",action="store_true")
    cli.add_argument("--existing-outputs",type=Path)
    args = cli.parse_args()
    result = archive(args.current_dir,args.prior_dir)
    if args.existing_outputs:
        result.update(additional(args.existing_outputs))
        hist = historical(args.existing_outputs)
        if args.write_reference:
            HISTORY.write_text(json.dumps(hist,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        print(json.dumps([{"case":r["case"],"code":r["code"],"basePeriod":r["basePeriod"],"exitPeriod":r["exitPeriod"],
                           "fiveYearOperatingBridge":r["fiveYearOperatingBridge"],"baselineComparison":r["baselineComparison"],
                           "baselinePriorPeriod":r["baselinePriorPeriod"],"cohortFiveYearSuccess":r["cohortFiveYearSuccess"]}
                          for r in hist["cases"]],ensure_ascii=True))
    if args.write_reference:
        efficiency.SEED.write_text(json.dumps(result,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:{a:r.get(a) for a in ("currentPeriod","priorPeriod","operatingChangeBridge","closingRatios",
                                              "openingRatios","balanceChangeWon","comparisonState","followupChecks")} for k,r in result.items()},ensure_ascii=True))
