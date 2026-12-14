(() => {
  "use strict";
  const remote = "https://raw.githubusercontent.com/seungyeongKim/growth-stock-dashboard/main/data/daily-valuation-review.json";
  const local = "data/daily-valuation-review.json";
  const won = new Intl.NumberFormat("ko-KR");
  const kst = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit" });
  const labels = {
    issuerReviewIncomplete: "원문 검토 미완료", issuerReviewMissing: "검증된 원문 근거 없음",
    filingFactsMissing: "재무 공시 대조 미완료", filingBatchDeferred: "정밀 검토 대기",
    reviewReceiptChanged: "최신 공시와 기존 검토 기준 불일치", reviewTooOldOrFuture: "검토 유효기간 또는 시점 불일치",
    shareBasisUnreconciled: "발행 주식과 잠재 희석 대조 필요", capitalEventCoverageMissing: "후속 자본 공시 목록 미확인",
    capitalOrScopeEventUnreviewed: "새 자본·연결 범위 공시 확인 필요", capitalTermsUnverified: "희석·상환 조건 미확인",
    normalizedCashOrEarningsNonPositive: "조정 이익 또는 현금 흑자 미충족", periodFinancialsUnreconciled: "회계 기간 비교 불일치",
    cashTaxOrLeaseUnreconciled: "현금세 또는 리스 원금 확인 필요", cashTaxAssumptionMissing: "현금세 가정 미확인",
    sameDayCloseUnverified: "두 출처 정규장 종가 미확인", marketCaptureIncomplete: "시장 자료 수집 미완료",
    capitalStressExhaustsValue: "상환 부담을 반영한 유효 가격 없음", earningsAdjustmentsUnverified: "일회성 손익의 귀속·금액 미확인",
    regularPriceAboveCeiling: "종가가 검토 상한보다 높음", regularPriceWithinCeiling: "종가가 검토 상한 이내",
    discoveryStatementsUnreconciled: "정밀 재무제표 대조 미완료", discoveryOriginalsIncomplete: "정기·후속 공시 원문 일부 미확인",
    discoveryUnresolvedNotes: "주석에 추가 검토 항목 있음", discoveryEventWindowMissing: "공시 목록 확인 미완료",
    discoveryUnresolvedEvents: "후속 자본·사업 범위 공시 검토 필요", discoveryScreenNotCurrent: "최신 재무로 선별 조건 재확인 필요",
    autoStatementProofMissing: "원문 재무제표 대조 미완료", autoCashReconciliationPending: "현금흐름·현금세·리스 금액 미대조",
    autoEarningsUnresolved: "일회성 손익의 금액·귀속 기간 미확인", autoScopeUnresolved: "같은 연결범위인지 미확인",
    autoDilutionUnresolved: "발행주식·잠재주식 미대조", autoEventCoveragePending: "후속 정정·자본 공시 검토 필요",
  };
  let current = null;
  let state = "loading";
  let backup = false;

  function el(tag, text, cls) {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  }

  const positive = (value) => Number.isSafeInteger(value) && value > 0;
  const price = (value) => positive(value) ? won.format(value) + "원" : "미확인";
  const strings = (v) => Array.isArray(v) && v.length && v.every((s) => typeof s === "string" && s.trim());
  const isTextArray = (value) => Array.isArray(value) && value.every((v) => typeof v === "string");
  function validDiscovery(d) {
    return !d || (typeof d.track === "string" && isTextArray(d.topics) &&
      isTextArray(d.originalReceipts) && isTextArray(d.missingOriginalReceipts));
  }
  function validate(feed) {
    if (!feed || feed.schema !== 1 || feed.executionEnabled !== false ||
        !["dailyCollection", "archivedVerification"].includes(feed.mode) || !/^\d{4}-\d{2}-\d{2}$/.test(feed.asOf) ||
        !Number.isFinite(Date.parse(feed.observedAt)) || !feed.observedAt.startsWith(feed.asOf) ||
        (feed.collectedAt !== undefined && (typeof feed.collectedAt !== "string" ||
          !Number.isFinite(Date.parse(feed.collectedAt)) || Date.parse(feed.collectedAt) < Date.parse(feed.observedAt))) ||
        !feed.companies || typeof feed.companies !== "object") return false;
    const rows = Object.entries(feed.companies);
    return rows.length > 0 && rows.length <= 20 && rows.every(([code, r]) =>
      /^[A-Z0-9]{6}$/.test(code) && r && typeof r.name === "string" && r.name.trim() &&
      strings(r.reasonCodes) && strings(r.nextChecks) && Array.isArray(r.sources) && validDiscovery(r.discovery) &&
      (r.closeWon === null || positive(r.closeWon)) &&
      (r.status === "held" ? !("reviewCeilingWon" in r) && !("rawReviewCeilingWon" in r) &&
        !("improvementScenarioWon" in r) :
        r.status === "calculated" && positive(r.closeWon) && positive(r.reviewCeilingWon) &&
        positive(r.rawReviewCeilingWon) && positive(r.improvementScenarioWon) &&
        r.reviewCeilingWon <= r.rawReviewCeilingWon && r.rawReviewCeilingWon <= r.improvementScenarioWon));
  }

  function reason(record) {
    return record.reasonCodes.map((code) => labels[code] || "검토 근거 재확인").join(" · ");
  }

  function fill(detail, r) {
    if (r.discovery) {
      const info = r.discovery;
      const tracks = { verified: "매출·이익률", profitLed: "이익률 중심", salesImproving: "매출 성장·마진 개선" };
      const topic = { earnings: "일회성 이익", scope: "연결 범위", dilution: "희석" };
      const route = tracks[info.track] || "시장 선별";
      detail.append(el("p", `시장 선별 · ${route}${info.newInTop ? " · 신규 진입" : ""}`));
      detail.append(el("p", info.statementStatus === "notCollected" ? "정밀 공시 미수집" :
        `공시 원문 확인 ${info.originalReceipts.length}건 · 추가 확보 ${info.missingOriginalReceipts.length}건`));
      if (info.topics.length) detail.append(el("p", `주석 검토 항목: ${info.topics.map((key) => topic[key] || key).join(" · ")}`));
    }
    if (r.status === "calculated") {
      const margin = 100 * (r.closeWon / r.reviewCeilingWon - 1);
      const formatted = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 1, signDisplay: "exceptZero" }).format(margin);
      detail.append(el("p", `정규장 종가 ${price(r.closeWon)} · 검토 상한 대비 ${formatted}%`));
      detail.append(el("p", `보수 계산값 ${price(r.rawReviewCeilingWon)} · 개선 시나리오 ${price(r.improvementScenarioWon)}`));
    } else if (positive(r.closeWon)) {
      detail.append(el("p", `정규장 종가 ${price(r.closeWon)}`));
    }
    detail.append(el("p", r.status === "held" ? "보류 사유" : "가격 판단", "review-strong"));
    detail.append(el("p", reason(r)));
    if (typeof r.finding === "string" && r.finding) detail.append(el("p", r.finding));
    detail.append(el("p", "다음에 확인할 자료", "review-strong"));
    const next = el("ul");
    for (const item of r.nextChecks) next.append(el("li", item));
    detail.append(next);
    const links = el("div", null, "link-list");
    for (const source of r.sources) {
      try {
        const url = new URL(source);
        if (url.protocol !== "https:" || !["dart.fss.or.kr", "opendart.fss.or.kr", "kind.krx.co.kr"].includes(url.host)) continue;
        const item = el("a", "공식 공시 " + (links.childElementCount + 1));
        item.href = url.href;
        item.target = "_blank";
        item.rel = "noopener noreferrer";
        links.append(item);
      } catch { /* Invalid source links are never rendered. */ }
    }
    if (links.childElementCount) detail.append(links);
  }

  function renderList() {
    const target = document.getElementById("growthReviewRows");
    if (!target) return;
    target.replaceChildren();
    if (!current) return;
    const entries = Object.entries(current.companies);
    const filter = document.getElementById("growthReviewFilter").value;
    const visible = entries.filter(([, r]) => filter === "all" || r.status === filter);
    visible.sort((a, b) => Number(b[1].status === "calculated") - Number(a[1].status === "calculated") ||
      a[1].name.localeCompare(b[1].name, "ko"));
    for (const [code, r] of visible) {
      const row = el("details", null, "review-row");
      row.dataset.code = code;
      const summary = el("summary");
      const group = el("span", null, "review-summary");
      group.append(el("span", `${r.name} · ${code}`),
        el("span", r.status === "calculated" ? (r.reasonCodes.includes("regularPriceWithinCeiling") ? "가격 기준 이내" : "가격 대기") : "보류",
          r.status === "calculated" ? "review-strong" : "review-held"),
        el("span", r.status === "calculated" ? `상한 ${price(r.reviewCeilingWon)}` : "가격 미산정"));
      summary.append(group);
      const body = el("div", null, "review-row-content");
      fill(body, r);
      row.append(summary, body);
      target.append(row);
    }
    if (!visible.length) target.append(el("p", "해당 상태의 종목이 없습니다."));
    const calculated = entries.filter(([, r]) => r.status === "calculated").length;
    document.getElementById("growthReviewCounts").textContent = `${entries.length}종목 · 가격 ${calculated} · 보류 ${entries.length - calculated}`;
  }

  function timeLabel() {
    if (!current) return state === "error" ? "검토 결과 파일을 불러오지 못했습니다." : "검토 자료를 불러오는 중";
    const parts = [`가격 기준 ${current.asOf} 정규장`,
      `${current.collectedAt ? "자료 기준" : "검토"} ${current.observedAt.slice(0, 16).replace("T", " ")} KST`];
    if (current.collectedAt && !current.collectedAt.startsWith(current.asOf)) {
      parts.push(`지연 수집 ${current.collectedAt.slice(0, 16).replace("T", " ")} KST`);
    }
    if (current.mode === "archivedVerification") parts.push("보관 데이터 재현");
    if (current.discovery?.status === "ready") {
      parts.push(`시장 선별 후속 검토 ${current.discovery.reviewedToday}종목 · 대기 ${current.discovery.deferred}종목`);
    } else if (current.discovery) {
      parts.push("최신 시장 선별 자료 미확인 · 기존 추적 종목만");
    }
    if (backup) parts.push("게시본 백업");
    if (current.asOf !== kst.format(new Date())) parts.push("이전 기준일 자료");
    return parts.join(" · ");
  }

  function renderCompany() {
    const target = document.getElementById("companyGrowthReview");
    if (!target) return;
    target.replaceChildren();
    const panel = el("details", null, "detail-group review-company");
    const r = current?.companies[target.dataset.code];
    const summary = r?.status === "calculated" ? `매수 검토 가격 · ${price(r.reviewCeilingWon)} 이하` : "매수 검토 가격";
    panel.append(el("summary", summary));
    const body = el("div", null, "detail-group-body");
    body.append(el("p", timeLabel(), "review-time"));
    if (r) fill(body, r);
    else if (current) body.append(el("p", "일일 정밀 검토 목록에 포함되지 않아 가격을 산정하지 않았습니다."));
    panel.append(body);
    target.append(panel);
  }

  async function get(url) {
    const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (!response.ok) throw new Error("Review feed unavailable");
    const result = await response.json();
    if (!validate(result)) throw new Error("Invalid review feed");
    return result;
  }

  async function init() {
    const control = document.getElementById("growthReviewFilter");
    if (!control) return;
    control.addEventListener("change", renderList);
    const preferRemote = location.hostname === "seungyeongkim.github.io" || location.protocol === "file:";
    const fresh = remote + "?t=" + Math.floor(Date.now() / 300000);
    try {
      current = await get(preferRemote ? fresh : local);
    } catch {
      try {
        current = await get(preferRemote ? local : fresh);
        backup = preferRemote;
      } catch { state = "error"; }
    }
    document.getElementById("growthReviewTime").textContent = timeLabel();
    renderList();
    renderCompany();
  }

  if (typeof module === "object" && module.exports) module.exports = { validate };
  else window.growthReview = { init, renderCompany };
})();
