"""Replay direct prior reports in the existing original-filing archive."""
import argparse
import base64
import json
from pathlib import Path

import growth_asset_efficiency as asset
import growth_filing_notes as notes
import growth_scope_roster as scope

DAY="2026-12-24"


def replay(path,ref):
    rc,kind,end=(ref[k] for k in ("receipt","scope","periodEnd"));b=path.read_bytes()
    raw={"originalDocuments":{rc:{"receipt":rc,"archiveSha256":notes.sha(b),"zipBase64":base64.b64encode(b).decode("ascii")}}}
    if not asset.valid_report(ref) or notes.sha(notes.verified_body(raw["originalDocuments"],rc))!=ref["documentSha256"]:raise ValueError("Changed original")
    result=scope.read_report(raw,rc,kind,end,DAY)
    if result and any(result["financial"][k]!=ref[k] for k in ("documentSha256","balance","income")):raise ValueError("Changed statements")
    return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ("current_dir","prior_dir","outputs"):cli.add_argument(k,type=Path)
    cli.add_argument("--write-reference",action="store_true")
    a=cli.parse_args()
    paths={p.stem.rsplit("-",1)[-1]:p for d in (a.current_dir,a.prior_dir,a.outputs/"dashboard-growth-evidence-45570685282") for p in d.rglob("*.zip")}
    out={};coverage=[]
    for rc,ref in asset.seeds().items():
        if ref["current"]["scope"]!="CFS" or not ref["prior"]:continue
        c,p=(replay(paths[ref[k]["receipt"]],ref[k]) for k in ("current","prior"))
        if cmp:=scope.compare(c,p):out[rc]=cmp
        coverage.append({"receipt":rc,"priorReceipt":ref["prior"]["receipt"],"currentRoster":bool(c),"priorRoster":bool(p),"compared":bool(cmp)})
    if a.write_reference:scope.SEED.write_text(json.dumps(out,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"coverage":coverage,"compared":{k:{f:v[f] for f in v if f not in {"current","prior"}} for k,v in out.items()}},ensure_ascii=True))
