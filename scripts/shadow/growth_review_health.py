"""Coverage of review-only evidence, separate from approval of any price."""

from collections import Counter
from datetime import date, datetime


RECORDED = {"recorded", "unchangedBasis"}
HOLD_TOPICS = ("collectionFailure", "interpretationNeeded", "confirmedWeakness")


def hold_summary(results):
    held = [r for r in results.values() if r.get("status") == "held"]
    counts = dict.fromkeys(HOLD_TOPICS, 0)
    unclassified = 0
    for row in held:
        d = row.get("holdDiagnostics") or {}
        if not isinstance(d, dict):
            d = {}
        found = [k for k in HOLD_TOPICS if isinstance(d.get(k), list) and d[k]]
        if not found:
            unclassified += 1
        for k in found:
            counts[k] += 1
    return {"held": len(held), "categoriesOverlap": True, **counts, "unclassified": unclassified}


def peer_state(market_scan, snapshot, session):
    pack = (market_scan or {}).get("industryMultipleReference") if isinstance(market_scan, dict) else None
    if pack is None:
        return {"state": "awaitingFirstUniverseScan"}
    if snapshot is not None:
        p, _ = snapshot
        return {"state": "available", "quoteDate": p["quoteDate"], "eligible": p["eligible"], "matched": p["matched"]}
    try:
        quote = date.fromisoformat(pack["quoteDate"])
        if (date.fromisoformat(session)-quote).days > 7:
            return {"state": "awaitingFreshUniverseScan", "quoteDate": quote.isoformat()}
        if datetime.fromisoformat(market_scan["updatedAt"]).date() > date.fromisoformat(session):
            return {"state": "scanAfterReviewCutoff", "quoteDate": quote.isoformat()}
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return {"state": "unverifiedSnapshot"}


def build(session, watched, monitored, requested, results, market_scan, snapshot, *, followup=False):
    active = {c: r for c, r in watched.items() if c in monitored and r.get("lastMonitoredOn") == session}
    full = {c: r for c, r in active.items() if c in requested and r.get("lastFullReviewOn") == session and
            r.get("state") == "recalculated"}
    outcomes = {"normalizedHistory": Counter(), "valueRevision": Counter()}
    gaps = []
    for c, record in full.items():
        check = record.get("latestReviewedEvidenceCheck") or {}
        valid = check.get("asOf") == session and check.get("usedForValuation") is False
        for topic, counts in outcomes.items():
            status = check.get(topic) if valid else "missingOutcome"
            if status not in {"recorded", "unchangedBasis", "inputUnverified", "archiveUnverified"}:
                status = "missingOutcome"
            if status in RECORDED and (topic == "normalizedHistory" and record.get("normalizedHistoryStatus") != "reviewedEvidenceStored" or
                                       topic == "valueRevision" and record.get("valueRevisionIdentityVerified") is not True):
                status = "archiveUnverified"
            counts[status] += 1
            if status not in RECORDED:
                gaps.append({"code": c, "topic": topic, "state": status})
    peers = peer_state(market_scan, snapshot, session)
    refs = {c for c, r in results.items() if ((r.get("thesisReview") or {}).get("valuationAssumptionSupport") or {}).get("universeIndustryPeers")}
    refs |= {c for c, r in active.items() if (r.get("valuationAssumptionSupport") or {}).get("universeIndustryPeers")}
    peers["attachedCompanies"] = len(refs)
    return {"schema": 1, "asOf": session, "scope": "supplement" if followup else "daily",
            "usedForValuation": False, "executionEnabled": False,
            "status": "incomplete" if gaps or peers["state"] == "unverifiedSnapshot" else
                      "awaitingEvidence" if (requested and not full) or peers["state"] != "available" else "checked",
            "tracked": len(watched), "monitored": len(active), "fullReviewRequested": len(requested),
            "fullApproved": len(full), "recordOutcomes": {k: dict(v) for k, v in outcomes.items()},
            "storedCompanies": {"normalizedHistory": sum(isinstance(r.get("normalizedHistory"), dict) for r in watched.values()),
                                "valueRevision": sum(isinstance(r.get("valueRevisionHistory"), dict) for r in watched.values())},
            "peerSnapshot": peers, "archiveGaps": gaps, "holds": hold_summary(results)}
