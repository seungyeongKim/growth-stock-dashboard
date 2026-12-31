"""Recover missing interim splits for research only; never fill the daily pricing inputs."""
from datetime import date, datetime, timezone, timedelta
from time import monotonic
import http.client
import re

import growth_owner_source as src
import growth_momentum as momentum
from growth_owner_source import require

FIELDS = momentum.FIELDS
LABELS = {"salesWon": r"매출액(?:\(매출액\))?|매출|수익(?:\(매출액\))?|영업수익",
          "operatingWon": src.TERMS["operatingWon"]}


def read_table(body, end, scope):
    tb = src.title_rows(body, end, "income", scope)
    unit = src.UNITS[src.rows(body)[0][-1][0]]
    require(len(tb[0]) == 3 and not tb[0][0] and tb[1] == ["3개월", "누적"] * 2, "quarterHeader")
    # Do not substitute EPS, net income, product revenue or a segment subtotal.
    result = {k:{} for k in ("single","cumulative","comparisonSingle","comparisonCumulative")}
    for field, pattern in LABELS.items():
        r = tb[src.unique(tb, pattern)]
        require(len(r) == 5, "quarterColumns")
        for part, cell in zip(result.values(), r[1:], strict=True):
            part[field] = src.won(cell) * unit
    require(all(momentum.valid_period(x) for x in result.values()), "invalidAmount")
    return result | {"unitWon":unit}


def check_api(code, row, entry, day):
    f = entry["reportedApi"]["value"]
    refs = f["receipts"]
    end = date.fromisoformat(f["periodEnd"])
    prior = end.replace(year=end.year-1)
    require(entry["code"] == code and entry["scope"] == f["scope"] in ("CFS","OFS")
            and entry["recentReceipt"] == refs["recent"] and entry["periodEnd"] == f["periodEnd"]
            and entry["usedForValuation"] is False and f["usedForValuation"] is False
            and f["basis"] == "reportedDartStatementRows" and f["observedOn"] == entry["reportedApi"]["source"]["observedOn"]
            and end.strftime("%m-%d") in ("06-30","09-30")
            and prior <= momentum.receipt_day(refs["prior"]) < end <= momentum.receipt_day(refs["recent"])
            <= date.fromisoformat(f["observedOn"]) <= day and momentum.receipt_day(refs["recent"]) < day,
            "unboundPeriod")
    require(set(FIELDS) <= set(f["directPriorMatchedFields"]) and
            all(momentum.valid_period(f["periods"][k]) for k in ("recent","prior","directPrior")) and
            all(f["periods"]["prior"][k]==f["periods"]["directPrior"][k] for k in FIELDS), "priorApiMismatch")
    if "accountingFacts" in row:
        live = row["accountingFacts"]
        require(all(live[k] == f[k] for k in ("periodEnd","scope","receipts","basis","usedForValuation"))
                and live["observedOn"] == day.isoformat() and set(FIELDS)<=set(live["directPriorMatchedFields"])
                and all(momentum.valid_period(live["periods"][p]) and
                        all(live["periods"][p][k] == f["periods"][p][k] for k in FIELDS)
                        for p in ("recent","prior","directPrior")), "liveConflict")
    return f


def collect(name, f, read):
    pair = {}
    end = date.fromisoformat(f["periodEnd"])
    for key, dt in (("recent",end),("prior",end.replace(year=end.year-1))):
        receipt = f["receipts"][key]
        section = src.bound_sections(read,receipt,name,dt.isoformat(),f["scope"])
        body, doc = section("windowIncome")
        pair[key] = read_table(body,dt.isoformat(),f["scope"]) | {"receipt":receipt,"document":doc}
    return pair


def reconcile(pair, entry, f):
    new, old = pair["recent"], pair["prior"]
    for key,x in pair.items():
        receipt = f["receipts"][key]
        doc = x["document"]
        require(x["receipt"] == receipt == doc["versions"][0] == max(doc["versions"]) and
                type(x["unitWon"]) is int and doc["corrected"] is (len(doc["versions"]) > 1) and
                doc["link"].startswith(src.BASE+"report/viewer.do?rcpNo="+receipt+"&") and
                re.fullmatch("[a-f0-9]{64}",doc["sha256"]) and x["unitWon"] in src.UNITS.values()
                and momentum.valid_period(x["single"]) and momentum.valid_period(x["cumulative"]),
                "invalidDocument")
        require(all(x["cumulative"][k] == f["periods"][key][k] for k in FIELDS),"originalApiMismatch")
    require(all(momentum.valid_period(new[k]) for k in ("comparisonSingle","comparisonCumulative")) and
            new["comparisonSingle"] == old["single"] and new["comparisonCumulative"] == old["cumulative"],
            "priorOriginalMismatch")
    # Previously retained independent extractions are vetoes, never averaged.
    for field, sides in (("quarterCheck",("current","prior")),("comparativeQuarter",("current","prior")),
                         ("standaloneQuarter",("amounts",))):
        saved = (entry.get(field) or {}).get("value")
        if not saved:
            continue
        require(saved.get("priorReceipt",old["receipt"])==old["receipt"] and
                saved.get("receipt",saved.get("recentReceipt"))==new["receipt"] and
                saved["scope"]==f["scope"] and saved["periodEnd"]==f["periodEnd"],"otherScope")
        data = saved.get("periods",saved)
        for column,doc in zip(sides,(new,old)):
            require(all(data[column][k]==doc["single"][k] for k in FIELDS),"otherQuarterMismatch")
    check = momentum.compare_interim(new["single"],old["single"],new["cumulative"],old["cumulative"])
    require(check,"noEarlierPeriod")
    return {"schema":1,"basis":"pairedDartIncomeStatements","usedForValuation":False,"scope":f["scope"],
            "periodEnd":f["periodEnd"],"recentReceipt":new["receipt"],"priorReceipt":old["receipt"]} | check


