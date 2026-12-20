"""Historical observations may contextualize a scenario but must never authorize its assumptions."""

from functools import lru_cache
import json
from pathlib import Path
import re


REFERENCE = Path(__file__).resolve().parents[2] / "research/growth-assumption-basis-2026-12-17.json"


def count(n, maximum):
    return type(n) is int and 0 <= n <= maximum


def valid_reference(report):
    return (isinstance(report, dict) and report.get("schema") == 1 and report.get("mode") == "archivedEpsAndMultipleAssumptionReference" and
            report.get("executionEnabled") is False and report.get("changesValuation") is False and report.get("changesSelectionRules") is False and
            isinstance(report.get("asOf"), str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", report["asOf"])) and
            isinstance(report.get("originalResultSha256"), str) and bool(re.fullmatch(r"[a-f0-9]{64}", report["originalResultSha256"])))


@lru_cache(maxsize=1)
def load():
    try:
        data = json.loads(REFERENCE.read_bytes())
    except (OSError, ValueError):
        return None
    return data if valid_reference(data) else None


def load_for_session(as_of):
    report = load()
    if (report and isinstance(as_of, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of) and
            as_of >= report["asOf"]):
        return report
    return None


def joint_reference(report, growth_bps, multiple, assumptions):
    """Exact archived grid cell only; a reported-EPS proxy is not normalized earnings or a forecast."""
    if not valid_reference(report) or type(growth_bps) is not int or growth_bps % 100 or type(multiple) is not int:
        return None
    model = report.get("model")
    if (not isinstance(model, dict) or not isinstance(assumptions, dict) or
            model.get("years") != 3 or assumptions.get("valueYears") != 3 or model.get("requiredReturnPct") != 12 or
            assumptions.get("valueReturnBps") != 1200 or model.get("feeBpsPerSide") != 25 or assumptions.get("assumedFeeBpsPerSide") != 25):
        return None
    groups = report.get("groups")
    group = groups.get("pooled") if isinstance(groups, dict) else None
    if not isinstance(group, dict) or not isinstance(group.get("scenarioGrid"), list):
        return None
    planned, paired = group.get("planned"), group.get("paired")
    if type(planned) is not int or planned < 1 or not count(paired, planned) or not paired:
        return None
    cells = [c for c in group.get("scenarioGrid", []) if isinstance(c, dict) and
             c.get("growthPct") == growth_bps//100 and c.get("exitMultiple") == multiple]
    if len(cells) != 1:
        return None
    cell = cells[0]
    joint, picked, both, target = (cell.get(k) for k in ("observedJointAchievement", "entryGatePicked", "pickedAchievingBoth", "pickedPriceOnlyReturnTargetMet"))
    if not count(joint, paired) or not count(picked, paired) or not count(both, min(joint, picked)) or not count(target, picked):
        return None
    return {"asOf": report["asOf"], "basis": "historicalReportedBasicEpsAnnualizedProxy", "usedForValuation": False,
            "planned": planned, "paired": paired, "bothAssumptionsObserved": joint, "proxyEntryGatePicked": picked,
            "pickedPriceOnlyReturnTargetMet": target, "terminalMultipleVerified": False}


def own_multiple_reference(report, code):
    if not valid_reference(report):
        return None
    item = report.get("ownAnnualHynix")
    if not isinstance(item, dict) or item.get("code") != code or item.get("basis") != "ownAnnualDilutedTrailingMultiple" or item.get("terminalMultipleVerified") is not False:
        return None
    rows = item.get("observations")
    summary = item.get("positiveEpsSummary")
    if (not isinstance(summary, dict) or not isinstance(rows, list) or not rows or not count(summary.get("n"), len(rows)) or
            not summary["n"] or not count(item.get("lossYears"), len(rows)) or summary["n"] + item["lossYears"] != len(rows)):
        return None
    values = [summary.get(k) for k in ("min", "median", "max")]
    if not all(type(v) in (int, float) and 0 < v < 1e6 for v in values) or not values[0] <= values[1] <= values[2]:
        return None
    if not isinstance(item.get("asOf"), str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item["asOf"]):
        return None
    return {"basis": item["basis"], "asOf": item["asOf"], "positiveYears": summary["n"], "lossYears": item["lossYears"],
            "trailingPERMin": values[0], "trailingPERMedian": values[1], "trailingPERMax": values[2],
            "terminalMultipleVerified": False, "usedForValuation": False}
