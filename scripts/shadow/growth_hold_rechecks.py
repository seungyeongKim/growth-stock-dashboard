"""Carry unresolved research across sessions without changing approval rules."""

from datetime import date, timedelta
import json
import re

import growth_persistence as persistence


LIMIT = 4
PINNED_LIMIT = 2
PROBE_LIMIT = 20
INTERVAL = 10
RETENTION_DAYS = 45
# Up to three groups of 20 plus the existing review panel. Do not spend
# additional API calls: the four review and twenty notice slots stay fixed.
SEEN_LIMIT = 80
RECEIPT = re.compile(r"[0-9]{14}")


def day_value(value):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def weekdays_after(day, count):
    while count:
        day += timedelta(days=1)
        count -= day.weekday() < 5
    return day.isoformat()


def load(previous, docket, choices, day, engine):
    previous = previous or {}
    old_day = day_value(previous.get("asOf"))
    if old_day is None or old_day > day:
        return {}
    stored = previous.get("holdRechecks", {}).get("queue")
    old = stored if isinstance(stored, dict) else {}
    watch = {c for c, d in docket.items() if d["status"] == "hold"}
    records = {}
    merged = persistence.candidates(previous)
    daily = previous.get("companies", {})
    latest = daily | merged
    for code in sorted(set(old) | set(latest) | watch):
        if not engine.CODE.fullmatch(code) or code in docket and code not in watch:
            continue
        row = latest.get(code, {})
        if row.get("status") == "calculated":
            continue
        if isinstance(old.get(code), dict):
            entry = dict(old[code])
        elif row.get("status") == "held" and (row.get("discovery") or code in watch):
            info = row.get("discovery", {})
            entry = {
                "lastChecked": old_day.isoformat(), "lastSeen": old_day.isoformat(),
                "lastEvidenceOn": old_day.isoformat(),
                "nextCheckOn": day.isoformat(),
                "failures": int(bool((row.get("holdDiagnostics") or {}).get("collectionFailure"))),
                "choice": {k: info[k] for k in ("track", "rank", "newInTop") if k in info}
                          | {"name": row["name"]},
                "reasons": row["reasonCodes"],
            }
        elif code in watch:
            entry = {"lastChecked": None, "lastSeen": day.isoformat(), "nextCheckOn": day.isoformat(),
                     "failures": 0, "choice": {"name": docket[code]["name"]}, "reasons": []}
        else:
            continue
        seen = day_value(entry.get("lastSeen"))
        if code in choices:
            entry.update(lastSeen=day.isoformat(), choice=choices[code])
        elif code not in watch and (seen is None or not 0 <= (day - seen).days <= RETENTION_DAYS):
            continue
        # A supplemental packet may never have made the old bounded queue.
        # Restore its recorded due date, not a fresh attempt at midnight.
        if code in merged and code not in old and row.get("status") == "held":
            handoff = row.get("recheck") or {}
            if handoff.get("checkedOn") == old_day.isoformat() or code not in daily:
                scheduled = day_value(handoff.get("nextCheckOn"))
                entry["lastChecked"] = old_day.isoformat()
                entry["nextCheckOn"] = (scheduled if scheduled and scheduled > old_day
                                         else weekdays_after(old_day, 1)).isoformat()
                entry["reasons"] = sorted(set(entry.get("reasons", [])) | set(row.get("reasonCodes") or []))
        if code in merged:
            entry.pop("researchTie", None)
            if row.get("status") == "held" and entry.get("lastChecked") == previous.get("asOf"):
                signal = persistence.review_row(row, old_day)
                if persistence.priority(signal) < 2:
                    entry["researchTie"] = {"state":signal["state"], "on":old_day.isoformat(),
                                            "receipt":signal["recentReceipt"]}
        if code in watch or all(k in entry.get("choice", {}) for k in ("name", "track", "rank")):
            records[code] = entry | {"pinned": code in watch}
    return bounded(records)


def bounded(state):
    order = sorted(state, key=lambda c: (not state[c].get("pinned"),
                                        -(day_value(state[c].get("lastSeen")) or date.min).toordinal(),
                                        state[c].get("lastChecked") or "", c))
    return {c: state[c] for c in order[:SEEN_LIMIT]}