def supplement(book, feed, report, *, read=None, seconds=70, today=None):
    import growth_persistence as persistence
    if not report:
        return
    day = date.fromisoformat(feed["asOf"])
    observed = today or datetime.now(timezone(timedelta(hours=9))).date()
    deadline = monotonic()+seconds
    cache = {}
    def limited(link):
        if link not in cache:
            require(monotonic()<deadline,"timeBudget")
            cache[link]=read(link)
        return cache[link]
    by_code = {}
    for entry in book["records"].values():
        if entry.get("reportedApi"):
            by_code.setdefault(entry["code"],[]).append(entry)
    gaps = {}
    # Give unresolved reports first use of the bounded DART budget.
    rows = persistence.candidates(feed)
    cached = {k for k,entries in by_code.items() if any(e.get("interimOriginals") for e in entries)}
    for code in sorted(rows, key=lambda k:(k in cached,k)):
        row = rows[code]
        if report["items"][code]["state"] != persistence.NO_DATA:
            continue
        try:
            # Do not substitute a different receipt/scope when the active filing is absent.
            matches = by_code.get(code,[])
            if "accountingFacts" in row:
                live = row["accountingFacts"]
                matches = [x for x in matches if x["recentReceipt"]==live["receipts"]["recent"] and x["scope"]==live["scope"]]
            require(len(matches)==1,"unboundPeriod")
            entry = matches[0]
            f = check_api(code,row,entry,day)
            require(book["records"].get(":".join((code,f["scope"],f["receipts"]["recent"]))) is entry, "unboundRecord")
            saved = entry.get("interimOriginals") or {}
            if read is None:
                if not saved:
                    gaps[code]="originalPending"
                    continue
                packet = saved
            else:
                require(day <= observed, "unboundPeriod")
                pair = collect(row["name"],f,limited)
                packet = {"checkedOn":observed.isoformat(),"name":row["name"],"documents":pair,
                          "usedForValuation":False,"executionEnabled":False}
            require(packet["name"]==row["name"] and packet["usedForValuation"] is False and
                    packet["executionEnabled"] is False and day <= date.fromisoformat(packet["checkedOn"]) <= observed,
                    "unboundPeriod")
            t = reconcile(packet["documents"],entry,f)
            signal = persistence.classify(row,f,t)
            entry["interimOriginals"] = packet
            report["items"][code] = signal | {"originalMomentum":t}
        except src.Gap as exc:
            gaps[code]=str(exc)
        except (ValueError, LookupError, TypeError, AttributeError, ArithmeticError):
            gaps[code]="invalidEvidence"
        except (OSError, http.client.HTTPException):
            gaps[code]="sourceUnavailable"
    if gaps:
        report["originalGaps"]=gaps

    # Reuse the issuer and report checks above without changing the daily feed.
    import growth_interim_cash as cash
    deadline=monotonic()+seconds
    pending={}
    for code,signal in report["items"].items():
        if not signal.get("originalMomentum") or signal["state"]!="cashPending":
            continue
        entry=book["records"][":".join((code,signal["scope"],signal["recentReceipt"]))]
        packet=entry["interimOriginals"]
        facts=entry["reportedApi"]["value"]
        try:
            if read is None:
                if not packet.get("cashDocuments"):
                    pending[code]="pendingCashSource"
                    continue
                pair=packet["cashDocuments"]
            else:
                pair=cash.fetch_pair(rows[code]["name"],facts,limited)
                packet["cashDocuments"]=pair
            result=cash.match(pair,facts,entry)
            t=signal["originalMomentum"]
            checked=persistence.classify(rows[code],facts,t,original_cash=result)
            report["items"][code]=checked | {"originalMomentum":t,"originalCash":result}
        except src.Gap as exc:
            pending[code]=str(exc)
        except (ValueError,LookupError,TypeError,AttributeError,ArithmeticError):
            pending[code]="invalidCashProof"
        except (OSError,http.client.HTTPException):
            pending[code]="cashSourceUnavailable"
    if pending:
        report["cashGaps"]=pending
