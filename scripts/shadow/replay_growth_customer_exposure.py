"""Replay customer disclosures from the already verified asset/income originals."""
import argparse
import base64
import json
from pathlib import Path
import re

import growth_asset_efficiency as asset
import growth_customer_exposure as customer
import growth_filing_notes as notes

ROOT=Path(__file__).resolve().parents[2]
DAY="2026-12-23"
AUDIT=ROOT/"research/growth-customer-replay-2026-12-23.json"


def replay(path,reference):
    receipt,scope,end=(reference[k] for k in ("receipt","scope","periodEnd"))
    b=path.read_bytes()
    raw={"originalDocuments":{receipt:{"receipt":receipt,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    body=notes.verified_body(raw["originalDocuments"],receipt)
    if notes.sha(body)!=reference["documentSha256"] or not asset.valid_report(reference):
        raise ValueError("Changed original: "+receipt)
    report=customer.read_report(raw,receipt,scope,end,DAY)
    if report:
        if not customer.valid_report(report) or report["documentSha256"]!=reference["documentSha256"] or any(
                customer.sales_amounts(report["income"],p)[1]!=asset.amounts(reference,"income",p)["sales"] for p in ("current","comparative")):
            raise ValueError("Customer income proof does not match "+receipt)
    return report


def archives(current_dir,prior_dir,outputs):
    paths={}
    for folder in (current_dir,prior_dir,outputs/"dashboard-growth-evidence-45570685282",outputs/"dashboard-growth-evidence-eps-45571840985"):
        for f in folder.rglob("*.zip"):
            receipt=f.stem.rsplit("-",1)[-1]
            if len(receipt)==14 and receipt.isdigit():
                paths[receipt]=f
    records={};coverage=[]
    for receipt,ref in asset.seeds().items():
        c=replay(paths[receipt],ref["current"])
        p=replay(paths[ref["prior"]["receipt"]],ref["prior"]) if ref["prior"] else None
        if c:
            records[receipt]=customer.compare(c,p)
        coverage.append({"receipt":receipt,"scope":ref["current"]["scope"],"currentVerified":c is not None,
                         "priorReceipt":ref["prior"]["receipt"] if ref["prior"] else None,"priorVerified":p is not None,
                         **({"priorOnly":p} if p and not c else {})})
    return records,coverage


def historical(outputs):
    """These are preselected case studies, not representative or predictive."""
    folder=outputs/"growth-case-filings-45567450555"
    source=json.loads((ROOT/"research/growth-asset-efficiency-history-2026-12-23.json").read_bytes())
    paths={f.stem.rsplit("-",1)[-1]:f for f in folder.glob("*.zip")}
    def qualitative(ref):
        receipt=ref["receipt"];b=paths[receipt].read_bytes()
        body=notes.verified_body({receipt:{"receipt":receipt,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}},receipt)
        if notes.sha(body)!=ref["documentSha256"]:
            raise ValueError("Changed historical original")
        parser=notes.Blocks();parser.feed(notes.text_bytes(body));parser.flush()
        found=[]
        for i,_,v,_ in customer.scoped_rows(parser.blocks,ref["scope"]):
            if len(v)!=1:
                continue
            for s in re.split(r"&cr;|(?<=습니다\.)",v[0]):
                if customer.NONE.fullmatch(s):
                    found.append({"receipt":receipt,"scope":ref["scope"],"periodEnd":ref["periodEnd"],"documentSha256":ref["documentSha256"],
                                  "source":ref["source"],"block":i,"caption":s,"cumulativePeriodVerified":False})
        return found[0] if len(found)==1 else None
    result=[]
    for row in source["cases"]:
        a=replay(paths[row["base"]["receipt"]],row["base"])
        b=replay(paths[row["exit"]["receipt"]],row["exit"])
        result.append({"code":row["code"],"case":row["case"],"year":row["year"],"fiveYearGrowthSuccess":row["cohortFiveYearSuccess"],
                       "baseReceipt":row["base"]["receipt"],"exitReceipt":row["exit"]["receipt"],"base":a,"exit":b,
                       "baseExposure":customer.exposure(a,"current") if a else None,"exitExposure":customer.exposure(b,"current") if b else None,
                       "baseAsFiledAbsenceWithoutPeriodTie":qualitative(row["base"]) if not a else None,
                       "exitAsFiledAbsenceWithoutPeriodTie":qualitative(row["exit"]) if not b else None})
    return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current_dir",type=Path)
    cli.add_argument("prior_dir",type=Path)
    cli.add_argument("outputs",type=Path)
    cli.add_argument("--write-reference",action="store_true")
    args=cli.parse_args()
    r,c=archives(args.current_dir,args.prior_dir,args.outputs)
    h=historical(args.outputs)
    if args.write_reference:
        customer.SEED.write_text(json.dumps(r,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        AUDIT.write_text(json.dumps({"asOf":DAY,"independentSample":False,"usedForValuation":False,"coverage":c,"historicalCases":h},ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"current":{k:{a:r[a] for a in ("currentExposure","comparativeExposure","directPriorExposure","comparisonState")} for k,r in r.items()},
                      "coverage":[{k:v for k,v in x.items() if k!="priorOnly"} for x in c],
                      "historical":[{k:x[k] for k in ("case","fiveYearGrowthSuccess","baseExposure","exitExposure")} for x in h]},ensure_ascii=True))
