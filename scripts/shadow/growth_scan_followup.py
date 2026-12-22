"""Identify one newer, same-session market scan for a candidate-only review."""

from datetime import time, timedelta


class Skip(ValueError):
    pass


def before_next_open(now, session):
    next_day = session + timedelta(days=1)
    while next_day.weekday() >= 5:
        next_day += timedelta(days=1)
    return (now.date() < next_day or (now.date() == next_day and now.time() < time(9)))


def same_session(scan, session, now, tracks, local):
    try:
        scanned = local(scan["updatedAt"])
        times = [local(row["priceTime"]) for track in tracks for row in scan["tracks"][track]["items"]]
        if scanned <= now and times and all(t.date() == session and t <= scanned for t in times):
            return scanned
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return None


def basis(previous, scan, now, tracks, local):
    if (not previous or previous.get("schema") != 1 or previous.get("executionEnabled") is not False or
            previous.get("mode") != "dailyCollection" or not previous.get("companies")):
        raise Skip("noDailyReviewToSupplement")
    if previous.get("scanFollowup") is not None:
        raise Skip("followupAlreadyPublished")
    try:
        observed = local(previous["observedAt"])
        if (previous["asOf"] != observed.date().isoformat() or observed > now or observed.weekday() >= 5 or
                observed.time() < time(16) or not before_next_open(now, observed.date())):
            raise Skip("outsideFollowupWindow")
    except Skip:
        raise
    except (AttributeError, KeyError, TypeError, ValueError):
        raise Skip("scanSessionNotProven") from None
    used = previous.get("discovery", {}).get("screenedAt")
    try:
        if used and local(scan["updatedAt"]) <= local(used):
            raise Skip("noNewScan")
    except Skip:
        raise
    except (AttributeError, KeyError, TypeError, ValueError):
        raise Skip("scanSessionNotProven") from None
    scanned = same_session(scan, observed.date(), now, tracks, local)
    if not scanned:
        raise Skip("scanSessionNotProven")
    return observed, scanned


def last_discovery(previous):
    previous = previous or {}
    return (previous.get("scanFollowup") or {}).get("discovery") or previous.get("discovery", {})


def append(previous, supplement, scanned, completed, verified, note_state, hold_queue):
    if (previous.get("scanFollowup") is not None or previous["asOf"] != supplement["asOf"] or
            supplement["executionEnabled"] is not False or len(supplement["companies"]) > 8 or
            set(previous["companies"]) & set(supplement["companies"])):
        raise ValueError("Supplement would replace an existing valuation; no data was changed.")
    rows = supplement["companies"]
    diagnostics = {k: supplement[k] for k in ("cbEvidenceCoverage", "filingNoteContinuity", "reviewEvidenceHealth") if k in supplement}
    timing_fields = {"entryTimingComparison", "entryTimingHealth"} & supplement.keys()
    if timing_fields:
        # Never confuse an older public preview with the durable timing state.
        previous = {k: v for k, v in previous.items() if k not in {"entryTimingComparison", "entryTimingHealth"}}
    first_entry = {k: supplement[k] for k in ("firstEntryEvidence", "valuationWatch", "fundamentalHistory", *sorted(timing_fields)) if k in supplement}
    return previous | {
        "filingNoteCheckpoint": note_state,
        "holdRechecks": previous.get("holdRechecks", {}) | {"queue": hold_queue},
        "scanFollowup": {"asOf": previous["asOf"], "scanAt": scanned.isoformat(timespec="seconds"),
                         "collectedAt": completed.isoformat(timespec="seconds"), "executionEnabled": False,
                         "verifiedCloses": verified, "companies": rows, "counts": supplement["counts"],
                         "discovery": supplement["discovery"]} | diagnostics,
    } | first_entry
