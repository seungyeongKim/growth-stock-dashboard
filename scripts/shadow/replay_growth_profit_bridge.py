"""Replay the existing verified statement and note originals."""
import argparse
import base64
import json
from pathlib import Path

import growth_asset_efficiency as asset
import growth_filing_notes as notes
import growth_profit_bridge as profit

ROOT=Path(__file__).resolve().parents[2]
DAY="2026-12-24"
AUDIT=ROOT/"research/growth-profit-bridge-replay-2026-12-24.json"


def replay(path,ref):
    rc,scope,end=(ref[k] for k in ("receipt","scope","periodEnd"));b=path.read_bytes()
    raw={"originalDocuments":{rc:{"receipt":rc,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    if not asset.valid_report(ref) or notes.sha(notes.verified_body(raw["originalDocuments"],rc))!=ref["documentSha256"]:raise ValueError("Changed original "+rc)
    result=profit.read_report(raw,rc,scope,end,DAY)
    if result and any(result["financial"][k]!=ref[k] for k in ("documentSha256","income","balance")):raise ValueError("Changed statement "+rc)
    return result


def run(current_dir,prior_dir,outputs):
    paths={p.stem.rsplit("-",1)[-1]:p for d in (current_dir,prior_dir,outputs/"dashboard-growth-evidence-45570685282",outputs/"dashboard-growth-evidence-eps-45571840985",outputs/"growth-case-filings-45567450555") for p in d.rglob("*.zip")}
    out={};coverage=[];history=[]
    for rc,r in asset.seeds().items():
        c,p=(replay(paths[r[k]["receipt"]],r[k]) if r[k] else None for k in ("current","prior"))
        v=profit.compare(c,p)
        if v:out[rc]=v
        coverage.append({"receipt":rc,"scope":r["current"]["scope"],"currentBridge":bool(v),"directState":v["comparisonState"] if v else None,
                         "financeDetails":list(v.get("financeDetails",{})) if v else []})
    h=json.loads((ROOT/"research/growth-asset-efficiency-history-2026-12-23.json").read_bytes())
    for row in h["cases"]:
        a,b,p=(replay(paths[row[k]["receipt"]],row[k]) if row[k] else None for k in ("base","exit","directPrior"))
        history.append({"case":row["case"],"code":row["code"],"fiveYearGrowthSuccess":row["cohortFiveYearSuccess"],
                        "base":profit.compare(a,p),"exit":profit.compare(b,None)})
    return out,{"asOf":DAY,"usedForValuation":False,"independentSample":False,"coverage":coverage,"historicalCases":history}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ("current_dir","prior_dir","outputs"):cli.add_argument(k,type=Path)
    cli.add_argument("--write-reference",action="store_true")
    a=cli.parse_args();s,j=run(a.current_dir,a.prior_dir,a.outputs)
    if a.write_reference:
        profit.SEED.write_text(json.dumps(s,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        AUDIT.write_text(json.dumps(j,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"coverage":j["coverage"],"current":{k:{f:v.get(f) for f in ("changes","comparisonState","financeDetails")} for k,v in s.items()},
                      "historical":[{"case":r["case"],"growth":r["fiveYearGrowthSuccess"],"base":bool(r["base"]),"exit":bool(r["exit"])} for r in j["historicalCases"]]},ensure_ascii=True))
