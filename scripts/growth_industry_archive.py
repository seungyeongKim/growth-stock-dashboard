"""Preserve observed KIND classifications without inferring historical industries."""

from collections import Counter
from datetime import datetime, timedelta
import json
import os
import re
import tempfile

from growth_selection_audit import digest


MODE = "kindIndustryObservation"
SOURCE = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=loadInitPage&scrnmode=1"
MARKET_TO_CLASS = {"KOSPI": "Y", "KOSDAQ": "K"}
CODE = re.compile(r"[0-9A-Z]{6}")
CORP = re.compile(r"[0-9]{8}")
MIN_MARKET = {"KOSPI": 650, "KOSDAQ": 1400}
KST = timedelta(hours=9)


def classification(value):
    return value.strip() if isinstance(value, str) and value.strip() not in {"", "-", "미분류", "미확인"} else None


def coverage(rows):
    totals = Counter(item[0] for item in rows.values())
    named = Counter(row[0] for row in rows.values() if row[1] is not None)
    linked = sum(row[1] is not None and row[2] is not None for row in rows.values())
    if any(totals[board] < minimum or named[board] * 100 < totals[board] * 95 for board, minimum in MIN_MARKET.items()):
        raise ValueError("KIND classification coverage below minimum")
    return {"boards": dict(totals), "issuers": len(rows), "withIndustry": sum(named.values()), "withIndustryAndDartId": linked}


def freeze(markets, mappings, started, observed, mapping_source):
    rows = {}
    if set(markets) != set(MARKET_TO_CLASS):
        raise ValueError("Both KIND markets are required")
    for market, entries in sorted(markets.items()):
        for code, item in sorted(entries.items()):
            if not CODE.fullmatch(code) or item["market"] != market or code in rows:
                raise ValueError("Ambiguous KIND issuer identity")
            corp = mappings.get(code)
            rows[code] = [market, classification(item["industry"]), corp if isinstance(corp, str) and CORP.fullmatch(corp) else None]
    body = {"schema": 1, "mode": MODE, "source": SOURCE, "date": observed.date().isoformat(),
            "startedAt": started.isoformat(timespec="seconds"), "capturedAt": observed.isoformat(timespec="seconds"),
            "mappingSource": mapping_source, "executionEnabled": False, "coverage": coverage(rows), "rows": rows}
    report = body | {"snapshotSha256": digest(body)}
    validate(report, observed.date())
    return report


def validate(snapshot, day):
    body = {k: v for k, v in snapshot.items() if k != "snapshotSha256"}
    if (snapshot.get("schema") != 1 or snapshot.get("mode") != MODE or snapshot.get("source") != SOURCE or
            snapshot.get("executionEnabled") is not False or snapshot.get("date") != day.isoformat() or
            snapshot.get("snapshotSha256") != digest(body)):
        raise ValueError("Unverified KIND snapshot or different evidence date")
    started, captured = (datetime.fromisoformat(snapshot[k]) for k in ("startedAt", "capturedAt"))
    if (started.utcoffset() != KST or captured.utcoffset() != KST or
            started.date() != day or captured.date() != day or started > captured):
        raise ValueError("KIND time window does not prove one local date")
    rows = snapshot["rows"]
    for code, row in rows.items():
        if (not CODE.fullmatch(code) or not isinstance(row, list) or len(row) != 3 or row[0] not in MARKET_TO_CLASS or
                (row[1] is not None and (classification(row[1]) != row[1] or len(row[1]) > 130)) or
                (row[2] is not None and not CORP.fullmatch(row[2]))):
            raise ValueError("Invalid KIND classification row")
    if snapshot["coverage"] != coverage(rows):
        raise ValueError("KIND snapshot totals do not match")
    return rows


def save(directory, report):
    directory.mkdir(parents=True, exist_ok=True)
    day = datetime.fromisoformat(report["capturedAt"]).date()
    path = directory / f"{day}.json"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=directory, delete=False) as handle:
        name = handle.name
        json.dump(report, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")
    try:
        try:
            os.link(name, path)
            return "archived"
        except FileExistsError:
            validate(json.loads(path.read_text(encoding="utf-8")), day)
            return "alreadyArchived"
    finally:
        os.unlink(name)


def attribution(rows, issuer):
    if rows is None:
        return None, "cutoffSnapshotMissing"
    entry = rows.get(issuer["code"])
    if entry is None:
        return None, "notListedInCutoffSnapshot"
    board, industry, corp = entry
    if not corp or issuer["corp"] != corp or issuer["market"] != MARKET_TO_CLASS[board]:
        return None, "issuerIdentityUnconfirmed"
    return (industry, "datedKindVerified") if industry else (None, "industryLabelMissing")
