"""Replay existing verified DART originals, without market collection or publication."""
import argparse
import base64
import json
from pathlib import Path

import growth_asset_efficiency as asset
import growth_filing_notes as notes
import growth_research_investment as research

ROOT=Path(__file__).resolve().parents[2]
DAY="2026-12-24"
AUDIT=ROOT/"research/growth-research-investment-replay-2026-12-24.json"


def replay(path,ref):
    rc,scope,end=(ref[k] for k in ("receipt","scope","periodEnd"))
    b=path.read_bytes()
    raw={"originalDocuments":{rc:{"receipt":rc,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    if not asset.valid_report(ref) or notes.sha(notes.verified_body(raw["originalDocuments"],rc))!=ref["documentSha256"]:
        raise ValueError("Original changed: "+rc)
    result=research.read_report(raw,rc,scope,end,DAY)
    if result and (not research.valid_report(result) or result["documentSha256"]!=ref["documentSha256"] or
                   any(asset.amounts(result,"income",p)!=asset.amounts(ref,"income",p) for p in ("current","comparative"))):
        raise ValueError("Original income mismatch: "+rc)
    return result


def run(current_dir,prior_dir,outputs):
    paths={p.stem.rsplit("-",1)[-1]:p for d in (current_dir,prior_dir,outputs/"dashboard-growth-evidence-45570685282",
                                               outputs/"dashboard-growth-evidence-eps-45571840985",
                                               outputs/"growth-case-filings-45567450555") for p in d.rglob("*.zip")}
    records={};coverage=[];history=[]
    for rc,ref in asset.seeds().items():
        c=replay(paths[rc],ref["current"]);p=replay(paths[ref["prior"]["receipt"]],ref["prior"]) if ref["prior"] else None
        cmp=research.compare(c,p)
        if cmp:records[rc]=cmp
        coverage.append({"receipt":rc,"scope":ref["current"]["scope"],"observations":list(cmp["currentResearch"]) if cmp else [],
                         "priorReceipt":ref["prior"]["receipt"] if ref["prior"] else None,"directPrior":list(cmp["directPriorResearch"]) if cmp else []})
    h=json.loads((ROOT/"research/growth-asset-efficiency-history-2026-12-23.json").read_bytes())
    for row in h["cases"]:
        base,exit,prior=(replay(paths[row[k]["receipt"]],row[k]) if row[k] else None for k in ("base","exit","directPrior"))
        b=research.compare(base,prior);e=research.compare(exit,None)
        history.append({"case":row["case"],"code":row["code"],"fiveYearGrowthSuccess":row["cohortFiveYearSuccess"],
                        "baseReceipt":row["base"]["receipt"],"exitReceipt":row["exit"]["receipt"],"base":b,"exit":e})
    return records,{"asOf":DAY,"independentSample":False,"usedForValuation":False,"coverage":coverage,"historicalCases":history}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ("current_dir","prior_dir","outputs"):cli.add_argument(k,type=Path)
    cli.add_argument("--write-reference",action="store_true")
    a=cli.parse_args();records,audit=run(a.current_dir,a.prior_dir,a.outputs)
    if a.write_reference:
        research.SEED.write_text(json.dumps(records,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        AUDIT.write_text(json.dumps(audit,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"current":{k:{f:v[f] for f in ("currentResearch","asFiledComparative","directPriorResearch","changes","followupChecks")} for k,v in records.items()},
                      "coverage":audit["coverage"],
                      "historical":[{"case":r["case"],"growth":r["fiveYearGrowthSuccess"],"base":r["base"]["currentResearch"] if r["base"] else None,
                                     "exit":r["exit"]["currentResearch"] if r["exit"] else None} for r in audit["historicalCases"]]},ensure_ascii=True))
