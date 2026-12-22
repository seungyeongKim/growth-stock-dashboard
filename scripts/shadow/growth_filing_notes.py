"""Read filing evidence without treating a keyword or missing row as a completed review."""

import base64
from hashlib import sha256
from html.parser import HTMLParser
import io
from pathlib import PurePosixPath
import re
from zipfile import BadZipFile, ZipFile


PUBLIC = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
MAX_ZIP = 5_000_000
MAX_XML = 20_000_000
LIMIT = 12
CAPITAL = re.compile(r"전환가능(?:한)?주식수|전환가액|미상환전환사채|전환사채|교환사채|전환우선주|"
                     r"상환우선주|신주인수권|주식매수선택권|전환권행사|전환청구")
SCOPE = re.compile(r"연결대상.{0,12}(?:편입|제외|변동)|(?:신규연결|연결제외)|"
                   r"사업결합|영업양수|영업양도|흡수합병|인적분할|물적분할|지배력(?:획득|상실)")
EARNINGS = re.compile(r"마일스톤|milestone|일회성|공정가치.{0,18}평가(?:이익|손실)|"
                      r"평가이익|처분이익|염가매수차익|채무면제이익|정부보조금수익|중단영업|투자부문", re.I)
REVENUE = re.compile(r"매출|수익|부문")
FUTURE = re.compile(r"계약조건|수취조건|이벤트달성시|최대수령가능|취득예정|향후.{0,20}가능")
NONE = re.compile(r"(?:없습니다|없음|해당사항없음|미발행|해당없음)[.。]?$")
DATE = re.compile(r"20\d{2}[./년-]\s*\d{1,2}")
AMOUNT = re.compile(r"\d{1,3}(?:,\d{3})+|(?:\d+\.*\d*)(?:억원|백만원|천원|원|주\b)")
PERCENT = re.compile(r"-?\d+(?:\.\d+)?\s*%")
ZERO_FIELDS = {
    "earnings": ({"유형자산처분이익", "무형자산처분이익", "투자부동산처분이익",
                  "파생상품평가이익", "파생상품평가손실"}, {"원", "천원", "백만원", "억원"}),
    "dilution": ({"미상환전환사채", "미행사주식매수선택권"}, {"원", "천원", "백만원", "억원", "주"}),
}


def clean(text):
    return " ".join(text.replace("\u200b", "").split())


def compact(text):
    return re.sub(r"\s+", "", text)