def notices(state, mapping, day, filings, scan, key):
    """A complete index page can trigger research; it is not proof of a filing's effect."""
    end = day - timedelta(days=1)
    codes = sorted((c for c in state if mapping.get(c)),
                   key=lambda c: (state[c].get("lastProbe", ""), c))[:PROBE_LIMIT]

    def fetch(code):
        item, corp = state[code], mapping[code]
        anchor = day_value(item.get("lastEvidenceOn")) or day_value(item.get("lastSeen")) or end
        begin = min(end, max(anchor, end - timedelta(days=14)))
        params = {"crtfc_key": key, "corp_code": corp, "bgn_de": begin.strftime("%Y%m%d"),
                  "end_de": end.strftime("%Y%m%d"), "page_count": 100, "page_no": 1}
        try:
            p = json.loads(scan.fetch(f"{scan.DART}/list.json", params, attempts=1, timeout=6))
            if p["status"] == "013":
                return code, []
            rows = p["list"]
            if p["status"] != "000" or p["page_no"] != 1 or p["total_page"] != 1 or p["total_count"] != len(rows):
                return code, None
            result = []
            for row in rows:
                receipt, filed, title = row["rcept_no"], row["rcept_dt"], row["report_nm"]
                if (row["corp_code"] != corp or not RECEIPT.fullmatch(receipt) or receipt[:8] != filed or
                        not params["bgn_de"] <= filed <= params["end_de"]):
                    return code, None
                if filings.PERIODIC.search(title) or filings.CONTINUITY_EVENTS.search(title):
                    result.append(receipt)
            return code, sorted(set(result))
        except (OSError, RuntimeError, ValueError, AttributeError, KeyError, TypeError):
            return code, None

    available = dict(scan.parallel(fetch, codes, workers=4))
    for c in codes:
        state[c]["lastProbe"] = day.isoformat()
    return available


def select(state, signals, day, discovery_slots):
    due = {}
    for c, item in state.items():
        if item.get("lastChecked") == day.isoformat():
            continue
        known = set(item.get("seenReceipts", []))
        new = sorted(set(signals.get(c) or []) - known)
        if new:
            due[c] = {"trigger": "newFiling", "newReceipts": new[-8:]}
        elif (day_value(item.get("nextCheckOn")) or day) <= day:
            due[c] = {"trigger": "collectionRetry" if item.get("failures") else
                      "firstRecheck" if not item.get("lastChecked") else "scheduledRecheck", "newReceipts": []}
    rank = {"newFiling": 0, "collectionRetry": 1, "firstRecheck": 2, "scheduledRecheck": 3}
    def sort_key(c):
        entry = state[c]
        marker = entry.get("researchTie") or {}
        on = day_value(marker.get("on"))
        regular = (due[c]["trigger"] == "scheduledRecheck" and not entry.get("pinned")
                   and on and on.isoformat()==entry.get("lastChecked") and 0 < (day-on).days <= persistence.MAX_SIGNAL_AGE_DAYS
                   and RECEIPT.fullmatch(str(marker.get("receipt", ""))))
        # Never advance a due date, displace an older review or demote a new filing.
        return (rank[due[c]["trigger"]], entry.get("lastChecked") or "",
                persistence.priority(marker) if regular else 2, c)
    order = sorted(due, key=sort_key)
    discovery_limit = (discovery_slots + 1) // 2 if discovery_slots > 1 else min(1, discovery_slots)
    pinned_count = discovered_count = 0
    chosen = {}
    for c in order:
        if len(chosen) == LIMIT:
            break
        if state[c].get("pinned"):
            if pinned_count == PINNED_LIMIT:
                continue
            pinned_count += 1
        else:
            if discovered_count == discovery_limit:
                continue
            discovered_count += 1
        chosen[c] = due[c]
    return chosen, len(due) - len(chosen)


def record(state, code, choice, result, trigger, day, *, attempted, reconciled, observed_receipts=(), note_continuation=False):
    prior = state.get(code, {})
    old_reasons = set(prior.get("reasons", []))
    reasons = set(result["reasonCodes"])
    failure = bool((result.get("holdDiagnostics") or {}).get("collectionFailure"))
    compared = attempted and reconciled and not failure
    failures = min(4, prior.get("failures", 0) + 1) if failure else 0
    if not attempted:
        failures = prior.get("failures", 0)
    if failures:
        retry = min(5, 2 ** (failures - 1))
    elif not attempted:
        retry = 2
    else:
        retry = 1 if note_continuation else INTERVAL
    seen = sorted(set(prior.get("seenReceipts", [])) | set(observed_receipts) |
                  set((trigger or {}).get("newReceipts", [])))[-32:]
    next_check = weekdays_after(day, retry)
    if result["status"] == "calculated":
        state.pop(code, None)
    else:
        state[code] = prior | {
            "choice": choice, "lastSeen": prior.get("lastSeen", day.isoformat()),
            "lastChecked": day.isoformat(), "nextCheckOn": next_check, "failures": failures,
            "lastEvidenceOn": day.isoformat() if compared else prior.get("lastEvidenceOn"),
            "seenReceipts": seen, "reasons": sorted(reasons if compared else old_reasons | reasons),
        }
        state[code].pop("researchTie", None)
    if not trigger:
        return None
    return trigger | {"checkedOn": day.isoformat(),
                      "outcome": "calculated" if result["status"] == "calculated" else
                                 "collectionFailed" if failure else "stillHeld" if attempted else "notCollected",
                      "nextCheckOn": next_check if result["status"] == "held" else None,
                      "resolvedReasons": sorted(old_reasons - reasons) if compared else [],
                      "newReasons": sorted(reasons - old_reasons) if compared else []}
