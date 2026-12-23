"""Reconcile retained per-share filings and dated three-year shareholder outcomes."""

import argparse
import base64
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import importlib
from datetime import datetime

import growth_shareholder_growth as shareholder
import growth_issuer_sector_reference as reference
import growth_filing_notes as notes
import growth_value_scenarios as scenarios
from replay_growth_driver_quality import point


ROOT=Path(__file__).resolve().parents[2]
DAY="2026-12-23"


def historical():
    eps_bytes=(ROOT/"research/growth-assumption-basis-2026-12-17.json").read_bytes()
    eps=json.loads(eps_bytes)
    hist=reference.load()
    # The retained reference hash was captured on Windows. Accept only the
    # exact bytes or the equivalent CRLF checkout of this JSON file.
    crlf=eps_bytes.replace(b"\r\n",b"\n").replace(b"\n",b"\r\n")
    if (not reference.valid(hist,DAY) or eps.get("executionEnabled") is not False or eps.get("changesValuation") is not False or
            hist.get("epsReferenceSha256") not in {sha256(eps_bytes).hexdigest(),sha256(crlf).hexdigest()}):
        raise ValueError("Unverified historical reference")
    rows=[]
    for r in eps["rows"]:
        h=hist["issuerHistories"].get(f'{r["code"]}:{r["scope"]}') or {}
        if h.get("corp")!=r["corp"] or reference.summarize_history(h,r["corp"],r["scope"]) is None:
            continue
        ps={v["year"]:v for v in h["points"]}
        a,b=ps.get(r["year"]),ps.get(r["year"]+3)
        if not a or not b or a["receipt"]!=r["entryReceipt"] or b["receipt"]!=r["exitReceipt"]:
            continue
        p,q=point(a),point(b)
        if not p or not q or p["salesWon"]<=0 or p["operatingWon"]<=0 or r["entryEps9m"]<=0:
            continue
        grew=q["salesWon"]>p["salesWon"] and q["operatingWon"]>p["operatingWon"]
        e,a0=Fraction(str(r["exitEps9m"])),Fraction(str(r["entryEps9m"]))
        multiple_down=(Fraction(str(r["exitCloseWon"]))*a0 < Fraction(str(r["entryOpenWon"]))*e) if e>0 else None
        gross=Fraction(str(r["exitCloseWon"]))/Fraction(str(r["entryOpenWon"]))
        net=gross*Fraction(9975,10025)
        rows.append({"corp":r["corp"],"code":r["code"],"year":r["year"],"bothGrew":grew,"epsGrowth":e>a0,
                     "epsGrowth10":e>=a0*Fraction(11,10)**3,"multipleDeclined":multiple_down,
                     "positivePriceReturn":net>1,"returnHurdleMet":net>=Fraction(112,100)**3})
    def summarize(members):
        return {"n":len(members),"epsGrowth":sum(r["epsGrowth"] for r in members),
                "epsGrowth10":sum(r["epsGrowth10"] for r in members),
                "positiveEpsMultipleObserved":sum(r["multipleDeclined"] is not None for r in members),
                "multipleDeclined":sum(r["multipleDeclined"] is True for r in members),
                "positivePriceReturn":sum(r["positivePriceReturn"] for r in members),
                "returnHurdleMet":sum(r["returnHurdleMet"] for r in members)}
    return {"planned":len(eps["rows"]),"matched":len(rows),"bothGrew":summarize([r for r in rows if r["bothGrew"]]),
            "notBothGrew":summarize([r for r in rows if not r["bothGrew"]]),
            "rows":rows}


def archive(folder,prior_folder):
    feed=json.loads(subprocess.check_output(["git","show","4bd2c7f:data/daily-valuation-review.json"],cwd=ROOT))
    raw={"originalDocuments":{}}
    current_rows=json.loads((folder/"manifest.json").read_bytes())
    prior_rows=json.loads((prior_folder/"manifest.json").read_bytes())
    reports={}
    for path,rows in ((folder,current_rows),(prior_folder,prior_rows)):
        for row in rows:
            code,receipt=row["code"],row["receipt"]
            b=(path/(receipt+".zip")).read_bytes()
            raw["originalDocuments"][receipt]={"receipt":receipt,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}
            match=shareholder.read_report(raw,receipt,row["financialScope"],row["periodEnd"],DAY)
            checkpoint=feed["filingNoteCheckpoint"]["issuers"][code]["documents"][receipt]
            if not match or match["documentSha256"]!=row["documentSha256"] or match["documentSha256"]!=checkpoint["documentSha256"] or match["scope"]!=checkpoint["scope"]:
                raise ValueError(f"Original EPS report did not verify: {code} {receipt}")
            reports[receipt]=match
    output={}
    for row in current_rows:
        c=reports[row["receipt"]]
        p=next((reports[r["receipt"]] for r in prior_rows if r["code"]==row["code"]),None)
        output[row["receipt"]]=shareholder.compare(c,p)
    return output


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--current-dir",type=Path)
    cli.add_argument("--prior-dir",type=Path)
    cli.add_argument("--valuation-archive",type=Path)
    cli.add_argument("--write-reference",action="store_true")
    args=cli.parse_args()
    out={"executionEnabled":False,"changesValuation":False,"historical":historical()}
    if args.current_dir and args.prior_dir:
        out["originals"]=archive(args.current_dir,args.prior_dir)
        if args.write_reference:
            shareholder.SEED.write_text(json.dumps(out["originals"],ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    if args.valuation_archive:
        paper=importlib.import_module("run-growth-paper")
        state=paper.read(args.valuation_archive)
        when=datetime.fromisoformat("2026-12-10T21:30:00+09:00")
        r=paper.replay_valuation(state,paper.read(ROOT/"scripts/shadow/growth-paper-evidence.json"),
                                paper.read(ROOT/"scripts/shadow/growth-paper-policy.json"),when)["results"]["005690"]
        capital=scenarios.build(r)["capitalSensitivity"]
        if r["reviewCeilingWon"]!=2400:
            raise ValueError("Archived review price changed")
        out["valuation"]={"priceAsOf":"2026-12-10","reviewCeilingWon":r["reviewCeilingWon"],
                          "closeWon":r["closeWon"],"capitalSensitivity":capital}
    print(json.dumps(out,ensure_ascii=True))


if __name__=="__main__":
    main()
