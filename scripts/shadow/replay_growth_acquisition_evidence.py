"""Reconcile acquisition notes in the already verified original-filing archive."""
import argparse
import base64
import json
from pathlib import Path

import growth_acquisition_evidence as acquisition
import growth_asset_efficiency as asset
import growth_filing_notes as notes

ROOT=Path(__file__).resolve().parents[2]
DAY="2026-12-24"
AUDIT=ROOT/"research/growth-acquisition-replay-2026-12-24.json"


def replay(path,ref):
    rc,scope,end=(ref[k] for k in ("receipt","scope","periodEnd"))
    b=path.read_bytes()
    raw={"originalDocuments":{rc:{"receipt":rc,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    if not asset.valid_report(ref) or notes.sha(notes.verified_body(raw["originalDocuments"],rc))!=ref["documentSha256"]:
        raise ValueError("Original changed: "+rc)
    result=acquisition.read_report(raw,rc,scope,end,DAY)
    if result and (not acquisition.valid_report(result) or result["current"]["documentSha256"]!=ref["documentSha256"] or
                   any(result["current"][k]!=ref[k] for k in ("income","balance"))):
        raise ValueError("Original statements mismatch: "+rc)
    return result


def run(current_dir,prior_dir,outputs):
    paths={p.stem.rsplit("-",1)[-1]:p for d in (current_dir,prior_dir,
        outputs/"dashboard-growth-evidence-45570685282",outputs/"dashboard-growth-evidence-eps-45571840985",
        outputs/"growth-case-filings-45567450555") for p in d.rglob("*.zip")}
    records={};coverage=[];history=[]
    for rc,ref in asset.seeds().items():
        c=replay(paths[rc],ref["current"])
        if c:records[rc]=c
        coverage.append({"receipt":rc,"scope":ref["current"]["scope"],"acquisitionAllocationVerified":bool(c),
                         "cashMatched":(c or {}).get("cashReconciliation",{}).get("matched"),
                         "subsidiarySummaryVerified":bool(c and "reportedSubsidiary" in c)})
    h=json.loads((ROOT/"research/growth-asset-efficiency-history-2026-12-23.json").read_bytes())
    for row in h["cases"]:
        base,exit=(replay(paths[row[k]["receipt"]],row[k]) for k in ("base","exit"))
        history.append({"case":row["case"],"code":row["code"],"fiveYearGrowthSuccess":row["cohortFiveYearSuccess"],
                        "baseReceipt":row["base"]["receipt"],"exitReceipt":row["exit"]["receipt"],"base":base,"exit":exit})
    return records,{"asOf":DAY,"usedForValuation":False,"independentSample":False,"coverage":coverage,"historicalCases":history}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ("current_dir","prior_dir","outputs"):cli.add_argument(k,type=Path)
    cli.add_argument("--write-reference",action="store_true")
    a=cli.parse_args();s,j=run(a.current_dir,a.prior_dir,a.outputs)
    if a.write_reference:
        acquisition.SEED.write_text(json.dumps(s,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        AUDIT.write_text(json.dumps(j,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"current":{k:{f:v.get(f) for f in ("transaction","cashReconciliation","reportedSubsidiary","assetExpansion")} for k,v in s.items()},
                      "coverage":j["coverage"],"historical":[{"case":r["case"],"growth":r["fiveYearGrowthSuccess"],"base":bool(r["base"]),"exit":bool(r["exit"])} for r in j["historicalCases"]]},ensure_ascii=True))
