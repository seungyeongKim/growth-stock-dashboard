"""Reconcile segment statements against existing verified original-income archives."""
import argparse
import base64
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import growth_asset_efficiency as asset
import growth_segment_profit as segment
import growth_filing_notes as notes

ROOT=Path(__file__).resolve().parents[2]
DAY="2026-12-23"
AUDIT=ROOT/"research/growth-segment-profit-replay-2026-12-23.json"


def replay(path,ref):
    receipt,scope,end=(ref[k] for k in ("receipt","scope","periodEnd"))
    b=path.read_bytes()
    raw={"originalDocuments":{receipt:{"receipt":receipt,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    body=notes.verified_body(raw["originalDocuments"],receipt)
    if notes.sha(body)!=ref["documentSha256"] or not asset.valid_report(ref):
        raise ValueError("Original changed: "+receipt)
    report=segment.read_report(raw,receipt,scope,end,DAY)
    if report and (not segment.valid_report(report) or report["documentSha256"]!=ref["documentSha256"] or
                   any(asset.amounts(report,"income",p)!=asset.amounts(ref,"income",p) for p in ("current","comparative"))):
        raise ValueError("Segment income proof did not reconcile: "+receipt)
    return report


def prior_study(outputs):
    path=outputs/"growth-segment-deterioration-results.json"
    raw=path.read_bytes()
    digest=sha256(raw).hexdigest()
    if digest!="90894958f0203ff353de69fd1330b70b14e65a64affecd9c62d6ac89e7a08237":
        raise ValueError("Earlier study changed")
    d=json.loads(raw)
    if any(sha256((outputs/k).read_bytes()).hexdigest()!=v for k,v in d["hashes"].items()):
        raise ValueError("Earlier study input changed")
    rows=d["rows"]
    matched=[r for r in rows if r["status"]=="matched" and r["outcome"]["status"]=="matched"]
    groups={}
    for r in matched:
        k=r["cohort"]+"/"+r["groups"]["0/0"]
        v=groups.setdefault(k,Counter())
        v["n"]+=1;v["nextYearDualDecline"]+=r["outcome"]["dualDecline"] is True
        v["alreadyVisible"]+=r["companyAtSignal"]["deteriorationAlreadyVisible"] is True
    return {"sha256":digest,"dependencyHashes":d["hashes"],"sample":len(rows),"featureCoverage":dict(Counter(r["status"] for r in rows)),
            "outcomeCoverage":dict(Counter(r["outcome"]["status"] for r in rows)),"matchedDirectionalGroups":{k:dict(v) for k,v in groups.items()},
            "rows":[{"code":r["code"],"cohort":r["cohort"],"segment":r["segment"],"group":r["groups"]["0/0"],
                     "alreadyVisible":r["companyAtSignal"]["deteriorationAlreadyVisible"],"nextYearDualDecline":r["outcome"]["dualDecline"],
                     "sources":r["sources"],"outcomeSources":r["outcome"]["sources"]} for r in matched],
            "newPriceOrSelectionRuleVerified":False}


def archives(current_dir,prior_dir,outputs):
    paths={}
    for folder in (current_dir,prior_dir,outputs/"dashboard-growth-evidence-45570685282",outputs/"dashboard-growth-evidence-eps-45571840985"):
        for f in folder.rglob("*.zip"):
            rc=f.stem.rsplit("-",1)[-1]
            if len(rc)==14 and rc.isdigit():paths[rc]=f
    records={};coverage=[]
    for receipt,ref in asset.seeds().items():
        c=replay(paths[receipt],ref["current"])
        p=replay(paths[ref["prior"]["receipt"]],ref["prior"]) if ref["prior"] else None
        cmp=segment.compare(c,p)
        if cmp:
            records[receipt]=cmp
        coverage.append({"receipt":receipt,"scope":ref["current"]["scope"],"currentProfitVerified":cmp is not None,
                         "priorReceipt":ref["prior"]["receipt"] if ref["prior"] else None,
                         "priorProfitVerified":bool(p and segment.period(p,"current")["operatingProof"]=="matched"),
                         "priorSalesVerified":p is not None})
    return records,coverage


def historical(outputs):
    folder=outputs/"growth-case-filings-45567450555"
    source=json.loads((ROOT/"research/growth-asset-efficiency-history-2026-12-23.json").read_bytes())
    paths={f.stem.rsplit("-",1)[-1]:f for f in folder.glob("*.zip")}
    result=[];latest={}
    for row in source["cases"]:
        a=replay(paths[row["base"]["receipt"]],row["base"])
        b=replay(paths[row["exit"]["receipt"]],row["exit"])
        prior=replay(paths[row["directPrior"]["receipt"]],row["directPrior"]) if row["directPrior"] else None
        base=segment.compare(a,prior);exit=segment.compare(b,None)
        result.append({"code":row["code"],"case":row["case"],"year":row["year"],"fiveYearGrowthSuccess":row["cohortFiveYearSuccess"],
                       "baseReceipt":row["base"]["receipt"],"exitReceipt":row["exit"]["receipt"],"base":base,"exit":exit})
        if exit and exit["current"]["periodEnd"]=="2026-09-30":
            latest[exit["current"]["receipt"]]=exit
    return result,latest


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current_dir",type=Path)
    cli.add_argument("prior_dir",type=Path)
    cli.add_argument("outputs",type=Path)
    cli.add_argument("--write-reference",action="store_true")
    args=cli.parse_args()
    records,coverage=archives(args.current_dir,args.prior_dir,args.outputs)
    h,latest=historical(args.outputs)
    for k,v in latest.items():records.setdefault(k,v)
    study=prior_study(args.outputs)
    if args.write_reference:
        segment.SEED.write_text(json.dumps(records,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        AUDIT.write_text(json.dumps({"asOf":DAY,"independentSample":False,"usedForValuation":False,"coverage":coverage,
                                     "historicalCases":h,"priorStudy":study},ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"current":{k:{a:v.get(a) for a in ("currentPeriod","comparisonState","operatingChangeBridge","reportedTechnologyRevenue","followupChecks")} for k,v in records.items()},
                      "coverage":coverage,"historical":[{"case":r["case"],"growth":r["fiveYearGrowthSuccess"],"base":r["base"]["comparisonState"] if r["base"] else None,"exit":bool(r["exit"])} for r in h],
                      "study":study["matchedDirectionalGroups"]},ensure_ascii=True))
