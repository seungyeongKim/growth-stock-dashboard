"""Use the KRX cash market's published annual holiday table, not price gaps."""

from datetime import date, datetime, timedelta
from http.cookiejar import CookieJar
import json
import re
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener


ROOT = "https://open.krx.co.kr"
SOURCE = ROOT + "/contents/MKD/01/0110/01100305/MKD01100305.jsp"
FORM = "MKD/01/0110/01100305/mkd01100305_01"
LIMIT = 96_000
TIMEOUT = 5


def parse(year, payload):
    rows = payload["block1"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("No official KRX holiday table for this year")
    closures = set()
    for row in rows:
        stamp = row["calnd_dd"]
        day = date.fromisoformat(stamp)
        if (stamp != day.isoformat() or day.year != year or row.get("calnd_dd_dy") != stamp or
                not isinstance(row.get("holdy_nm"), str) or not row["holdy_nm"].strip() or stamp in closures):
            raise ValueError("Unexpected KRX holiday table identity")
        closures.add(stamp)
    return sorted(closures)


def validate(calendar):
    for year, row in calendar.items():
        if (not re.fullmatch(r"[0-9]{4}", year) or row["source"] != SOURCE or row["market"] != "KRX" or
                datetime.fromisoformat(row["checkedAt"]).utcoffset() != timedelta(hours=9)):
            raise ValueError("Unverified KRX calendar provenance")
        days = [date.fromisoformat(stamp) for stamp in row["closures"]]
        if (len(set(days)) != len(days) or any(day.isoformat() != stamp or day.year != int(year)
                                               for day, stamp in zip(days, row["closures"], strict=True)) or
                {((day.month - 1) // 3) for day in days} != {0, 1, 2, 3} or
                not any(day.month == 12 and day.day >= 26 for day in days)):
            raise ValueError("Official table does not yet cover the full KRX year")


def fetch(year, checked_at, *, opener=None):
    opener = opener or build_opener(HTTPCookieProcessor(CookieJar()))

    def read(path, accept, form=None):
        req = Request(ROOT+path, data=urlencode(form).encode("ascii") if form else None,
                      headers={"Referer": SOURCE, "Accept": accept, "User-Agent": "Mozilla/5.0"})
        with opener.open(req, timeout=TIMEOUT) as response:
            raw = response.read(LIMIT+1)
        if len(raw) > LIMIT:
            raise ValueError("Unexpected annual calendar response size")
        return raw

    token = read("/contents/COM/GenerateOTP.jspx?"+urlencode({"name": "form", "bld": FORM}), "text/plain").decode().strip()
    if not re.fullmatch(r"[A-Za-z0-9+/=]{16,512}", token):
        raise ValueError("Public KRX calendar form unavailable")
    raw = read("/contents/OPN/99/OPN99000001.jspx", "application/json",
               {"code": token, "gridTp": "KRX", "search_bas_yy": year, "lang": "ko"})
    row = {"source": SOURCE, "market": "KRX", "checkedAt": checked_at.isoformat(timespec="seconds"),
           "closures": parse(year, json.loads(raw))}
    validate({str(year): row})
    return row


def state(day, calendar):
    if day.weekday() >= 5:
        return "closed"
    row = calendar.get(str(day.year))
    if row is None:
        return "unknown"
    return "closed" if day.isoformat() in row["closures"] else "scheduled"


def next_session(start, stop, calendar):
    while start <= stop:
        status = state(start, calendar)
        if status != "closed":
            return (start.isoformat(), status)
        start += timedelta(days=1)
    return None, "closed"