class Blocks(HTMLParser):
    """Read only text, headings and table cells from the official XML or its HTML rendering."""

    HEADINGS = {"title", "subtitle", "h1", "h2", "h3", "h4"}
    TEXT = HEADINGS | {"p", "pgroup", "caption"}
    CELL = {"td", "th", "tu", "te"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.text, self.row, self.cell = None, None, None
        self.table_depth, self.table_no, self.hidden = 0, 0, 0

    def add(self, kind, parts, table=None):
        values = [clean(p) for p in parts]
        if values and any(values):
            self.blocks.append((kind, values, table))

    def flush(self):
        if self.text is not None:
            tag, parts = self.text
            self.add("heading" if tag in self.HEADINGS else "text", ["".join(parts)])
            self.text = None

    def flush_cell(self):
        if self.row is not None and self.cell is not None:
            self.row.append("".join(self.cell))
        self.cell = None

    def flush_row(self):
        self.flush_cell()
        if self.row is not None:
            self.add("row", self.row, self.table_no)
            self.row = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if self.hidden:
            return
        if tag == "table":
            if not self.table_depth:
                self.flush()
                self.table_no += 1
            self.table_depth += 1
        elif self.table_depth == 1 and tag == "tr":
            self.flush_row()
            self.row = []
        elif self.row is not None and self.table_depth == 1 and tag in self.CELL:
            self.flush_cell()
            self.cell = []
        elif tag == "br":
            self.handle_data(" ")
        elif not self.table_depth and tag in self.TEXT:
            self.flush()
            self.text = (tag, [])

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        if self.hidden:
            return
        if tag == "table" and self.table_depth:
            if self.table_depth == 1:
                self.flush_row()
            self.table_depth -= 1
        elif self.table_depth == 1 and tag == "tr":
            self.flush_row()
        elif self.table_depth == 1 and tag in self.CELL:
            self.flush_cell()
        elif self.text and tag == self.text[0]:
            self.flush()

    def handle_data(self, data):
        if self.hidden:
            return
        if self.cell is not None and self.table_depth == 1:
            self.cell.append(data)
        elif self.text is not None and not self.table_depth:
            self.text[1].append(data)


def sha(data):
    return sha256(data).hexdigest()


def unwrap(raw, receipt):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_ZIP:
        raise ValueError("documentArchiveSizeInvalid")
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            matching = [item for item in archive.infolist()
                        if PurePosixPath(item.filename).name == receipt+".xml" and not item.is_dir()]
            if len(matching) != 1 or not 0 < matching[0].file_size <= MAX_XML:
                raise ValueError("receiptDocumentUnavailableOrAmbiguous")
            return archive.read(matching[0])
    except (BadZipFile, OSError, RuntimeError) as ex:
        raise ValueError("documentArchiveUnreadable") from ex


def archive_item(raw, receipt):
    unwrap(raw, receipt)
    return {"receipt": receipt, "archiveSha256": sha(raw), "zipBase64": base64.b64encode(raw).decode("ascii")}


def text_bytes(raw):
    if len(raw) > MAX_XML or b"<!ENTITY" in raw.upper():
        raise ValueError("documentTextUnsupported")
    for codec in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(codec)
        except UnicodeDecodeError:
            continue
    raise ValueError("documentEncodingUnsupported")


def heading(v):
    s = compact(v)
    match = re.fullmatch(r"(?:\d+[.\-])?((?:연결)?재무제표주석|주요제품및서비스|"
                         r"연결대상종속회사(?:개황|의변동내용)|증권의발행을통한자금조달에관한사항|주식의총수등)", s)
    return match[1] if match else None


def concrete(cells, text):
    return bool(AMOUNT.search(text) or DATE.search(text) or any(re.fullmatch(r"[1-9]\d{1,11}", x) for x in cells))


def classify(cells, region, kind):
    text = clean(" ".join(cells))
    flat = compact(text)
    terms = concrete(cells, text)
    if NONE.search(flat) and not terms:
        return []
    found = []
    if CAPITAL.search(flat):
        in_funding = region in {"증권의발행을통한자금조달에관한사항", "주식의총수등"}
        explicit = bool(re.search(r"발행하였|미상환.{0,16}(?:잔액|사채)|부여하였|전환청구", flat))
        numeric_row = kind == "row" and (CAPITAL.search(compact(cells[0])) or in_funding)
        if terms and (explicit or numeric_row):
            found.append(("dilution", "capitalTerms", True))
        elif re.search(r"전환가능(?:한)?주식수|전환가액", flat):
            found.append(("dilution", "capitalTableHeader", False))
    if SCOPE.search(flat):
        if (DATE.search(text) or re.search(r"편입\s*\(|제외\s*\(|취득하였|인수하였|합병하였|설립하였", text)
            or (kind == "row" and len(cells) >= 3 and any(x not in ("", "-", "신규 연결", "연결 제외")
                                                         for x in cells[1:]))):
            found.append(("scope", "reportedScopeChange", True))
    if EARNINGS.search(flat):
        if FUTURE.search(flat):
            found.append(("earnings", "contingentTermsNotEarned", False))
        elif terms and (kind == "row" or re.search(r"인식|수령|수취", flat)):
            label = "reportedSalesMix" if region == "주요제품및서비스" or REVENUE.search(cells[0]) else "amountForNormalizationReview"
            found.append(("earnings", label, True))
    return found


def automatic_resolution(cells, scope, region, category, nature, kind):
    """An explicit zero-valued line can be resolved, not the entire topic or instrument universe."""
    if (kind != "row" or region != ("연결재무제표주석" if scope == "CFS" else "재무제표주석") or
            len(cells) < 2 or category not in ZERO_FIELDS or
            nature not in {"amountForNormalizationReview", "capitalTerms"}):
        return None
    labels, units = ZERO_FIELDS[category]
    if compact(cells[0]) not in labels:
        return None
    # Do not interpret a dash, blank, unlabeled column, or mixed nonzero values as zero.
    amounts = [re.fullmatch(r"0(?:\.0+)?(원|천원|백만원|억원|주)", compact(c)) for c in cells[1:]]
    if not amounts or not all(v and v[1] in units for v in amounts):
        return None
    return "explicitZeroReportedLine"


def conversion_offer(blocks):
    """Recognize a standard issuance summary, without upgrading it to an outstanding balance."""
    issuance_form = any(re.fullmatch(r"(?:주요사항보고서\()?전환사채권발행결정\)?", compact(cells[0]))
                        for kind, cells, _ in blocks if kind != "row")
    if not issuance_form:
        return None
    shares, offers = set(), set()
    for kind, cells, _ in blocks:
        if kind != "row" or len(cells) < 2:
            continue
        name = compact(cells[0])
        amounts = [int(s.replace(",", "")) for s in cells[1:]
                   if re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", s)]
        if name.startswith("기발행주식총수") and len(amounts) == 1 and amounts[0] > 0:
            shares.add(amounts[0])
        if name == "신규발행사채권" and len(amounts) == 3:
            principal, price, count = amounts
            if principal > 0 and price > 0 and count > 0 and principal // price == count:
                offers.add((principal, price, count))
    if len(offers) != 1 or len(shares) != 1:
        return None
    principal, price, count = offers.pop()
    return {"proposedFaceWon": principal, "initialConversionPriceWon": price, "proposedConversionShares": count,
            "ordinarySharesAtNotice": shares.pop(), "status": "issuanceNoticeNotOutstandingOrResetFloor"}


def inspect(text, receipt, source, scope, *, include_actionable_index=False):
    parser = Blocks()
    parser.feed(text)
    parser.flush()
    coverage, findings, seen, row_headers = set(), [], set(), {}
    current = "document"
    total_actionable, actionable_index = {}, []
    for index, (kind, cells, table) in enumerate(parser.blocks, 1):
        if kind != "row" and len(cells[0]) < 90 and (section := heading(cells[0])):
            current = section
            coverage.add(section)
        elif kind != "row" and len(cells[0]) < 80 and re.match(r"^[IVXⅣⅤⅥⅦⅧⅨⅩ]+\.", compact(cells[0])):
            current = "document"
        cell_text = clean(" ".join(cells))
        if not 6 <= len(cell_text) <= 700:
            continue
        if current in {"연결재무제표주석", "재무제표주석"} and (current.startswith("연결") != (scope == "CFS")):
            continue
        flags = classify(cells, current, kind)
        if table and any(label == "capitalTableHeader" for _, label, _ in flags):
            row_headers[table] = cells
        header = row_headers.get(table)
        # Do not infer a share count by column position unless the header aligns exactly.
        if header and header != cells and len(header) == len(cells):
            numeric = [(h, v) for h, v in zip(header, cells, strict=True)
                       if re.search(r"전환가능(?:한)?주식수|전환가액", compact(h)) and re.fullmatch(r"\d[\d,]*", v)]
            if numeric:
                flags.append(("dilution", "alignedConversionTerms", True))
        for category, nature, required in flags:
            identity = "|".join((receipt, scope, category, nature, compact(cell_text)))
            fid = sha(identity.encode("utf-8"))
            if fid in seen:
                continue
            seen.add(fid)
            if required:
                total_actionable[category] = total_actionable.get(category, 0)+1
                if include_actionable_index:
                    item = {"id": fid, "category": category, "kind": nature, "section": current,
                            "block": index, "amountTokensUnverified": AMOUNT.findall(cell_text)[:8]}
                    rule = automatic_resolution(cells, scope, current, category, nature, kind)
                    if rule:
                        item["automaticResolution"] = rule
                    actionable_index.append(item)
            if sum(1 for r in findings if (r["category"], r["requiresResolution"]) == (category, required)) >= LIMIT:
                continue
            row = {"id": fid, "category": category, "kind": nature, "requiresResolution": required, "receipt": receipt,
                   "source": source, "section": current, "block": index, "table": table, "cells": cells,
                   "amountTokensUnverified": AMOUNT.findall(cell_text)[:8], "printedPercentTokens": PERCENT.findall(cell_text)[:4]}
            if nature == "alignedConversionTerms":
                row["printedTermsCurrentUnverified"] = dict(numeric)
            findings.append(row)
    base = "연결재무제표주석" if scope == "CFS" else "재무제표주석"
    result = {"receipt": receipt, "source": source, "scope": scope, "observedSections": sorted(coverage),
            "statementNotesLocated": base in coverage, "findings": findings,
            "truncatedActionable": sorted(k for k, n in total_actionable.items() if n > LIMIT),
            "conversionOfferDraft": conversion_offer(parser.blocks),
            "blocksRead": len(parser.blocks), "reportedSalesPercentageFields": [
                {"id": r["id"], "percent": r["printedPercentTokens"][0]}
                for r in findings if r["kind"] == "reportedSalesMix" and len(r["printedPercentTokens"]) == 1]}
    if include_actionable_index:
        result["actionableIndex"] = actionable_index
    return result


def verified_body(docs, receipt):
    item = docs.get(receipt, {}) if isinstance(docs, dict) else {}
    if not isinstance(item, dict):
        raise ValueError("documentArchiveShapeInvalid")
    if item.get("receipt") != receipt or "zipBase64" not in item:
        raise ValueError(item.get("issue", "originalDocumentMissing"))
    encoded = item["zipBase64"]
    if not isinstance(encoded, str) or len(encoded) > 4*((MAX_ZIP+2)//3):
        raise ValueError("documentArchiveSizeInvalid")
    raw = base64.b64decode(encoded, validate=True)
    if item.get("archiveSha256") != sha(raw):
        raise ValueError("documentArchiveHashMismatch")
    return unwrap(raw, receipt)


def inspect_item(docs, receipt, scope, *, include_actionable_index=False):
    body = verified_body(docs, receipt)
    document = inspect(text_bytes(body), receipt, PUBLIC+receipt, scope, include_actionable_index=include_actionable_index)
    return document | {"documentSha256": sha(body)}


def documents(docs, receipts, scope):
    observed, gaps = [], {}
    for receipt in sorted(set(receipts)):
        try:
            observed.append(inspect_item(docs, receipt, scope))
        except (TypeError, ValueError, OSError) as error:
            gaps[receipt] = str(error)
    return observed, gaps


def read_notes(docs, receipts, scope):
    observed, gaps = documents(docs, receipts, scope)
    complete = bool(observed) and not gaps and all(x["statementNotesLocated"] and not x["truncatedActionable"] for x in observed)
    findings = [r for d in observed for r in d["findings"]]
    return {"status": "notesForReview" if complete else "sourceNotesIncomplete",
            "documents": [{k: v for k, v in d.items() if k != "findings"} for d in observed],
            "gaps": gaps, "findings": findings, "unresolvedByDefault": [r["id"] for r in findings if r["requiresResolution"]],
            "absenceIsNotClearance": True}


def new_events(docs, events, scope, as_of):
    expected = [r["receipt"] for r in events if r["receipt"][:8] < as_of][-2:]
    observed, gaps = documents(docs, expected, scope)
    return {"observed": observed, "gaps": gaps,
            "notOpened": [r["receipt"] for r in events if r["receipt"] not in expected],
            "eventTitleStillRequiresReview": True}
