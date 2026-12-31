(() => {
  "use strict";
  const remote = "https://raw.githubusercontent.com/seungyeongKim/growth-stock-dashboard/main/data/daily-valuation-review.json";
  const local = "data/daily-valuation-review.json";
  const observationFile = "data/growth-observation-lanes.json";
  const observationRemote = `https://raw.githubusercontent.com/seungyeongKim/growth-stock-dashboard/main/${observationFile}`;
  const won = new Intl.NumberFormat("ko-KR");
  const kst = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit" });
  const labels = {
    issuerReviewIncomplete: "원문 검토 미완료", issuerReviewMissing: "검증된 원문 근거 없음",
    filingFactsMissing: "재무 공시 대조 미완료", filingBatchDeferred: "정밀 검토 대기",
    reviewReceiptChanged: "최신 공시와 기존 검토 기준 불일치", reviewTooOldOrFuture: "검토 유효기간 또는 시점 불일치",
    shareBasisUnreconciled: "발행 주식과 잠재 희석 대조 필요", capitalEventCoverageMissing: "후속 자본 공시 목록 미확인",
    capitalOrScopeEventUnreviewed: "새 자본·연결 범위 공시 확인 필요", capitalTermsUnverified: "희석·상환 조건 미확인",
    normalizedCashOrEarningsNonPositive: "조정 이익 또는 현금 흑자 미충족", periodFinancialsUnreconciled: "회계 기간 비교 불일치",
    cashTaxOrLeaseUnreconciled: "현금세 또는 재무활동 리스 지급액 확인 필요", cashTaxAssumptionMissing: "현금세 가정 미확인",
    sameDayCloseUnverified: "두 출처 정규장 종가 미확인", marketCaptureIncomplete: "시장 자료 수집 미완료",
    capitalStressExhaustsValue: "상환 부담을 반영한 유효 가격 없음", earningsAdjustmentsUnverified: "일회성 손익의 귀속·금액 미확인",
    regularPriceAboveCeiling: "종가가 검토 상한보다 높음", regularPriceWithinCeiling: "종가가 검토 상한 이내",
    discoveryStatementsUnreconciled: "정밀 재무제표 대조 미완료", discoveryOriginalsIncomplete: "정기·후속 공시 원문 일부 미확인",
    discoveryUnresolvedNotes: "주석에 추가 검토 항목 있음", discoveryEventWindowMissing: "공시 목록 확인 미완료",
    discoveryUnresolvedEvents: "후속 자본·사업 범위 공시 검토 필요", discoveryScreenNotCurrent: "최신 재무로 선별 조건 재확인 필요",
    autoStatementProofMissing: "원문 재무제표 대조 미완료", autoCashReconciliationPending: "현금흐름·현금세·리스 금액 미대조",
    autoEarningsUnresolved: "일회성 손익의 금액·귀속 기간 미확인", autoScopeUnresolved: "같은 연결범위인지 미확인",
    autoDilutionUnresolved: "발행주식·잠재주식 미대조", autoEventCoveragePending: "후속 정정·자본 공시 검토 필요",
    originalFetchFailed: "공시 원문 확보 실패", filingFetchFailed: "정밀 재무 또는 후속 공시 목록 수집 실패",
    reportedPostInvestmentCashNegative: "영업현금에서 투자·재무활동 리스 지급액을 뺀 금액이 음수",
  };
  const holdGroups = {
    collectionFailure: "수집·검증 실패", interpretationNeeded: "해석·대조 필요", confirmedWeakness: "공시에서 확인된 약점"
  };
  let current = null;
  let observations = null;
  let accountingBook = null;
  let accountingCandidates = [];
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
  function validThesis(record) {
    const t = record.thesisReview;
    if (t === undefined) return true;
    if (!t || !["observed", "unverified", "notCurrent"].includes(t.evidenceStatus)) return false;
    if (t.evidenceStatus === "observed" &&
        (!/^\d{14}$/.test(t.receipt) ||
         !strings([t.businessEvidence, t.counterpoint, t.nextCheck, t.section, t.source]))) return false;
    if (t.reportedTrend && ![t.reportedTrend.salesGrowthPct, t.reportedTrend.operatingMarginChangePp].every(Number.isFinite)) return false;
    if (t.filingChecks !== undefined && !isTextArray(t.filingChecks)) return false;
    if (t.businessPriceRequirement !== undefined && record.status !== "calculated") return false;
    const p = t.priceRequirement;
    return p === undefined || (record.status === "calculated" && p && positive(p.terminalEpsWon) &&
      positive(p.years) && positive(p.multiple) && Number.isSafeInteger(p.annualGrowthBps) &&
      Number.isSafeInteger(p.returnBps) && p.returnBps >= 0);
  }
  function validHold(record) {
    const categories = record.holdDiagnostics;
    return categories === undefined || (record.status === "held" && categories &&
      Object.keys(categories).length === Object.keys(holdGroups).length &&
      Object.keys(holdGroups).every((key) => Array.isArray(categories[key]) && categories[key].every((entry) =>
        entry && strings([entry.code, entry.nextCheck]) &&
        (key !== "confirmedWeakness" || (typeof entry.source === "string" && /^\d{14}$/.test(entry.receipt) &&
          /^\d{4}-\d{2}-\d{2}$/.test(entry.periodEnd) && Number.isSafeInteger(entry.valueWon) && entry.valueWon < 0)))));
  }
  const recheckTriggers = { newFiling: "새 공시", collectionRetry: "수집 재시도",
    firstRecheck: "첫 후속 검토", scheduledRecheck: "정기 재검토" };
  const recheckOutcomes = { calculated: "검토 가격 산출", collectionFailed: "수집 실패", stillHeld: "보류 유지",
    notCollected: "새 근거 미확보" };
  function validRecheck(r) {
    return r.recheck === undefined || (r.recheck && Object.hasOwn(recheckTriggers, r.recheck.trigger) &&
      Object.hasOwn(recheckOutcomes, r.recheck.outcome) && /^\d{4}-\d{2}-\d{2}$/.test(r.recheck.checkedOn) &&
      (r.status === "calculated" ? r.recheck.outcome === "calculated" && r.recheck.nextCheckOn === null :
        r.recheck.outcome !== "calculated" && /^\d{4}-\d{2}-\d{2}$/.test(r.recheck.nextCheckOn)) &&
      isTextArray(r.recheck.newReceipts) && r.recheck.newReceipts.every((id) => /^\d{14}$/.test(id)) &&
      isTextArray(r.recheck.resolvedReasons) && isTextArray(r.recheck.newReasons));
  }
  function validate(feed) {
    if (!feed || feed.schema !== 1 || feed.executionEnabled !== false ||
        !["dailyCollection", "archivedVerification"].includes(feed.mode) || !/^\d{4}-\d{2}-\d{2}$/.test(feed.asOf) ||
        !Number.isFinite(Date.parse(feed.observedAt)) || !feed.observedAt.startsWith(feed.asOf) ||
        (feed.collectedAt !== undefined && (typeof feed.collectedAt !== "string" ||
          !Number.isFinite(Date.parse(feed.collectedAt)) || Date.parse(feed.collectedAt) < Date.parse(feed.observedAt))) ||
        !feed.companies || typeof feed.companies !== "object") return false;
    const rows = Object.entries(feed.companies);
    return rows.length > 0 && rows.length <= 20 && rows.every(validRow);
  }

  function validRow([code, r]) {
    return (
      /^[A-Z0-9]{6}$/.test(code) && r && typeof r.name === "string" && r.name.trim() &&
      strings(r.reasonCodes) && strings(r.nextChecks) && Array.isArray(r.sources) &&
      validDiscovery(r.discovery) && validThesis(r) && validHold(r) && validRecheck(r) &&
      (r.closeWon === null || positive(r.closeWon)) &&
      (r.status === "held" ? !("reviewCeilingWon" in r) && !("rawReviewCeilingWon" in r) &&
        !("improvementScenarioWon" in r) :
        r.status === "calculated" && positive(r.closeWon) && positive(r.reviewCeilingWon) &&
        positive(r.rawReviewCeilingWon) && positive(r.improvementScenarioWon) &&
        r.reviewCeilingWon <= r.rawReviewCeilingWon && r.rawReviewCeilingWon <= r.improvementScenarioWon));
  }

  function supplementalEntries(feed) {
    const late = feed?.scanFollowup;
    if (!late || late.executionEnabled !== false || late.asOf !== feed.asOf ||
        !Number.isFinite(Date.parse(late.scanAt)) || !Number.isFinite(Date.parse(late.collectedAt)) ||
        Date.parse(late.collectedAt) < Date.parse(late.scanAt) || !late.companies ||
        typeof late.companies !== "object" || Array.isArray(late.companies)) return null;
    const rows = Object.entries(late.companies);
    return rows.length <= 8 && rows.every((row) => !Object.hasOwn(feed.companies, row[0]) && validRow(row)) ? rows : null;
  }

  function reason(record) {
    return record.reasonCodes.map((code) => labels[code] || "검토 근거 재확인").join(" · ");
  }

  function regularCloseDiagnosticLines(record) {
    const d = record?.regularCloseDiagnostic;
    if (!d || d.usedForValuation !== false || typeof d.retried !== "boolean" || typeof d.verified !== "boolean") return [];
    const states = { regularDailyPricesDisagree: "두 출처 일봉 불일치", daumDailySourceUnavailable: "다음 시세 미수집",
      yahooDailySourceUnavailable: "Yahoo 시세 미수집", yahooRegularMarketPriceConflict: "Yahoo 정규장 시세 불일치",
      yahooRegularCloseTimeUnverified: "Yahoo 정규장 시각 미확인", closeObserved: "일봉 대조 성공" };
    const first = d.initial?.status === "closeObserved" && !d.verified ? "일봉 검증 실패" : states[d.initial?.status] || "미확인";
    const lines = [`종가 대조 · ${first}${d.retried ? ` → ${d.verified ? "재대조 일치" : "재대조 실패"}` : ""}`];
    const disagreement = d.final?.status === "regularDailyPricesDisagree" ? d.final : d.initial;
    if (disagreement?.status === "regularDailyPricesDisagree" && [disagreement.daumOHLC, disagreement.yahooOHLC]
        .every(bar => Array.isArray(bar) && bar.length === 4 && bar.every(v => Number.isSafeInteger(v) && v > 0))) {
      lines.push(`불일치 관측 (시·고·저·종) · 다음 ${disagreement.daumOHLC.map(v => won.format(v)).join("/")} · Yahoo ${disagreement.yahooOHLC.map(v => won.format(v)).join("/")}`);
    }
    return lines;
  }

  function sourceLink(source, label) {
    try {
      const url = new URL(source);
      if (url.protocol !== "https:" || !["dart.fss.or.kr", "opendart.fss.or.kr", "kind.krx.co.kr"].includes(url.host)) return null;
      const item = el("a", label);
      item.href = url.href;
      item.target = "_blank";
      item.rel = "noopener noreferrer";
      return item;
    } catch { return null; }
  }

  function momentumEvidenceLine(t, basis="reconciledReportedQuarterAndCumulativeApi") {
    const q = t?.latestQuarter, earlier = t?.earlierYearToDateExcludingQuarter;
    const states = { higher: "상승", lower: "둔화", equalAtDisplayPrecision: "유사", notComparable: "비교 불가" };
    if (t?.schema !== 1 || t.basis !== basis || t.usedForValuation !== false ||
        !/^\d{14}$/.test(t.recentReceipt) || !/^\d{14}$/.test(t.priorReceipt) || t.priorReceipt >= t.recentReceipt ||
        !/^\d{4}-\d{2}-\d{2}$/.test(t.periodEnd) || ![q?.salesGrowthPct, earlier?.salesGrowthPct,
          q?.operatingMarginChangePp, earlier?.operatingMarginChangePp].every(Number.isFinite)) return null;
    const direction = (a, b) => a === null || b === null ? "notComparable" : a > b ? "higher" : a < b ? "lower" : "equalAtDisplayPrecision";
    const op = [q.operatingProfitGrowthPct, earlier.operatingProfitGrowthPct];
    if (!op.every(v => v === null || Number.isFinite(v)) ||
        t.salesGrowthDirection !== direction(q.salesGrowthPct, earlier.salesGrowthPct) ||
        t.operatingGrowthDirection !== direction(...op) ||
        t.marginChangeDirection !== direction(q.operatingMarginChangePp, earlier.operatingMarginChangePp)) return null;
    const f = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 2, signDisplay: "exceptZero" });
    const profitStates = { turnedProfitable: "흑자 전환", lostProfitability: "적자 또는 손익분기 전환", nonPositiveImproved: "손실 축소",
      nonPositiveWorsened: "손실 확대", nonPositiveUnchanged: "비양수 이익 유지" };
    const opText = (period, v) => v === null ? (profitStates[period.operatingState] || "비교 불가") : f.format(v)+"%";
    return { text: `최신 분기 매출 증가율 ${f.format(q.salesGrowthPct)}% (앞선 누적 ${f.format(earlier.salesGrowthPct)}%, ${states[t.salesGrowthDirection]}) · 영업이익 증가율 ${opText(q, op[0])} (앞선 누적 ${opText(earlier, op[1])}) · 영업이익률 전년 대비 ${f.format(q.operatingMarginChangePp)}%p (앞선 누적 ${f.format(earlier.operatingMarginChangePp)}%p)`,
      receipt: t.recentReceipt };
  }

  function historicalAssumptionText(r) {
    if (!r || r.basis !== "historicalReportedBasicEpsAnnualizedProxy" || r.usedForValuation !== false ||
        r.terminalMultipleVerified !== false || !/^\d{4}-\d{2}-\d{2}$/.test(r.asOf || "") ||
        !positive(r.planned) || !positive(r.paired) || r.paired > r.planned ||
        ![r.bothAssumptionsObserved, r.proxyEntryGatePicked, r.pickedPriceOnlyReturnTargetMet].every(v => Number.isSafeInteger(v) && v >= 0 && v <= r.paired) ||
        r.pickedPriceOnlyReturnTargetMet > r.proxyEntryGatePicked) return "";
    return ` · 과거 3년 보고 EPS·배수 대용 동시 달성 ${r.bothAssumptionsObserved}/${r.paired}건 (전체 ${r.planned}건 중, ${r.asOf} 자료; 확정 성장률·적정 배수 아님)`;
  }

  function ownMultipleHistoryLine(r) {
    if (!r || r.basis !== "ownAnnualDilutedTrailingMultiple" || r.usedForValuation !== false || r.terminalMultipleVerified !== false ||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.asOf || "") || !positive(r.positiveYears) || !Number.isSafeInteger(r.lossYears) || r.lossYears < 0 ||
        ![r.trailingPERMin, r.trailingPERMedian, r.trailingPERMax].every(v => Number.isFinite(v) && v > 0) ||
        r.trailingPERMin > r.trailingPERMedian || r.trailingPERMedian > r.trailingPERMax) return null;
    return `과거 연간 희석 EPS 기준 관측 PER ${r.trailingPERMin}~${r.trailingPERMax}배 (중앙 ${r.trailingPERMedian}배, 양수 ${r.positiveYears}년·적자 ${r.lossYears}년; ${r.asOf} 자료) · 적정 종료 배수 미검증`;
  }

  function issuerSectorEvidenceLines(r) {
    if (!r || r.usedForValuation !== false || r.futureGrowthForecastVerified !== false || r.terminalMultipleVerified !== false ||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.asOf || "")) return [];
    const count = (n, max) => Number.isSafeInteger(n) && n >= 0 && n <= max;
    const lines = [];
    const h = r.issuerReportedHistory;
    if (h && Array.isArray(h.observedYears) && h.observedYears.length > 0 &&
        h.observedYears.every((y,i,a) => Number.isSafeInteger(y) && y >= 2016 && y <= 2026 && (!i || y > a[i-1]))) {
      const ys = h.observedYears, comps = ys.filter((y,i) => i > 0 && y === ys[i-1]+1).length;
      if (h.oneYearComparisons === comps && count(h.bothGrewComparisons, comps) && count(h.operatingDeclines, comps) &&
          count(h.longestConsecutiveBothGrowth, h.bothGrewComparisons) && count(h.nonPositiveOperatingYears, ys.length) &&
          h.missingCalendarYears === ys.at(-1)-ys[0]+1-ys.length) {
        lines.push(`과거 동일 법인·회계범위 9개월 실적 ${ys[0]}~${ys.at(-1)}년 (${ys.length}개 연도, 공백 ${h.missingCalendarYears}년): 매출·영업이익 동반 증가 ${h.bothGrewComparisons}/${comps}회, 최장 연속 ${h.longestConsecutiveBothGrowth}회, 영업이익 감소 ${h.operatingDeclines}회, 비양수 이익 ${h.nonPositiveOperatingYears}년`);
        if ([h.endpointGrowthPct?.salesWon, h.endpointGrowthPct?.operatingWon].every(Number.isFinite)) {
          lines.push(`첫·마지막 확인연도 기준 연평균 매출 ${h.endpointGrowthPct.salesWon}% · 영업이익 ${h.endpointGrowthPct.operatingWon}% (중간 연도 성장 또는 정상화 이익 전망 아님)`);
        }
        const peak = h.peakToLatestOperatingPct;
        if (peak && ys.includes(peak.peakYear) && peak.peakYear < ys.at(-1) && peak.latestYear === ys.at(-1) &&
            Number.isFinite(peak.changePct) && peak.changePct < 0) {
          lines.push(`확인된 과거 영업이익 고점 ${peak.peakYear}년 대비 마지막 관측 ${peak.latestYear}년 ${peak.changePct}% (누락 연도 포함, 현재 실적과 구분)`);
        }
      }
    }
    const a = r.annualOriginalHistory;
    if (a && Number.isSafeInteger(a.firstYear) && Number.isSafeInteger(a.lastYear) && a.lastYear > a.firstYear &&
        a.oneYearComparisons === a.lastYear-a.firstYear && count(a.bothGrewComparisons, a.oneYearComparisons) &&
        count(a.nonPositiveOperatingYears, a.oneYearComparisons+1) && count(a.negativeAfterTangibleYears, a.oneYearComparisons+1)) {
      lines.push(`연간 원문 대조 ${a.firstYear}~${a.lastYear}년: 매출·영업이익 동반 증가 ${a.bothGrewComparisons}/${a.oneYearComparisons}회, 비양수 영업이익 ${a.nonPositiveOperatingYears}년, 유형투자 차감 후 현금 음수 ${a.negativeAfterTangibleYears}년`);
      if (count(a.dilutedEpsIncreasedFromPositive, a.oneYearComparisons) && count(a.nonPositiveDilutedEpsYears, a.oneYearComparisons+1)) {
        lines.push(`연간 희석 EPS가 양수에서 증가한 횟수 ${a.dilutedEpsIncreasedFromPositive}/${a.oneYearComparisons}회 · 비양수 EPS ${a.nonPositiveDilutedEpsYears}년`);
      }
    }
    const inv = r.annualInvestmentRecovery;
    if (inv?.basis === "auditedAnnualCashAfterTangibleOnly" && inv.usedForValuation === false &&
        inv.projectPaybackVerified === false && inv.normalizationVerified === false && Array.isArray(inv.points) &&
        inv.points.length && inv.points.every(p=>[p.cfoWon,p.grossTangibleSpendWon,p.cashAfterTangibleWon].every(Number.isSafeInteger) &&
          p.grossTangibleSpendWon>=0 && p.cfoWon-p.grossTangibleSpendWon===p.cashAfterTangibleWon)) {
      const p = inv.points.at(-1);
      lines.push(`${inv.points[0].year}~${p.year}년 원문 연간 현금·유형투자 비교 · ${p.year}년 영업현금 ${eokSigned(p.cfoWon)}, 유형투자 ${eokSigned(p.grossTangibleSpendWon)}, 차감 후 ${eokSigned(p.cashAfterTangibleWon)} (무형·리스 별도)`);
      lines.push(...recoveryLines(inv.recovery));
    }
    const p = r.historicalIndustryPeers;
    if (p && Number.isSafeInteger(p.entryYear) &&
        count(p.peerCount, 1000) && count(p.observedPositiveExitCount, p.peerCount)) {
      const range = p.observedPositiveExitCount > 0 && Number.isFinite(p.exitProxyMin) && Number.isFinite(p.exitProxyMax) && p.exitProxyMin > 0 &&
        p.exitProxyMax >= p.exitProxyMin ? ` · 관측 배수 대용 ${p.exitProxyMin}~${p.exitProxyMax}배` : "";
      lines.push(`${p.entryYear}년 당시 업종·시장·회계범위·규모 유사 타사 ${p.peerCount}건 (양수 EPS ${p.observedPositiveExitCount}건)${range} · 현재 업종 동일성 및 적정 배수 미확인`);
    }
    const c = r.screenedIndustryPeers, s = c?.observedPerProxy;
    if (c && typeof c.industry === "string" && /^\d{4}-\d{2}-\d{2}$/.test(c.quoteDate || "") && count(c.peerCount, 1000) &&
        s && count(s.n, c.peerCount) && s.n === c.positiveNetCount) {
      const ranged = s.n > 0 && [s.min,s.median,s.max].every(v => Number.isFinite(v) && v > 0) && s.min <= s.median && s.median <= s.max;
      lines.push(`${c.quoteDate} 선별 후보 중 동일 KIND 업종·시장·회계범위·규모 타사 ${c.peerCount}건${ranged ? ` · 양수 보고 순이익 기준 PER 대용 ${s.min}~${s.max}배 (중앙 ${s.median}배)` : " · 비교 배수 미확보"} · 전체 업종 또는 적정 PER 아님`);
    }
    const u = r.universeIndustryPeers, us = u?.observedPerProxy;
    if (u && u.basis === "eligibleUniverseAnnualTotalNetMultipleProxy" && u.usedForValuation === false && u.terminalMultipleVerified === false &&
        /^\d{4}-\d{2}-\d{2}$/.test(u.quoteDate || "") && /^\d{4}-12-31$/.test(u.annualPeriod || "") &&
        positive(u.eligible) && count(u.matched, u.eligible) && count(u.peerCount, u.matched) &&
        count(u.positiveNetCount, u.peerCount) && count(u.nonPositiveNetCount, u.peerCount) && u.positiveNetCount+u.nonPositiveNetCount === u.peerCount &&
        us && us.n === u.positiveNetCount) {
      const range = us.n > 0 && [us.min,us.median,us.max].every(v => Number.isFinite(v) && v > 0) && us.min <= us.median && us.median <= us.max;
      lines.push(`${u.quoteDate} 선별 전 조회 대상 ${u.eligible}개 중 시세·연간 실적 대조 ${u.matched}개: 동일 KIND 업종·시장·회계범위·연간 매출 규모 타사 ${u.peerCount}개 (비양수 순이익 ${u.nonPositiveNetCount}개)${range ? ` · ${u.annualPeriod.slice(0,4)}년 보고 순이익 배수 대용 ${us.min}~${us.max}배, 중앙 ${us.median}배` : " · 배수 미확보"} · 단일 시세 참고, 적정 배수 아님`);
    }
    if (!lines.length) lines.push("동일 법인·회계범위의 비교 자료 미확보");
    lines.push("정상화 이익 성장률과 적정 종료 배수는 아직 미검증 · 가격 산정 가정 미변경");
    return lines;
  }

  function renderIssuerSectorEvidence(detail, report) {
    const lines = issuerSectorEvidenceLines(report);
    if (!lines.length) return;
    const group = el("details", null, "detail-group");
    group.append(el("summary", "기업 이익 지속성과 업종 배수 근거"));
    const list = el("ul", null, "detail-group-body");
    for (const line of lines) list.append(el("li", line));
    group.append(list);
    detail.append(group);
  }

  function normalizedHistoryLines(r) {
    if (!r || r.basis !== "reviewedAdjustedOwnerEarningsAndStressedCash" || r.usedForValuation !== false ||
        r.accountingDilutedEps !== false || !/^\d{4}-\d{2}-\d{2}$/.test(r.periodEnd || "") ||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.firstReviewedOn || "") || !["annual", "ttm"].includes(r.mode) ||
        ![r.adjustedOwnerWon, r.stressedCashWon, r.valuationBaseWon, r.dilutedShares, r.reviewedBasisCount, r.distinctPeriods].every(positive) ||
        r.distinctPeriods > r.reviewedBasisCount || !Number.isSafeInteger(r.adjustedOwnerPerModeledShareHundredthsWon) ||
        r.adjustedOwnerPerModeledShareHundredthsWon < 0) return [];
    const eok = n => `${(n/1e8).toLocaleString("ko-KR", {maximumFractionDigits: 2})}억원`;
    const lines = [`정밀 검토 보관 ${r.periodEnd} ${r.mode === "ttm" ? "최근 12개월" : "연간"} · 조정 지배주주 이익 ${eok(r.adjustedOwnerWon)} · 세금·투자·리스 차감 현금 ${eok(r.stressedCashWon)} · 기준이익 ${eok(r.valuationBaseWon)}`,
      `검토 희석 주식 ${won.format(r.dilutedShares)}주 기준 조정 이익 ${(r.adjustedOwnerPerModeledShareHundredthsWon/100).toLocaleString("ko-KR")}원/주 (회계상 희석 EPS 아님) · 고유 실적 기간 ${r.distinctPeriods}개`];
    if (r.comparisonStatus === "comparableReviewedBasis" && [r.adjustedOwnerGrowthPct,r.stressedCashGrowthPct].every(Number.isFinite)) {
      lines.push(`전년 동일 기준 검토 이익 ${r.adjustedOwnerGrowthPct}% · 조정 현금 ${r.stressedCashGrowthPct}%`);
    } else {
      lines.push(r.comparisonStatus === "shareBasisChanged" ? "주식 수 변동 기준 대조 필요: 주당 성장률 보류" :
        r.comparisonStatus === "normalizationPolicyChanged" ? "정상화·현금 가정 변경: 성장률 보류" : "전년 동일 기준 검토 자료 미확보: 성장률 보류");
    }
    return lines;
  }

  function eokSigned(n) {
    return `${(n/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`;
  }

  function recoveryLines(r) {
    if (r?.projectPaybackVerified !== false || r.scopeContinuityBeyondReportsVerified !== false ||
        !Number.isSafeInteger(r.periods) || r.periods < 1 || !Number.isSafeInteger(r.netCashWon) ||
        !Number.isSafeInteger(r.negativeCashYears) || r.negativeCashYears < 0 || r.negativeCashYears > r.periods ||
        !Array.isArray(r.episodes)) return [];
    const lines = [`연속 연간 ${r.periods}개 기간 · 차감 후 누적 현금 ${eokSigned(r.netCashWon)}, 음수 ${r.negativeCashYears}년 (기업 전체 현금, 개별 프로젝트 투자 회수율 아님)`];
    for (const e of r.episodes.slice(-3)) {
      if (!Number.isSafeInteger(e.startYear) || ![e.deficitWon,e.subsequentSurplusWon,e.outstandingWon].every(v=>Number.isSafeInteger(v)&&v>=0) ||
          e.outstandingWon!==Math.max(0,e.deficitWon-e.subsequentSurplusWon) ||
          !(e.coveredOnYear===null || Number.isSafeInteger(e.coveredOnYear)&&e.coveredOnYear>=e.startYear&&e.outstandingWon===0)) continue;
      lines.push(`${e.startYear}년부터 발생한 음수 현금 합계 ${eokSigned(e.deficitWon)} · 후속 양수 현금 ${eokSigned(e.subsequentSurplusWon)} · ${e.coveredOnYear===null?`미상쇄 ${eokSigned(e.outstandingWon)}`:`${e.coveredOnYear}년까지 보고 현금 부족액 상쇄`} (직접 투자 회수 미검증)`);
    }
    return lines;
  }

  function fundamentalHistoryLines(h, cash) {
    const lines = [], dated = v => /^\d{4}-\d{2}-\d{2}$/.test(v||"");
    if (h?.basis === "reviewedSignedFundamentalPeriods" && h.usedForValuation === false &&
        h.normalizedFutureEarningsVerified === false && h.projectPaybackVerified === false && dated(h.reviewSession) &&
        dated(h.firstObservedOn) && dated(h.periodEnd) && Array.isArray(h.samePeriodPoints) &&
        h.samePeriodPoints.length===h.directlyLinkedSamePeriodCount &&
        h.samePeriodPoints.every((p,i,all)=>dated(p.periodEnd)&&(!i||all[i-1].periodEnd<p.periodEnd)&&
          /^\d{14}$/.test(p.receipt)&&[p.adjustedOwnerWon,p.stressedCashWon].every(Number.isSafeInteger))) {
      lines.push(`조정 이익·현금 검토 ${h.reviewSession} · ${h.currentBasisObserved?"당일 동일 기준 재검토":"과거 확인 기록 (당일 검토 승인 아님)"} · 연결된 동일 기간 ${h.directlyLinkedSamePeriodCount}개, 연간 ${h.distinctAnnualPeriods}개`);
      for (const p of h.samePeriodPoints.slice(-4)) lines.push(`${p.periodEnd} 누적 조정 주주이익 ${eokSigned(p.adjustedOwnerWon)} · 세금·투자·리스 차감 스트레스 현금 ${eokSigned(p.stressedCashWon)}`);
      if (h.samePeriodPoints.length>=2) {
        const p=h.samePeriodPoints.at(-2), n=h.samePeriodPoints.at(-1);
        const pct=(a,b)=>a>0?`${((b/a-1)*100).toFixed(2)}%`:"비양수 기준, 증감률 보류";
        lines.push(`동일 기간 조정 이익 ${pct(p.adjustedOwnerWon,n.adjustedOwnerWon)} · 스트레스 현금 ${pct(p.stressedCashWon,n.stressedCashWon)}`);
      }
      lines.push(h.threeYearPathObserved===true?"동일 기준 3년 관측 경로 확보 (미래 지속성은 미검증)":"장기 정상화 이익 지속성 판단 보류 · 같은 기준의 3년 비교 기간 부족");
      if (Array.isArray(h.annualPoints) && h.annualPoints.every(p=>Number.isSafeInteger(p.year)&&
          [p.adjustedOwnerWon,p.stressedCashWon].every(Number.isSafeInteger))) {
        for (const p of h.annualPoints.slice(-4)) lines.push(`${p.year}년 연간 조정 주주이익 ${eokSigned(p.adjustedOwnerWon)} · 스트레스 현금 ${eokSigned(p.stressedCashWon)}`);
        if (h.annualPoints.length>=2) lines.push(h.annualMethodComparable===true?"연간 조정 분류·세금 가정 동일 (개별 연간 원문 검토, 사업구성 동일성 별도)":"연간 검토 방법 차이 · 성장률 직접 비교 보류");
      }
      if (!cash) lines.push(...recoveryLines(h.annualReportedCashRecovery));
    }
    if (cash?.basis === "matchedReportedAnnualCash" && cash.usedForValuation === false && cash.projectPaybackVerified === false &&
        dated(cash.reviewSession)&&Array.isArray(cash.points)&&cash.points.length&&cash.points.every(p=>
          [p.cfoWon,p.tangibleSpendWon,p.intangibleSpendWon,p.leaseSpendWon,p.reportedPostInvestmentWon].every(Number.isSafeInteger)&&
          p.cfoWon-p.tangibleSpendWon-p.intangibleSpendWon-p.leaseSpendWon===p.reportedPostInvestmentWon)) {
      const p=cash.points.at(-1);
      lines.push(`연간 공시 원문/API 대조 · ${cash.reviewSession} ${cash.currentBasisObserved?"동일 자료 재확인":"과거 확인"} · ${p.year}년 영업현금 ${eokSigned(p.cfoWon)}, 유형·무형투자 및 리스 ${eokSigned(p.tangibleSpendWon+p.intangibleSpendWon+p.leaseSpendWon)}, 차감 후 ${eokSigned(p.reportedPostInvestmentWon)}`);
      lines.push(...recoveryLines(cash.recovery));
      if (cash.points.length<2) lines.push("직접 확인된 연간 자료 부족 · 후속 연도 회수 여부 판단 대기");
    }
    return lines;
  }

  function renderFundamentalHistory(target,h,cash) {
    const lines=fundamentalHistoryLines(h,cash);
    if (!lines.length) return;
    const block=el("details",null,"detail-group");
    block.append(el("summary","투자 이후 현금 회수·조정 이익 지속성"));
    const list=el("ul",null,"detail-group-body");
    for (const line of lines) list.append(el("li",line));
    const receipts=new Set([...(Array.isArray(h?.samePeriodPoints)?h.samePeriodPoints.slice(-2).map(p=>p.receipt):[]),
      ...(Array.isArray(h?.annualPoints)?h.annualPoints.slice(-1).map(p=>p.receipt):[]),
      ...(Array.isArray(cash?.points)?cash.points.slice(-1).map(p=>p.receipt):[])]);
    for (const receipt of receipts) {
      if (!/^\d{14}$/.test(receipt||"")) continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receipt}`,"재무 공시 원문");
      if (link) { const item=el("li"); item.append(link); list.append(item); }
    }
    block.append(list); target.append(block);
  }

  function scenarioEvidenceLines(report) {
    if (!report || report.schema !== 1 || report.basis !== "reviewedConditionalValueOnly" || report.executionEnabled !== false ||
        report.changesValuation !== false || report.futureGrowthForecastVerified !== false ||
        (report.terminalMultipleVerified !== undefined && report.terminalMultipleVerified !== false) ||
        report.terminalGrossBeforeImmediateCashStress !== true || report.cashStressInPresentValue !== true ||
        ![report.closeWon, report.valuationBaseWon, report.reviewCeilingWon, report.reviewedUpperPresentValueWon, report.years].every(positive) ||
        !Number.isSafeInteger(report.returnBps) || report.returnBps < 0 || !Number.isSafeInteger(report.modelGrowthLimitBps) ||
        !Array.isArray(report.reviewedGrowthRangeBps) || report.reviewedGrowthRangeBps.length !== 2 ||
        !report.reviewedGrowthRangeBps.every(Number.isSafeInteger) || !Array.isArray(report.scenarios) ||
        !report.scenarios.length || report.scenarios.length > 4 || !Array.isArray(report.requiredGrowthAtClose) ||
        !report.requiredGrowthAtClose.length || report.requiredGrowthAtClose.length > 2 ||
        [...report.scenarios, ...report.requiredGrowthAtClose].some(v => !v || typeof v !== "object")) return [];
    const [low, high] = report.reviewedGrowthRangeBps;
    if (low > high || report.reviewCeilingWon > report.reviewedUpperPresentValueWon) return [];
    const expected = report.closeWon <= report.reviewCeilingWon ? "withinReviewCeiling" :
      report.closeWon > report.reviewedUpperPresentValueWon ? "aboveReviewedUpperPresentValue" : "betweenReviewedPresentValues";
    if (expected !== report.pricePosition) return [];
    const amount = n => `${won.format(n)}원`;
    const interval = (a, b) => a === b ? amount(a) : `${amount(a)}~${amount(b)}`;
    const eok = n => `${(n / 1e8).toLocaleString("ko-KR", { maximumFractionDigits: 1 })}억원`;
    const valueOk = n => Number.isSafeInteger(n) && n >= 0;
    const line = s => [s.terminalGrossPerShareMinWon, s.terminalGrossPerShareMaxWon, s.presentReviewValueMinWon, s.presentReviewValueMaxWon].every(valueOk) &&
      s.terminalGrossPerShareMinWon <= s.terminalGrossPerShareMaxWon && s.presentReviewValueMinWon <= s.presentReviewValueMaxWon &&
      positive(s.exitMultiple) && [low, high].includes(s.growthBps) && positive(s.terminalBaseEarningsWon);
    const exits = new Set(report.scenarios.map(s => s.exitMultiple));
    const combinations = new Set(report.scenarios.map(s => `${s.growthBps}:${s.exitMultiple}`));
    if (!report.scenarios.every(line) || ![...exits].every(positive) || exits.size > 2 || high > report.modelGrowthLimitBps ||
        report.scenarios.length !== new Set([low, high]).size * exits.size || combinations.size !== report.scenarios.length ||
        report.requiredGrowthAtClose.length !== exits.size || new Set(report.requiredGrowthAtClose.map(r => r.multiple)).size !== exits.size ||
        Math.max(...report.scenarios.map(s => s.presentReviewValueMaxWon)) !== report.reviewedUpperPresentValueWon ||
        report.reviewCeilingWon > Math.min(...report.scenarios.map(s => s.presentReviewValueMinWon))) return [];
    const lines = [`가치 계산 기준이익 ${eok(report.valuationBaseWon)} · 요구 수익률 연 ${report.returnBps/100}% · 검토 성장 가정 연 ${low/100}%~${high/100}%`];
    for (const s of report.scenarios) {
      lines.push(`성장 ${s.growthBps/100}% · 종료 ${s.exitMultiple}배: ${report.years}년 뒤 조건부 주당 ${interval(s.terminalGrossPerShareMinWon, s.terminalGrossPerShareMaxWon)} (즉시 상환 스트레스 전), 현재 평가 ${interval(s.presentReviewValueMinWon, s.presentReviewValueMaxWon)}${report.years === 3 ? historicalAssumptionText(s.historicalReference) : ""}`);
    }
    for (const r of report.requiredGrowthAtClose) {
      const relation = r.annualGrowthBps > high ? "aboveReviewedGrowth" : r.annualGrowthBps <= low ? "atOrBelowLowGrowth" : "withinReviewedGrowth";
      if (!exits.has(r.multiple) || !positive(r.terminalBaseEarningsWon) || !positive(r.terminalEpsWon) ||
          !Number.isSafeInteger(r.annualGrowthBps) || r.years !== report.years || r.returnBps !== report.returnBps ||
          r.growthVsReviewedRange !== relation || r.aboveModelGrowthLimit !== (r.annualGrowthBps > report.modelGrowthLimitBps)) return [];
      lines.push(`종가 ${amount(report.closeWon)}를 정당화하려면 종료 ${r.multiple}배에서 ${report.years}년 뒤 기준이익 ${eok(r.terminalBaseEarningsWon)}, 연 ${r.annualGrowthBps/100}% 성장 필요${relation === "aboveReviewedGrowth" ? " · 검토 가정 초과" : ""}${r.aboveModelGrowthLimit ? ` · 현 모델 성장 한도(${report.modelGrowthLimitBps/100}%) 초과` : ""}`);
    }
    const cap=report.capitalSensitivity;
    if (cap?.schema===1&&cap.basis==="reviewedExitMultipleAndIncrementalShareStress"&&cap.usedForValuation===false&&
        cap.forecastVerified===false&&cap.futureIssuanceVerified===false&&cap.changesValuation===false&&
        cap.newProceedsOrEarningsIncluded===false&&cap.closeWon===report.closeWon&&
        Array.isArray(cap.minimumExitMultiples)&&Array.isArray(cap.shareCapacityScenarios)) {
      for (const m of cap.minimumExitMultiples.slice(0,2)) {
        if (![low,high].includes(m.growthBps)||!positive(m.minimumExitMultipleHundredths)) continue;
        lines.push(`검토 성장률 연 ${m.growthBps/100}% 유지 시 현재 가격에 필요한 최소 종료 배수 ${(m.minimumExitMultipleHundredths/100).toFixed(2)}배${m.minimumExitMultipleHundredths>Math.max(...exits)*100?" · 검토 배수 초과":""} (적정 배수 미검증)`);
      }
      for (const s of cap.shareCapacityScenarios.slice(0,4)) {
        if (![low,high].includes(s.growthBps)||!exits.has(s.exitMultiple)||!positive(s.modeledShares)||
            !valueOk(s.maximumTotalSharesAtClose)||!Number.isSafeInteger(s.additionalShareHeadroom)||
            s.maximumTotalSharesAtClose-s.modeledShares!==s.additionalShareHeadroom) continue;
        lines.push(`성장 ${s.growthBps/100}% · 종료 ${s.exitMultiple}배: ${s.additionalShareHeadroom>=0?`추가 주식 조건부 여력 ${won.format(s.additionalShareHeadroom)}주`:`기존 검토 주식 수부터 가격 조건 미충족 (허용 주식 수 ${won.format(s.maximumTotalSharesAtClose)}주)`} · 신규 자금 유입·추가 이익 미가정, 발행 예측 아님`);
      }
    }
    if (Array.isArray(report.unapprovedDownsideStress)) {
      for (const s of report.unapprovedDownsideStress.slice(0, 2)) {
        if (!s || s.usedForValuation !== false || ![-2000, -1000].includes(s.growthBps) || s.growthBps >= low ||
            s.exitMultiple !== Math.min(...exits) || ![s.stressPresentMinWon, s.stressPresentMaxWon].every(valueOk) ||
            s.stressPresentMinWon > s.stressPresentMaxWon) continue;
        lines.push(`별도 하락 스트레스 연 ${s.growthBps/100}% · 종료 ${s.exitMultiple}배: 현재 평가 ${interval(s.stressPresentMinWon, s.stressPresentMaxWon)} (기존 상한에 미반영)${report.years === 3 ? historicalAssumptionText(s.historicalReference) : ""}`);
      }
    }
    lines.push("현재 평가는 요구 수익률·거래비용·상환 스트레스를 반영한 값이며, 미래 주가나 확정 성장 전망이 아닙니다.");
    return lines;
  }

  function renderValueScenarios(detail, report) {
    const lines = scenarioEvidenceLines(report);
    if (!lines.length) return false;
    const group = el("details", null, "detail-group");
    group.append(el("summary", "미래 가치와 현재 가격의 요구 성장"));
    const list = el("ul", null, "detail-group-body");
    for (const line of lines) list.append(el("li", line));
    group.append(list);
    detail.append(group);
    return true;
  }

  function businessGrowthLines(t) {
    const lines = [], d = t?.reportedGrowthDrivers, op = d?.operating;
    const amount = v => `${(v / 1e8).toLocaleString("ko-KR", { maximumFractionDigits: 2, signDisplay: "exceptZero" })}억원`;
    const safe = v => Number.isSafeInteger(v);
    if (d?.schema === 1 && d.basis === "reportedYtdOperatingBridge" && d.usedForValuation === false &&
        d.organicGrowthVerified === false && /^\d{14}$/.test(d.recentReceipt) && /^\d{14}$/.test(d.priorReceipt) &&
        op && [op.operatingChangeWon, op.salesEffectWon, op.marginEffectWon].every(safe) &&
        op.salesEffectWon + op.marginEffectWon === op.operatingChangeWon) {
      const labels = { salesLed: "매출 증가 효과 우세", marginLed: "이익률 개선 효과 우세", turnedProfitable: "흑자 전환",
        notBothGrowingFromProfit: "동반 성장·양수 이익 조건 미충족" };
      if (Object.hasOwn(labels, op.classification)) lines.push(`누적 영업이익 증감 ${amount(op.operatingChangeWon)} · 기존 이익률 기준 매출 효과 ${amount(op.salesEffectWon)} · 이익률 효과 ${amount(op.marginEffectWon)} (${labels[op.classification]}, 유기적 성장 미확인)`);
      const o = d.ownerBridge;
      if (o?.normalizedOwnerGrowthVerified === false && [o.ownerChangeWon, o.ownerLessOperatingChangeWon].every(safe) &&
          o.ownerChangeWon === op.operatingChangeWon + o.ownerLessOperatingChangeWon) {
        const detailed=t?.profitBridge?.usedForValuation===false&&t.profitBridge.current?.financial?.receipt===d.recentReceipt&&t.profitBridge.changes?.cumulative;
        lines.push(`${d.scope === "CFS" ? "지배주주" : "별도"} 순이익 증감 ${amount(o.ownerChangeWon)} · 영업이익 이후 잔차 ${amount(o.ownerLessOperatingChangeWon)} (${detailed?"세부 손익 대조는 아래":"일회성·세금·귀속 미분리"})`);
        if (!detailed&&[o.pretaxChangeWon, o.pretaxLessOperatingChangeWon, o.ownerLessPretaxChangeWon].every(safe) &&
            o.pretaxChangeWon === op.operatingChangeWon + o.pretaxLessOperatingChangeWon &&
            o.ownerChangeWon === o.pretaxChangeWon + o.ownerLessPretaxChangeWon) {
          lines.push(`세전이익과 영업이익 간 증감 차이 ${amount(o.pretaxLessOperatingChangeWon)} · 세전이익 이후 귀속 차이 ${amount(o.ownerLessPretaxChangeWon)}`);
        }
      }
    }
    const req = t?.businessPriceRequirement;
    if (req?.schema === 1 && req.basis === "reviewedBaseToTrailingSalesConditional" && req.usedForValuation === false &&
        req.forecastVerified === false && req.terminalMultipleVerified === false && req.changesValuation === false &&
        [req.closeWon, req.trailingSalesWon, req.reviewedBaseWon, req.years].every(positive) &&
        safe(req.baseToSalesBps) && req.baseToSalesBps >= 0 && req.baseToSalesBps <= 10000 && Array.isArray(req.rows)) {
      lines.push(`현재 가격의 사업 실적 조건 · 최근 12개월 매출 ${amount(req.trailingSalesWon)} · 검토 기준이익/매출 ${(req.baseToSalesBps/100).toFixed(2)}% (회계상 이익률 아님)`);
      for (const r of req.rows.slice(0, 2)) {
        if (![r.multiple, r.requiredTerminalBaseWon, r.requiredTerminalSalesAtSameConversionWon, r.requiredConversionAtFlatSalesBps].every(positive) || !safe(r.requiredAnnualSalesGrowthBps)) continue;
        lines.push(`종료 ${r.multiple}배 가정 · ${req.years}년 뒤 기준이익 ${amount(r.requiredTerminalBaseWon)}: 환산 비율 유지 시 매출 ${amount(r.requiredTerminalSalesAtSameConversionWon)}(연 ${(r.requiredAnnualSalesGrowthBps/100).toFixed(1)}%), 매출 불변 시 기준이익/매출 ${(r.requiredConversionAtFlatSalesBps/100).toFixed(1)}% 필요`);
      }
      const j = req.jointEarningsCashRequirement, b = j?.reviewedComponents;
      if (j?.schema === 1 && j.basis === "reviewedOwnerAndStressedCashJointRequirement" && j.usedForValuation === false &&
          j.forecastVerified === false && j.changesValuation === false && j.sameSalesGrowthVerifiedInFuture === false &&
          j.recentReceipt === req.recentReceipt && j.periodEnd === req.periodEnd && j.years === req.years &&
          j.trailingSalesWon === req.trailingSalesWon && b && [b.annualAdjustedOwnerWon, b.trailingAdjustedOwnerWon,
            b.annualStressedCashWon, b.trailingStressedCashWon].every(positive) &&
          Math.min(b.annualAdjustedOwnerWon, b.trailingAdjustedOwnerWon, b.annualStressedCashWon, b.trailingStressedCashWon) === req.reviewedBaseWon &&
          [j.trailingOwnerToSalesBps, j.trailingCashToSalesBps, j.observedYtdSalesGrowthBps].every(safe) &&
          positive(j.conditionalTerminalSalesWon) && Array.isArray(j.rows)) {
        const pct = v => (v/100).toFixed(2) + "%";
        const labels = {annualAdjustedOwnerWon: "최근 연간 조정 주주이익", trailingAdjustedOwnerWon: "최근 12개월 조정 주주이익",
          annualStressedCashWon: "최근 연간 스트레스 현금", trailingStressedCashWon: "최근 12개월 스트레스 현금"};
        const limits = (Array.isArray(j.limitingComponents) ? j.limitingComponents : []).filter(k => Object.hasOwn(labels, k)).map(k => labels[k]);
        lines.push(`가치 산정 제한 요인 · ${limits.join(", ")} · 최근 12개월 조정 주주이익 ${amount(b.trailingAdjustedOwnerWon)}(매출 대비 ${pct(j.trailingOwnerToSalesBps)}), 세금·투자·리스 차감 스트레스 현금 ${amount(b.trailingStressedCashWon)}(매출 대비 ${pct(j.trailingCashToSalesBps)})`);
        lines.push(`조건부 민감도: 최근 동일 기간 매출 증가율 ${pct(j.observedYtdSalesGrowthBps)}가 ${j.years}년간 유지될 때 종료 매출 ${amount(j.conditionalTerminalSalesWon)} (실제 전망치 아님)`);
        for (const s of j.rows.slice(0, 2)) {
          if (!req.rows.some(r => r.multiple === s.multiple && r.requiredTerminalBaseWon === s.requiredTerminalBaseWon) ||
              ![s.requiredAnnualOwnerGrowthBps, s.requiredAnnualCashGrowthBps, s.requiredOwnerAndCashToSalesAtObservedGrowthBps,
                s.ownerShortfallAtObservedSalesAndConversionWon, s.cashShortfallAtObservedSalesAndConversionWon].every(safe) ||
              !positive(s.requiredSalesToCoverBothAtUnchangedTrailingConversionsWon)) continue;
          lines.push(`종료 ${s.multiple}배 · 조정 주주이익 연 ${pct(s.requiredAnnualOwnerGrowthBps)}, 스트레스 현금 연 ${pct(s.requiredAnnualCashGrowthBps)} 필요. 최근 매출 성장 유지 시 두 금액 모두 매출의 ${pct(s.requiredOwnerAndCashToSalesAtObservedGrowthBps)} 필요 · 현재 각 환산 비율 유지 시 부족액 이익 ${amount(s.ownerShortfallAtObservedSalesAndConversionWon)}, 현금 ${amount(s.cashShortfallAtObservedSalesAndConversionWon)}`);
        }
      }
    }
    return lines;
  }

  function shareholderGrowthLines(r) {
    if (r?.schema!==1||r.basis!=="asFiledBasicAndDilutedEps"||r.usedForValuation!==false||
        r.forecastVerified!==false||r.normalizedEpsVerified!==false||r.shareCountAttributionVerified!==false||
        !/^\d{14}$/.test(r.current?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||"")) return [];
    const lines=[`주당이익 공시 ${r.current.periodEnd} · ${r.currentOriginalRechecked===true?"당일 원문 대조":r.current.observedOn+" 기존 원문 확인"} (보고 EPS, 정상화 EPS 아님)`];
    const pct=v=>`${(v/100).toFixed(2)}%`;
    for (const [key,label] of [["basic","기본 EPS"],["diluted","희석 EPS"]]) {
      const a=r.current.rows?.[key], s=r.comparison?.[key];
      if (!a||![a.ytdWon,a.quarterWon,a.comparisonYtdWon,a.comparisonQuarterWon].every(Number.isSafeInteger)||!s) continue;
      const compare=(state,old,now,rate)=>state==="directMatched"?
        `${won.format(old)}→${won.format(now)}원${Number.isSafeInteger(rate)?" ("+pct(rate)+")":" (증가율 분모 비양수)"}`:
        `${won.format(now)}원 (보고 비교 ${won.format(old)}원 · ${state==="directMismatch"?"전년 원문과 불일치":"전년 직접 원문 미확보"})`;
      lines.push(`${label} 누적 ${compare(s.ytdState,a.comparisonYtdWon,a.ytdWon,s.ytdGrowthBps)} · 최신 3개월 ${compare(s.quarterState,a.comparisonQuarterWon,a.quarterWon,s.quarterGrowthBps)}`);
    }
    if (Number.isSafeInteger(r.reportedOwnerGrowthBps)||Number.isSafeInteger(r.reportedOperatingGrowthBps)) {
      lines.push(`동일 누적 기간 ${Number.isSafeInteger(r.reportedOperatingGrowthBps)?"영업이익 "+pct(r.reportedOperatingGrowthBps):""}${Number.isSafeInteger(r.reportedOwnerGrowthBps)?" · 보고 주주이익 "+pct(r.reportedOwnerGrowthBps):""} · 주식 수·귀속 손익 영향 미분리`);
    }
    return lines;
  }

  function renderShareholderGrowth(target,r) {
    const lines=shareholderGrowthLines(r);
    if (!lines.length) return;
    const group=el("details",null,"detail-group");
    group.append(el("summary","주당 이익 성장과 희석"));
    const list=el("ul",null,"detail-group-body");
    for (const line of lines) list.append(el("li",line));
    for (const p of [r.current,r.prior]) {
      if (!/^\d{14}$/.test(p?.receipt||"")) continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${p.receipt}`,"손익계산서 원문");
      if (link) {const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function operatingCashDriverLines(r) {
    if (r?.schema!==1||r.basis!=="asFiledOperatingCashBridge"||r.usedForValuation!==false||
        r.forecastVerified!==false||r.normalizedCashVerified!==false||
        !/^\d{14}$/.test(r.current?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||"")) return [];
    const a=r.currentAmounts,b=r.comparativeAmounts,d=r.changeWon;
    if (![a?.cfoWon,b?.cfoWon].every(Number.isSafeInteger)) return [];
    const won100=v=>`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`;
    const change=(key,label)=>Number.isSafeInteger(a[key])&&Number.isSafeInteger(b[key])?
      `${label}: ${won100(b[key])} → ${won100(a[key])}${Number.isSafeInteger(d?.[key])?" (변화 "+won100(d[key])+")":""}`:null;
    const state={directMatched:"핵심 합계 전년 직접 원문 일치",directMismatch:"전년 직접 원문 불일치 · 변화 해석 보류",priorOriginalPending:"현재 공시의 전년 비교값 · 전년 직접 원문 미확보"}[r.comparisonState];
    if (!state) return [];
    const lines=[`${r.current.periodEnd} 누적 · ${r.current.scope==="CFS"?"연결":"별도"} · ${state} · ${r.currentOriginalRechecked?"당일 원문 대조":r.current.observedOn+" 기존 원문 확인"}`,change("cfoWon","영업현금흐름")];
    for(const [key,label] of [["assetLiabilityEffectWon","보고 영업자산·부채 변동의 현금 효과"],["cfoExcludingAssetLiabilityEffectWon","해당 변동만 제외한 산술 비교 (정상화 현금 아님)"],["generatedCashWon","영업에서 창출된 현금 (세금·이자 등 반영 전)"]]) {
      const line=change(key,label);if(line) lines.push(line);
    }
    if (!Number.isSafeInteger(a.assetLiabilityEffectWon)) lines.push("전체 영업자산·부채 변동 합계 미확인 (0원으로 처리하지 않음)");
    const named=a.namedOperatingCashEffectsWon||{}, previous=b.namedOperatingCashEffectsWon||{};
    for(const [key,label] of [["receivables","매출채권"],["inventory","재고"],["payables","매입채무"],["customerAdvance","계약부채·선수금"]]) {
      if (Number.isSafeInteger(named[key])) lines.push(`${label} 현금 효과: ${Number.isSafeInteger(previous[key])?won100(previous[key])+" → ":""}${won100(named[key])}`);
    }
    for(const [label,amount] of Object.entries(a.financialCashEffectsWon||{})) {
      if (Number.isSafeInteger(amount)) lines.push(`${label}: ${Number.isSafeInteger(b.financialCashEffectsWon?.[label])?won100(b.financialCashEffectsWon[label])+" → ":""}${won100(amount)}`);
    }
    const checks=Array.isArray(r.followupChecks)?r.followupChecks:[];
    if (checks.includes("greaterOperatingAssetLiabilityCashBurden"))
      lines.push("추적: 영업자산·부채의 현금 부담이 확대됨. 매출 회수 및 재고 소진을 다음 동일 기간에 확인.");
    if (checks.includes("cashDeclinedDespiteOtherCashImprovement"))
      lines.push("추적: 해당 변동을 제외한 산술 비교는 개선됐지만 실제 영업현금흐름은 감소. 현금 회수 근거가 필요함.");
    if (checks.includes("customerFundingAndOperatingAssetBurdenCoexist"))
      lines.push("추적: 고객 계약부채·선수금의 양(+)의 효과와 매출채권·재고 부담이 공존. 납품·잔금 회수 및 선수금 지속 여부 확인.");
    if (r.comparisonState==="priorOriginalPending") lines.push("다음 확인: 전년 동일 회계범위 원문과 비교값 대조.");
    lines.push("공시상 과거 현금 효과만 표시. 미래 현금·정상화 이익·매수 검토 가격을 확정하지 않음.");
    return lines;
  }

  function renderOperatingCashDrivers(target,r) {
    const lines=operatingCashDriverLines(r);
    if (!lines.length) return;
    const group=el("details",null,"detail-group");
    group.append(el("summary","성장에 필요한 운전자본과 현금의 원천"));
    const list=el("ul",null,"detail-group-body");
    for (const line of lines) list.append(el("li",line));
    for (const p of [r.current,r.prior]) {
      if (!/^\d{14}$/.test(p?.receipt||"")) continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${p.receipt}`,"현금흐름표·주석 원문");
      if (link) {const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function assetEfficiencyLines(r,state) {
    if (!r) return state==="originalEvidencePending"?["동일 범위 재무상태표·손익계산서 원문 대조 대기"]:
      state==="newerPeriodicReportPending"?["새 정기·정정 공시 확인 · 기존 효율 계산 보류"]:[];
    if (r.schema!==1||r.basis!=="reportedAverageTotalAssetEfficiency"||r.usedForValuation!==false||
        r.forecastVerified!==false||r.investedCapitalVerified!==false||r.financingCashVerified!==false||
        !/^\d{14}$/.test(r.current?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||"")) return [];
    const a=r.currentPeriod,b=r.priorPeriod,cl=r.closingBalanceWon,op=r.openingBalanceWon;
    const keys=["averageAssetsTwiceWon","salesWon","operatingWon","turnoverBps","operatingReturnOnAverageAssetsBps","operatingMarginBps"];
    if (!keys.every(k=>Number.isSafeInteger(a?.[k]))||!["assets","equity","liabilities","cash"].every(k=>Number.isSafeInteger(cl?.[k])&&Number.isSafeInteger(op?.[k]))) return [];
    const amount=v=>`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`;
    const pct=v=>`${(v/100).toFixed(2)}%`, turnover=v=>`${(v/10000).toFixed(3)}회`;
    const matched=r.comparisonState==="directMatched"&&keys.every(k=>Number.isSafeInteger(b?.[k]));
    const comparison=matched?"전년 동기 직접 원문 일치":r.comparisonState==="directMismatch"?"전년 손익 원문 불일치 · 비교 보류":"전년 동기 자산 효율 비교 근거 미확보";
    const show=(k,fmt)=>`${matched?fmt(b[k])+" → ":""}${fmt(a[k])}`;
    const lines=[`${r.current.periodEnd} 누적 · ${r.current.scope==="CFS"?"연결":"별도"} · ${comparison} · ${r.currentOriginalRechecked?"당일 원문 대조":r.current.observedOn+" 기존 원문 확인"}`,
      `평균 총자산 ${show("averageAssetsTwiceWon",v=>amount(v/2))} · 매출 ${show("salesWon",amount)} · 영업이익 ${show("operatingWon",amount)}`,
      `총자산회전율 ${show("turnoverBps",turnover)} · 평균 총자산 대비 영업이익 ${show("operatingReturnOnAverageAssetsBps",pct)} · 영업이익률 ${show("operatingMarginBps",pct)} (누적 기간, 연환산 아님)`];
    const d=r.operatingChangeBridge;
    if (matched&&[d?.operatingChangeWon,d?.assetScaleEffectWon,d?.assetTurnoverEffectWon,d?.operatingMarginEffectWon,d?.averageAssetsGrowthBps,d?.salesGrowthBps].every(Number.isSafeInteger)&&
        d.assetScaleEffectWon+d.assetTurnoverEffectWon+d.operatingMarginEffectWon===d.operatingChangeWon) {
      lines.push(`동일 기간 평균 총자산 증가율 ${pct(d.averageAssetsGrowthBps)} · 매출 증가율 ${pct(d.salesGrowthBps)}`);
      lines.push(`영업이익 변화 ${amount(d.operatingChangeWon)} = 자산 규모 ${amount(d.assetScaleEffectWon)} + 회전율 ${amount(d.assetTurnoverEffectWon)} + 이익률 ${amount(d.operatingMarginEffectWon)} (순차 산술 분해)`);
    }
    lines.push(`전년 말 → 보고 기말: 총자산 ${amount(op.assets)} → ${amount(cl.assets)} / 부채 ${amount(op.liabilities)} → ${amount(cl.liabilities)} / 자본 ${amount(op.equity)} → ${amount(cl.equity)}`);
    lines.push(`현금성자산 ${amount(op.cash)} → ${amount(cl.cash)}${Number.isSafeInteger(op.retained)&&Number.isSafeInteger(cl.retained)?" · 이익잉여금 "+amount(op.retained)+" → "+amount(cl.retained):""}`);
    const ratios=[];
    for (const [k,label] of [["currentRatioBps","유동비율"],["cashToCurrentLiabilitiesBps","현금성자산/유동부채"],["liabilitiesToEquityBps","부채비율"]]) {
      if(Number.isSafeInteger(r.closingRatios?.[k])) ratios.push(`${label} ${Number.isSafeInteger(r.openingRatios?.[k])?pct(r.openingRatios[k])+" → ":""}${pct(r.closingRatios[k])}`);
    }
    if(ratios.length) lines.push(ratios.join(" · "));
    const changes=Array.isArray(r.equityMovementsWon)?r.equityMovementsWon:[];
    if(changes.length) {
      const ranked=changes.filter(x=>typeof x.label==="string"&&Number.isSafeInteger(x.equityWon)&&Number.isSafeInteger(x.retainedWon))
        .sort((x,y)=>Math.max(Math.abs(y.equityWon),Math.abs(y.retainedWon))-Math.max(Math.abs(x.equityWon),Math.abs(x.retainedWon))).slice(0,4);
      if(ranked.length) lines.push("자본변동표 대조 주요 항목: "+ranked.map(x=>`${x.label} (자본 ${amount(x.equityWon)}, 이익잉여금 ${amount(x.retainedWon)})`).join(" · "));
    }
    const checks=Array.isArray(r.followupChecks)?r.followupChecks:[];
    const messages={verifyUtilizationOfExpandedAssets:"자산 증가 대비 회전율 저하: 증설·재고·채권·금융자산 증가의 향후 매출 기여 확인.",
      verifyProfitYieldOnExpandedAssets:"평균 총자산 대비 영업이익 하락: 추가 자산의 수익 창출과 마진 유지 확인.",
      verifyNearTermFundingCapacity:"유동자산 또는 자본 여력 주의: 차입 만기와 실제 현금 확보 확인.",
      reconcileEquityGrowthAndRetainedEarnings:"자본 증가와 이익잉여금 감소 공존: 자본변동표의 원인 확인.",
      retainedEquityReclassificationObserved:"이익잉여금 감소에 자본 내부 재분류 영향 확인 (그 금액은 총자본 증감 없음).",
      reconcileLiquidityAndLiabilityGrowth:"현금 감소와 부채 증가 공존: 차입·상환 및 자산 투자 확인."};
    for(const k of checks) if(Object.hasOwn(messages,k)) lines.push("추적: "+messages[k]);
    lines.push("총자산에는 금융·비영업 자산 포함. 투하자본수익률·성장투자 수익률·유기적 성장·미래 자본조달은 미검증.");
    return lines;
  }

  function renderAssetEfficiency(target,r,state) {
    const lines=assetEfficiencyLines(r,state);
    if(!lines.length) return;
    const group=el("details",null,"detail-group");
    group.append(el("summary",r?"자산 효율성과 성장 재무 여력":"자산 효율성과 성장 재무 여력 · 근거 대기"));
    const list=el("ul",null,"detail-group-body");
    for(const line of lines) list.append(el("li",line));
    for(const p of [r?.current,r?.prior]){
      if(!/^\d{14}$/.test(p?.receipt||"")) continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${p.receipt}`,"재무상태표·손익·자본변동 원문");
      if(link){const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function customerExposureLines(r,state) {
    if(!r) return state==="originalEvidencePending"?["동일 기간·회계범위의 주요 고객 매출 원문 대조 대기"]:
      state==="newerPeriodicReportPending"?["새 정기·정정 공시 확인 · 기존 고객 비중 판단 보류"]:[];
    if(r.schema!==1||r.basis!=="asFiledMaterialCustomerExposure"||r.usedForValuation!==false||r.forecastVerified!==false||
        r.customerIdentityVerified!==false||r.customerRetentionVerified!==false||r.allCustomerSalesVerified!==false||
        !/^\d{14}$/.test(r.current?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||
        !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||"")) return [];
    const a=r.currentExposure;
    if(!Number.isSafeInteger(a?.salesWon)||a.salesWon<=0||!Array.isArray(a.materialAmountsWon)) return [];
    const pct=v=>`${(v/100).toFixed(2)}%`;
    const amount=v=>`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`;
    const exposure=x=>{
      if(x?.state==="explicitNoMaterialCustomer") return "공시상 10% 이상 고객 없음";
      if(x?.state==="noQuantifiedMaterialAmount") return "10% 이상에 해당하는 확인 금액 없음 (명시적 무고객 공시와 다름)";
      if(x?.state==="reportedMaterialAmounts"&&Array.isArray(x.materialAmountsWon)&&x.materialAmountsWon.length&&
          x.materialAmountsWon.every(Number.isSafeInteger)&&Number.isSafeInteger(x.materialShareBps)&&Number.isSafeInteger(x.largestShareBps))
        return `${x.materialAmountsWon.length}곳 합계 ${pct(x.materialShareBps)} · 가장 큰 공시 고객 ${pct(x.largestShareBps)}`;
      return "같은 기간 금액 미확인";
    };
    const basis={matchedRevenueTotal:"별도 매출 합계 대조",reportedRatioMatchesCumulative:"공시 비율과 누적 매출 대조",reportedCustomerSumExceedsStandalone:"고객 매출 합계가 3개월 매출 초과 · 누적 기간 대조"}[r.current.evidence?.periods?.current?.periodBasis];
    if(!basis) return [];
    const lines=[`${r.current.periodEnd} 누적 · ${r.current.scope==="CFS"?"연결":"별도"} · ${basis} · ${r.currentOriginalRechecked?"당일 원문":"기존 원문 "+r.current.observedOn}`,
      `전체 매출 ${amount(a.salesWon)} · 당기 공시된 10% 이상 고객: ${exposure(a)}`];
    if(a.state==="reportedMaterialAmounts") lines.push("해당 고객별 매출(금액순): "+a.materialAmountsWon.map(amount).join(" / "));
    if(r.comparativeExposure) lines.push("현재 보고서 전년 비교값: "+exposure(r.comparativeExposure));
    if(r.directPriorExposure) lines.push("직접 전년 원문: "+exposure(r.directPriorExposure));
    const summary={directMatched:"전년 원문의 공개 금액 집합 대조 일치 (익명 고객 동일성 미검증)",
      directMismatch:"전년 직접 원문과 공개 금액 구성이 불일치 · 증감 판단 보류",
      priorNotComparable:"전년 직접 원문과 공개 상태·금액을 동등하게 비교할 수 없음",
      priorOriginalPending:"전년 직접 원문 미확보 · 당기 공시 비교값만 사용"}[r.comparisonState];
    if(summary) lines.push(summary);
    if(a.state==="reportedMaterialAmounts"&&Number.isSafeInteger(a.largestCustomer10PctDeclineSalesEffectBps)) {
      lines.push(`가정: 가장 큰 공시 고객의 매출만 10% 감소하면 총매출 ${pct(a.largestCustomer10PctDeclineSalesEffectBps)} 감소${Number.isSafeInteger(a.otherSalesGrowthToOffsetBps)?" · 이를 상쇄하려면 나머지 고객 매출 "+pct(a.otherSalesGrowthToOffsetBps)+" 증가 필요":""} (조건부 산술, 전망 아님)`);
      lines.push("추적: 고객별 반복 발주·장기계약 갱신·회수 및 대체 고객 매출 확인.");
    } else {
      lines.push("추적: 10% 미만 고객 분포와 국가·채널·전방산업 집중은 별도 확인.");
    }
    if(r.current.scope==="OFS") lines.push("별도 법인 매출 기준 · 연결회사 외부 고객의 비중으로 해석하지 않음.");
    lines.push("공개 명단과 익명 표기는 전체 고객 분포·고객 동일성·미래 재계약·이익률·가격의 확정 근거가 아님.");
    return lines;
  }

  function renderCustomerExposure(target,r,state) {
    const lines=customerExposureLines(r,state);
    if(!lines.length) return;
    const group=el("details",null,"detail-group");
    group.append(el("summary",r?"고객 집중도와 매출 지속성":"고객 집중도와 매출 지속성 · 근거 대기"));
    const list=el("ul",null,"detail-group-body");
    for(const line of lines) list.append(el("li",line));
    for(const p of [r?.current,r?.prior]){
      if(!/^\d{14}$/.test(p?.receipt||"")) continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${p.receipt}`,"주요 고객 주석 원문");
      if(link){const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function segmentProfitLines(r,state) {
    if(!r) return state==="originalEvidencePending"?["회사 전체 손익과 대조되는 사업부 영업이익 원문 근거 대기"]:
      state==="newerPeriodicReportPending"?["새 정기·정정 공시 확인 · 기존 사업부 손익 판단 보류"]:[];
    if(r.schema!==1||r.basis!=="asFiledBusinessSegmentProfit"||r.usedForValuation!==false||r.organicGrowthVerified!==false||
      r.forecastVerified!==false||r.segmentProfitRecurringVerified!==false||!/^\d{14}$/.test(r.current?.receipt||"")||
      !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||"")) return [];
    const a=r.currentPeriod,b=r.comparativePeriod;
    if(a?.operatingProof!=="matched"||!Array.isArray(a.segments)||!a.segments.length||
      ![a.financialSalesWon,a.financialOperatingWon,a.positiveSegmentOperatingWon,a.lossSegmentOperatingWon].every(Number.isSafeInteger)) return [];
    const won100=v=>`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`;
    const pct=v=>`${(v/100).toFixed(2)}%`;
    const status={directMatched:"직접 전년 사업부 손익 대조 일치",directSalesMatchedProfitPending:"직접 전년 사업부 매출 대조 일치 · 사업부 이익 직접 대조 미완료",
      directMismatch:"전년 직접 원문과 사업부 금액 불일치 · 증감 판단 보류",directNotComparable:"직접 전년 사업 구분·조정액 대조 불충분",
      priorOriginalPending:"전년 직접 원문 미확보 · 현재 공시의 전년 비교값"}[r.comparisonState];
    if(!status) return [];
    const basis=a.basis==="reportedExternalRevenue"?"외부 매출 기준":"회사 공시 부문 매출 · 연결 조정 전";
    const lines=[`${r.current.periodEnd} 누적 · ${r.current.scope==="CFS"?"연결":"별도"} · ${basis} · ${status} · ${r.currentOriginalRechecked?"당일 원문":"기존 원문 "+r.current.observedOn}`];
    const matchedCurrent=r.comparisonState!=="directMismatch"&&r.comparisonState!=="directNotComparable"&&b?.basis===a.basis&&
      b.operatingProof==="matched"&&Array.isArray(b.segments)&&b.segments.length===a.segments.length&&a.segments.every(x=>b.segments.some(y=>y.label===x.label));
    for(const x of a.segments){
      if(typeof x.label!=="string"||![x.salesWon,x.operatingWon].every(Number.isSafeInteger))continue;
      const old=matchedCurrent?b.segments.find(y=>y.label===x.label):null;
      const v=(k,fmt)=>`${Number.isSafeInteger(old?.[k])?fmt(old[k])+" → ":""}${fmt(x[k])}`;
      lines.push(`${x.label}: 매출 ${v("salesWon",won100)} · 영업손익 ${v("operatingWon",won100)}${Number.isSafeInteger(x.operatingMarginBps)?" · 보고 부문 매출 대비 이익률 "+v("operatingMarginBps",pct):""}${Number.isSafeInteger(x.externalSalesWon)?" · 당기 외부 매출 "+won100(x.externalSalesWon):""}`);
    }
    lines.push(`회사 전체 영업이익 ${won100(a.financialOperatingWon)}${Number.isSafeInteger(a.reportedOperatingAdjustmentWon)?" · 보고 부문 조정 "+won100(a.reportedOperatingAdjustmentWon):""}`);
    if(Number.isSafeInteger(a.largestPositiveProfitShareBps)) lines.push(`양수 부문 이익 합계 중 ${a.largestPositiveSegment} ${pct(a.largestPositiveProfitShareBps)} · 다른 적자 부문 이익 차감 ${won100(a.lossSegmentOperatingWon)}${Number.isSafeInteger(a.lossOffsetOfPositiveProfitBps)?" (양수 부문 이익 합계 대비 "+pct(a.lossOffsetOfPositiveProfitBps)+")":""}`);
    const d=r.operatingChangeBridge;
    if(matchedCurrent&&Number.isSafeInteger(d?.operatingChangeWon)&&Number.isSafeInteger(d?.reconciliationAndRoundingResidualWon)&&Array.isArray(d.segments)&&
      d.segments.every(x=>typeof x.label==="string"&&Number.isSafeInteger(x.operatingChangeWon))&&
      d.segments.reduce((s,x)=>s+x.operatingChangeWon,0)+d.reconciliationAndRoundingResidualWon===d.operatingChangeWon) {
      lines.push(`회사 전체 영업이익 변화 ${won100(d.operatingChangeWon)}: ${d.segments.map(x=>x.label+" "+won100(x.operatingChangeWon)).join(" + ")} + 조정·반올림 잔차 ${won100(d.reconciliationAndRoundingResidualWon)}`);
    }
    const tech=r.reportedTechnologyRevenue;
    if(tech?.recurringRevenueVerified===false&&tech.usedForValuation===false) {
      const x=tech.periods?.current,y=tech.periods?.comparative;
      if(typeof x?.label==="string"&&Number.isSafeInteger(x.reportedRevenueWon)&&Number.isSafeInteger(x.shareBps))
        lines.push(`보고 ${x.label}: ${y?.label===x.label&&Number.isSafeInteger(y.reportedRevenueWon)?won100(y.reportedRevenueWon)+" → ":""}${won100(x.reportedRevenueWon)} · 현재 회사 매출의 ${pct(x.shareBps)} (반복 인식 미검증 · 사업부 이익에 임의 귀속하지 않음)`);
      const d=tech.asFiledRevenueChange;
      if([d?.totalSalesChangeWon,d?.reportedLineChangeWon,d?.lineShareOfPositiveSalesChangeBps].every(Number.isSafeInteger))
        lines.push(`현재 보고서 비교 매출 증가 ${won100(d.totalSalesChangeWon)} 중 해당 항목 증가 ${won100(d.reportedLineChangeWon)} (${pct(d.lineShareOfPositiveSalesChangeBps)})${Number.isSafeInteger(d.remainingSalesGrowthBps)?" · 해당 항목 제외 매출 변화 "+pct(d.remainingSalesGrowthBps):""} (산술 비교, 정상화 매출 아님)`);
    }
    const checks=Array.isArray(r.followupChecks)?r.followupChecks:[];
    const msg={singleReportableSegment:"단일 보고 부문: 품목·고객별 영업이익과 분산 정도는 별도 확인.",
      verifyPrimaryProfitDurability:"양수 영업이익이 한 보고 부문에 집중: 주력 사업의 수요·이익률 지속 여부 확인.",
      verifyLossSegmentRecovery:"적자 부문: 투자 이후 손익 회복 또는 추가 손실 부담 확인.",
      companyProfitGrowthMasksSegmentDecline:"회사 전체 이익 성장에도 일부 부문 이익 감소: 부문별 성장 논리 재점검.",
      verifyTechnologyRevenueRepeatability:"기술수익 증가: 계약 조건·실제 인식 시점·반복 가능성 확인."};
    for(const k of checks) if(Object.hasOwn(msg,k)) lines.push("추적: "+msg[k]);
    lines.push("동일 부문 명칭은 연결 사업 범위·유기적 성장·정상화 이익·장래 매출의 동일성이나 적정 가격을 입증하지 않음.");
    return lines;
  }

  function renderSegmentProfit(target,r,state) {
    const lines=segmentProfitLines(r,state);
    if(!lines.length) return;
    const group=el("details",null,"detail-group");
    group.append(el("summary",r?"사업부별 이익과 성장 지속성":"사업부별 이익과 성장 지속성 · 근거 대기"));
    const list=el("ul",null,"detail-group-body");
    for(const line of lines) list.append(el("li",line));
    for(const p of [r?.current,r?.prior]){
      if(!/^\d{14}$/.test(p?.receipt||"")) continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${p.receipt}`,"사업부문 손익 원문");
      if(link){const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function researchInvestmentLines(r,state) {
    if(!r) return state==="originalEvidencePending"?["동일 기간·회계범위의 연구개발비·개발비 원문 대기"]:
      state==="newerPeriodicReportPending"?["새 정기·정정 공시 확인 · 기존 연구개발 판단 보류"]:[];
    if(r.schema!==1||r.basis!=="reportedResearchInvestment"||r.usedForValuation!==false||
      r.forecastVerified!==false||r.normalizedProfitVerified!==false||r.innovationReturnVerified!==false||
      !/^\d{14}$/.test(r.current?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||
      !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||"")) return [];
    const a=r.currentResearch;
    if(!a||!Object.keys(a).length)return [];
    const won=v=>Number.isSafeInteger(v)?(v!==0&&Math.abs(v)<10000?`${v.toLocaleString("ko-KR")}원`:`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:4})}억원`):"미확인";
    const pct=v=>Number.isSafeInteger(v)?`${(v/100).toFixed(2)}%`:"미확인";
    const lines=[`${r.current.periodEnd} 누적 · ${r.current.scope==="CFS"?"연결":"별도"} · ${r.currentOriginalRechecked?"당일 원문":"보관 원문 "+r.current.observedOn}`];
    for(const k of ["expense","business"]){
      const d=a[k];
      if(!d||!Number.isSafeInteger(d.researchCostWon)||k==="business"&&r.expenseAndBusinessMatch===true)continue;
      const b={beforeGrant:"보조금 차감 전",afterGrant:"보조금 차감 후",unspecified:"보조금 기준 미확인"}[d.grantBasis];
      lines.push(`${k==="expense"?"손익 주석 연구개발 총지출액":"사업보고 연구개발비"} ${won(d.researchCostWon)} · 매출 대비 ${pct(d.researchToSalesBps)}${b?" · "+b:""}`);
      if(Number.isSafeInteger(d.expenseClassifiedWon))lines.push(`보고 비용 분류 ${won(d.expenseClassifiedWon)}${Number.isSafeInteger(d.reportedGrantSignedWon)?" · 보고 보조금 "+won(d.reportedGrantSignedWon):""} (제조경비·현금 지출과 당기 손익은 동일하지 않을 수 있음)`);
      if(Number.isSafeInteger(d.capitalizedWon))lines.push(`보고 개발비 자산화 ${won(d.capitalizedWon)} · 보고 연구개발비 대비 ${pct(d.capitalizedShareBps)} · 영업이익 대비 ${pct(d.capitalizedToOperatingProfitBps)} (이익 차감 가정 아님)`);
      else lines.push(d.capitalizedDisclosure==="dashNotZero"?"공시 개발비 자산화 칸은 대시(0으로 단정하지 않음)":"개발비 자산화 금액 미확인");
      if(k==="business"&&d.accountingState!=="reportedPartsReconciled")lines.push("비용·자산화 분류 합계 미대조: 연구개발비 총액만 확인.");
    }
    if(r.expenseAndBusinessMatch===true)lines.push("당기 사업 공시와 손익 주석의 연구개발비·자산화·비용 분류 일치");
    else if(r.expenseAndBusinessMatch===false)lines.push("당기 사업 공시와 손익 주석 금액 차이 · 동일 금액으로 간주하지 않음");
    const names={expense:"손익 주석 연구개발비",business:"사업 공시 연구개발비",asset:"개발비 장부잔액"};
    for(const [k,d] of Object.entries(r.changes||{})){
      if(!names[k]||![d.changeWon,d.growthBps].every(Number.isSafeInteger)||!["directPrior","currentReportComparative"].includes(d.source))continue;
      lines.push(`${names[k]} 전년 동기 변화 ${won(d.changeWon)} (${pct(d.growthBps)}) · ${d.source==="directPrior"?"전년 직접 원문":"현재 보고서 비교값"}${Number.isSafeInteger(d.intensityChangeBps)?" · 매출 대비 비중 변화 "+(d.intensityChangeBps/100).toFixed(2)+"%p":""}`);
    }
    for(const k of ["expense","business","asset"]){
      if(a[k]&&!r.changes?.[k]&&!(k==="business"&&r.expenseAndBusinessMatch===true))
        lines.push(`${names[k]}: 전년 동기 비교 근거 미확보 또는 대조 불충분`);
    }
    const x=a.asset;
    if(x&&[x.openingWon,x.closingWon,x.rollforwardResidualWon].every(Number.isSafeInteger)){
      lines.push(`개발비 장부잔액 기초 ${won(x.openingWon)} → 기말 ${won(x.closingWon)} · 변동 합계 대조`);
      const movements=Object.entries(x.movementsWon||{}).filter(([k,v])=>typeof k==="string"&&Number.isSafeInteger(v)&&v!==0);
      if(movements.length)lines.push(`보고 변동: ${movements.map(([k,v])=>k+" "+won(v)).join(" · ")}`);
      if(Number.isSafeInteger(x.internalIncreaseWon))lines.push(`내부 창출 개발비 증가 ${won(x.internalIncreaseWon)} · 외부 취득 ${won(x.externalIncreaseWon)}`);
      if(Number.isSafeInteger(r.developmentIncreaseLessReportedCapitalizationWon))lines.push(`장부 내부창출 증가와 사업 공시 자산화 금액 차이 ${won(r.developmentIncreaseLessReportedCapitalizationWon)} · 서로 다른 금액을 임의 합산하지 않음`);
    }
    const project=a.project;
    if(project?.commercialReturnVerified===false&&Number.isSafeInteger(project.carryingWon)&&Number.isSafeInteger(project.remainingAmortizationMonths)&&typeof project.reportedDescription==="string"){
      lines.push(`공시 개별 개발 자산 ${won(project.carryingWon)} · 잔여 상각 기간 ${project.remainingAmortizationMonths}개월`);
      lines.push(project.reportedDescription);
    }
    lines.push("추적: 제품 승인·고객 인증·반복 판매·실제 마진과 현금 회수, 개발 자산 상각·손상. 연구비 자체는 성장률·정상 이익·적정 가격의 증명이 아님.");
    return lines;
  }

  function renderResearchInvestment(target,r,state) {
    const lines=researchInvestmentLines(r,state);
    if(!lines.length)return;
    const group=el("details",null,"detail-group");
    group.append(el("summary",r?"연구개발 투자와 회계처리":"연구개발 투자와 회계처리 · 근거 대기"));
    const list=el("ul",null,"detail-group-body");
    for(const line of lines)list.append(el("li",line));
    for(const p of [r?.current,r?.prior]){
      if(!/^\d{14}$/.test(p?.receipt||""))continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${p.receipt}`,"연구개발비·개발비 공시 원문");
      if(link){const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function acquisitionEvidenceLines(r,state) {
    if(!r)return state==="newerPeriodicReportPending"?["새 정기·정정 공시 확인 · 이전 인수 근거 재대조 대기"]:[];
    if(r.schema!==1||r.basis!=="reportedBusinessCombination"||r.usedForValuation!==false||
      r.organicGrowthVerified!==false||r.acquiredProfitContributionVerified!==false||r.investmentReturnVerified!==false||
      !/^\d{14}$/.test(r.current?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.periodEnd||"")||
      !/^\d{4}-\d{2}-\d{2}$/.test(r.current?.observedOn||""))return [];
    const d=r.transaction;
    if(typeof d?.target!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(d.acquisitionDate||"")||
      ![d.considerationWon,d.identifiableNetAssetsWon,d.acquiredStakeBps].every(Number.isSafeInteger))return [];
    const won=v=>Number.isSafeInteger(v)?(v!==0&&Math.abs(v)<1e6?`${v.toLocaleString("ko-KR")}원`:`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`):"미확인";
    const pct=v=>Number.isSafeInteger(v)?`${(v/100).toFixed(2)}%`:"미확인";
    const lines=[`${d.acquisitionDate} ${d.target} · 공시 취득 지분율 ${pct(d.acquiredStakeBps)} · ${r.current.periodEnd} 연결 원문`,
      `이전대가 ${won(d.considerationWon)} · 식별가능 순자산 ${won(d.identifiableNetAssetsWon)} · ${Number.isSafeInteger(d.reportedGoodwillWon)?"인식 영업권 "+won(d.reportedGoodwillWon):"영업권 별도 금액 미표기(0으로 단정하지 않음)"}`];
    if(d.measurementProvisional===true)lines.push("취득일 공정가치 잠정 측정 · 최종 평가 및 후속 정산 확인");
    const components=Object.entries(d.considerationComponentsWon||{}).filter(([k,v])=>Number.isSafeInteger(v));
    const names={"이전된현금":"이전 현금","미지급인수대가":"미지급 인수대가","취득자의지분":"취득자 지분","기존거래의정산":"기존 거래 정산"};
    if(components.length)lines.push("이전대가 구성: "+components.map(([k,v])=>(names[k]||k)+" "+won(v)).join(" · "));
    const liabilities=Object.values(d.acquiredLiabilitiesSignedWon||{});
    if(liabilities.length&&liabilities.every(Number.isSafeInteger))lines.push(`인수 부채 항목 합계 ${won(-liabilities.reduce((s,v)=>s+v,0))} (별도 표시된 이연법인세 등 제외)`);
    const c=r.cashReconciliation;
    if(c&&[c.asFiledNetCashWon,c.calculatedNetCashWon,c.residualWon].every(Number.isSafeInteger)){
      lines.push(`현금흐름표 사업결합 ${won(c.asFiledNetCashWon)} · ${c.basis==="reportedAcquiredCashLessTransferredCash"?"취득 현금 - 이전 현금":"취득 현금 - 총이전대가(현금 지급 총액으로 단정하지 않음)"} ${won(c.calculatedNetCashWon)} · ${c.matched===true?"대조 일치":"불일치"}${c.residualWon?" · 잔차 "+won(c.residualWon):""} (이익·투자 회수 아님)`);
    }else lines.push("실제 인수 관련 현금흐름 대조 미완료");
    const p=r.assetExpansion;
    if(p&&[p.openingWon,p.closingWon,p.acquiredWon,p.netChangeWon].every(Number.isSafeInteger))
      lines.push(`유형자산·사용권자산 장부 ${won(p.openingWon)} → ${won(p.closingWon)}, 사업결합 취득 ${won(p.acquiredWon)}${Number.isSafeInteger(p.acquiredShareOfPositiveNetChangeBps)?" (순증가액의 "+pct(p.acquiredShareOfPositiveNetChangeBps)+")":""} · 자체 설비 투자나 판매 증가로 간주하지 않음`);
    const s=r.reportedSubsidiary;
    if(s?.consolidatedContributionVerified===false&&Number.isSafeInteger(s.salesWon)&&Number.isSafeInteger(s.netIncomeWon))
      lines.push(`종속회사 공시 요약 재무: 매출 ${won(s.salesWon)} · 분기순손익 ${won(s.netIncomeWon)} (취득일 이후 연결 기여액·내부거래 제거 미검증)`);
    lines.push("추적: 인수 이후 실제 매출·영업손익·현금 회수, 연결 내부거래와 기존 사업의 동일 범위 비교. 공시 인수 금액은 투자 회수·유기적 성장률·적정 가격의 증명이 아님.");
    return lines;
  }

  function scopeRosterLines(r) {
    if(r?.schema!==1||r.basis!=="reportedConsolidationRoster"||r.usedForValuation!==false||r.organicGrowthVerified!==false||
      r.consolidatedContributionVerified!==false||r.legalIdentityVerified!==false||!Array.isArray(r.newReportedNames)||
      !Array.isArray(r.removedReportedNames)||![r.currentNames,r.directPriorNames,r.matchedNames].every(Number.isSafeInteger)||
      !/^\d{14}$/.test(r.current?.financial?.receipt||"")||!/^\d{14}$/.test(r.prior?.financial?.receipt||""))return [];
    const won=v=>Number.isSafeInteger(v)?(v!==0&&Math.abs(v)<1e6?`${v.toLocaleString("ko-KR")}원`:`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})}억원`):"금액 미확인";
    const pct=v=>Number.isSafeInteger(v)?`${(v/100).toFixed(2)}%`:"미확인";
    const lines=[`전년 직접 원문 vs 현재 연결 대상 명칭 ${r.directPriorNames} → ${r.currentNames}개 · 공통 ${r.matchedNames}개 · 새 명칭 ${r.newReportedNames.length}개 · 빠진 명칭 ${r.removedReportedNames.length}개 (법인 동일성·편입일 별도 확인)`];
    for(const n of r.newReportedNames){
      if(typeof n.reportedName!=="string")continue;
      const s=n.reportedSubsidiaryResults;
      const stake=Number.isSafeInteger(n.previousYearEndStakeBps)&&n.previousYearEndStakeBps!==n.currentStakeBps?pct(n.previousYearEndStakeBps)+"(직전 연말) → "+pct(n.currentStakeBps):pct(n.currentStakeBps);
      lines.push(`${n.reportedName} · ${n.location} · 지분율 ${stake}${s?" · 보고 매출 "+won(s.salesWon)+" · 분기순손익 "+won(s.netIncomeWon):" · 요약 손익 미확인"}`);
    }
    if(Number.isSafeInteger(r.newNamesReportedNetIncomeSubtotalWon))lines.push(`새로 보이는 명칭 ${r.newNamesWithNetIncome}개 요약 순손익 단순 합계 ${won(r.newNamesReportedNetIncomeSubtotalWon)} · 적자 ${r.newNamesWithLoss}개 (연결 내부거래 및 기간 차이 미대조)`);
    for(const n of r.sameNameStakeChanges||[])lines.push(`${n.reportedName} 보고 지분율 ${pct(n.priorStakeBps)} → ${pct(n.currentStakeBps)}`);
    const d=r.directComparativeSubsidiaryResults;
    if([d?.matched,d?.mismatched,d?.unconfirmed].every(Number.isSafeInteger))lines.push(`공통 명칭의 전년 비교 매출·순손익: 직접 원문 일치 ${d.matched}개 · 불일치 ${d.mismatched}개 · 금액 미확인 ${d.unconfirmed}개`);
    lines.push("새 명칭·보고 손익 단순 합계는 회사의 유기적 성장률 또는 연결 순이익 기여액이 아님.");
    return lines;
  }

  function renderAcquisitionEvidence(target,r,state,roster) {
    const lines=[...acquisitionEvidenceLines(r,state),...scopeRosterLines(roster)];
    if(!lines.length)return;
    const group=el("details",null,"detail-group");
    group.append(el("summary","사업 인수와 기존 사업 성장 구분"));
    const list=el("ul",null,"detail-group-body");
    for(const line of lines)list.append(el("li",line));
    for(const receipt of new Set([r?.current?.receipt,roster?.current?.financial?.receipt,roster?.prior?.financial?.receipt])){
      if(!/^\d{14}$/.test(receipt||""))continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receipt}`,"연결 범위·사업결합 공시 원문");
      if(link){const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function profitBridgeLines(r) {
    if(r?.schema!==1||r.basis!=="reportedProfitBridge"||r.usedForValuation!==false||r.normalizedProfitVerified!==false||r.futureProfitVerified!==false||
      !/^\d{14}$/.test(r.current?.financial?.receipt||"")||!/^\d{4}-\d{2}-\d{2}$/.test(r.current?.financial?.periodEnd||""))return [];
    const scope=r.current.financial.scope,periods=r.periods;
    const status={directMatched:"전년 직접 원문 대조 일치",directPartial:"전년 직접 원문 일부 항목 미표기 · 확인된 금액 대조 일치",directMismatch:"전년 직접 원문과 손익 구성 불일치 · 증감 보류",currentReportComparativeOnly:"현재 보고서 전년 비교값 · 직접 원문 미확보"}[r.comparisonState];
    if(!status||!periods?.current||!periods.quarter)return [];
    const won=v=>Number.isSafeInteger(v)?(v!==0&&Math.abs(v)<1e6?`${v.toLocaleString("ko-KR")}원`:`${(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2,signDisplay:"exceptZero"})}억원`):"미확인";
    const rate=v=>Number.isSafeInteger(v)?`${(v/100).toFixed(2)}%`:"미확인";
    const lines=[`${r.current.financial.periodEnd} · ${scope==="CFS"?"연결":"별도"} · ${status} · ${r.currentOriginalRechecked?"당일 원문":"보관 원문"}`];
    const fieldNames={taxExpenseWon:"법인세비용",attributableNetWon:"지배주주 순이익",discontinuedNetWon:"중단영업 손익",netFinanceWon:"금융손익",otherNetWon:"기타손익",equityMethodNetWon:"지분법손익",operatingWon:"영업이익",pretaxWon:"세전이익",continuingNetWon:"계속영업 손익",totalNetWon:"순이익"};
    if(r.directUnprintedFields?.length)lines.push("직접 비교 미표기: "+[...new Set(r.directUnprintedFields.map(x=>fieldNames[x.field]||x.field))].join(" · ")+" (미표기 값은 0으로 간주하지 않음)");
    if(r.directMismatches?.length)lines.push("직접 원문 불일치: "+[...new Set(r.directMismatches.map(x=>fieldNames[x.field]||x.field))].join(" · "));
    for(const [name,key,prior] of [["누적","current","comparative"],["최근 3개월","quarter","priorQuarter"]]){
      const a=periods[key],b=r.comparisonState==="directMismatch"?null:periods[prior];
      if(![a.operatingWon,a.pretaxWon,a.totalNetWon,a.netFinanceWon,a.otherNetWon].every(Number.isSafeInteger))continue;
      const val=f=>`${Number.isSafeInteger(b?.[f])?won(b[f])+" → ":""}${won(a[f])}`;
      lines.push(`${name}: 영업이익 ${val("operatingWon")} · 세전이익 ${val("pretaxWon")} · 순이익 ${val("totalNetWon")}${Number.isSafeInteger(a.attributableNetWon)&&scope==="CFS"?" · 지배주주 순이익 "+val("attributableNetWon"):""}`);
      lines.push(`${name} 영업외: 금융손익 ${val("netFinanceWon")} · 기타손익 ${val("otherNetWon")} · 지분법 ${val("equityMethodNetWon")} · 법인세비용 ${Number.isSafeInteger(a.taxExpenseWon)?val("taxExpenseWon"):"원문 미표기"}${Number.isSafeInteger(a.reportedEffectiveTaxBps)?" (보고 유효세율 "+rate(a.reportedEffectiveTaxBps)+")":""}`);
      if(Number.isSafeInteger(a.discontinuedNetWon))lines.push(`${name} 계속영업 순이익 ${val("continuingNetWon")} · 중단영업 순이익 ${val("discontinuedNetWon")} (장래 반복 여부 미확정)`);
      if(Number.isSafeInteger(a.minorityNetWon))lines.push(`${name} 비지배지분 순손익 ${val("minorityNetWon")}`);
    }
    const names={financialAssetValuation:"금융상품 평가",reportedFairValueAssetSource:"당기손익-공정가치 금융자산 원천",dividends:"배당",foreignExchange:"외환·환산",derivatives:"파생상품",interestOrFunding:"이자·자금",financialAssetDisposal:"금융자산 처분",otherReportedFinance:"기타 금융"};
    const current=r.financeDetails?.current,previous=r.comparisonState==="directMismatch"?null:r.financeDetails?.comparative;
    if(current?.hedgeAttributionVerified===false&&current.netGroupsWon&&Number.isSafeInteger(current.statementFinanceWon)){
      lines.push("금융손익 주석 합계와 손익계산서 대조 (보고 세전 금액 · 주석 전년은 현재 공시 비교값)");
      for(const [k,v] of Object.entries(current.netGroupsWon).sort((a,b)=>Math.abs(b[1])-Math.abs(a[1]))){
        if(!names[k]||!Number.isSafeInteger(v))continue;
        const old=previous?.netGroupsWon?.[k];
        const q=r.financeDetails?.quarter?.netGroupsWon?.[k];
        lines.push(`${names[k]}: ${Number.isSafeInteger(old)?won(old)+" → ":""}${won(v)}${Number.isSafeInteger(q)?" · 최근 3개월 "+won(q):""}`);
      }
      if(Number.isSafeInteger(current.roundingResidualWon)&&current.roundingResidualWon)lines.push(`표시 단위 잔차 ${won(current.roundingResidualWon)}`);
    }
    lines.push("금융·기타 손익과 세금은 보고된 항목별 증감이며 반복성, 헤지의 대응 관계, 정상화 세후 주주이익 또는 적정 가격을 확정하지 않음.");
    return lines;
  }

  function renderProfitBridge(target,r) {
    const lines=profitBridgeLines(r);
    if(!lines.length)return;
    const group=el("details",null,"detail-group");
    group.append(el("summary","영업이익에서 순이익까지 · 실제 손익 구성"));
    const list=el("ul",null,"detail-group-body");
    for(const line of lines)list.append(el("li",line));
    for(const p of [r.current,r.prior]){
      const receipt=p?.financial?.receipt;
      if(!/^\d{14}$/.test(receipt||""))continue;
      const link=sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receipt}`,"손익계산서·금융손익 주석 원문");
      if(link){const item=el("li");item.append(link);list.append(item);}
    }
    group.append(list);target.append(group);
  }

  function businessFilingLines(t) {
    const d = t?.businessFilingEvidence, a = t?.growthFeasibility, lines = [];
    const amount = v => `${(v/1e8).toLocaleString("ko-KR", {maximumFractionDigits: 2})}억원`;
    const orderLabel = {estimatedDemandBacklog: "예상 물량 기반 추정 수주잔고 (확정 매출 아님)",
      reportedBacklogCommitmentUnverified: "보고 수주잔고 (납기·취소·매출 인식 미검증)",
      contractTermsNotDisclosed: "공급계약 체결 공시 · 금액·기간 비공개",
      contractReportedWithoutVerifiedAmount: "계약 관련 공시 · 금액 미확인", shortCycleOrdersReported: "단기·수시 발주형 영업 (수주잔고가 매출을 대신하지 않음)",
      backlogReportedNotApplicable: "회사가 수주잔고 항목 해당 없음으로 공시 (수요 0으로 해석하지 않음)", noVerifiedBacklogAmount: "검증된 수주잔고 금액 없음"};
    if (d?.state === "originalNotCollected") lines.push("사업 전망 공시 원문 수집 대기");
    else if (d?.state === "originalUnavailable") lines.push("사업 전망 공시 원문 확보 실패");
    else if (d?.usedForValuation === false && d.forecastRevenueVerified === false && /^[0-9]{14}$/.test(d.receipt || "")) {
      if (d.carriedForward === true && /^\d{4}-\d{2}-\d{2}$/.test(d.capturedOn || "")) lines.push(`사업 공시 근거 ${d.capturedOn} 확보 · 동일 접수번호 이전 기록 유지 (당일 원문 신규 확보 아님)`);
      const order = d.orders;
      if (order?.firmCommitmentVerified === false && order.recognizedFutureRevenueVerified === false && Object.hasOwn(orderLabel, order.state)) {
        lines.push(orderLabel[order.state] + (Number.isSafeInteger(order.estimateThroughYear) ? ` · ${order.estimateThroughYear}년까지의 추정` : ""));
        if (Array.isArray(order.reportedOrderLeadTimeWeeks) && order.reportedOrderLeadTimeWeeks.length === 2 && order.reportedOrderLeadTimeWeeks.every(positive))
          lines.push(`공시 주문 접수 시점 · 통상 납품·생산 전 ${order.reportedOrderLeadTimeWeeks.join("~")}주 (반복 주문·미래 매출은 미확인)`);
        for (const r of (Array.isArray(order.tables) ? order.tables : []).slice(0,4)) {
          if (r.basis === "reportedBacklogRollforward" && r.newFirmOrdersVerified === false && r.recognizedFutureRevenueVerified === false &&
              [r.reportedOpeningBacklogWon,r.reportedNetAdditionsWon,r.reportedDeliveryReductionWon,r.reportedBacklogWon].every(Number.isSafeInteger) &&
              r.reportedOpeningBacklogWon+r.reportedNetAdditionsWon-r.reportedDeliveryReductionWon === r.reportedBacklogWon) {
            lines.push(`수주 잔고 변동 · 기초 ${amount(r.reportedOpeningBacklogWon)} · 순증감 ${amount(r.reportedNetAdditionsWon)} · 납품 차감 ${amount(r.reportedDeliveryReductionWon)} · 기말 ${amount(r.reportedBacklogWon)} (계약 변경·환율 등 포함 가능)`);
          } else if ([r.reportedOrderTotalWon, r.reportedDeliveredWon, r.reportedBacklogWon].every(v => Number.isSafeInteger(v) && v >= 0) &&
              r.reportedOrderTotalWon-r.reportedDeliveredWon === r.reportedBacklogWon && r.recognizedFutureRevenueVerified === false) {
            lines.push(`공시 금액 · 수주총액 ${amount(r.reportedOrderTotalWon)} · 기납품 ${amount(r.reportedDeliveredWon)} · 잔고 ${amount(r.reportedBacklogWon)}`);
          }
        }
      }
      for (const c of (Array.isArray(d.capacity) ? d.capacity : []).slice(0,4)) {
        if (c.basis === "reportedProductionValue" && c.salesCapacityVerified === false && positive(c.capacity) && Number.isFinite(c.actual) && Number.isFinite(c.productionValueToCapacityPct)) {
          lines.push(`생산실적 금액 ${amount(c.actual)} / 생산능력 금액 ${amount(c.capacity)} · ${c.productionValueToCapacityPct}% (생산 금액 기준, 물리 가동률·매출 아님)`);
          continue;
        }
        if (c.salesCapacityVerified !== false || ![c.reportedUtilizationPct, c.capacity, c.actual].every(Number.isFinite) ||
            c.actual < 0 || c.capacity <= 0 || c.reportedUtilizationPct < 0 || (c.actual > c.capacity && c.aboveRatedCapacity !== true)) continue;
        const headroom = Number.isFinite(c.physicalHeadroomPct) ? ` · 기존 물리적 가동 여력 ${c.physicalHeadroomPct.toFixed(2)}%` : "";
        lines.push(`${c.label ? c.label+" · " : ""}공시 가동률 ${c.reportedUtilizationPct}%${headroom}${c.aboveRatedCapacity === true ? " · 명목 생산능력 초과" : c.noReportedIdleCapacity === true ? " · 보고 유휴능력 없음" : ""} (매출 여력과 별도)`);
      }
      for (const v of (Array.isArray(d.investmentPlans) ? d.investmentPlans : []).slice(0,2)) {
        if (v.completionVerified !== false || v.incrementalSalesVerified !== false || ![v.reportedTotalInvestmentWon,v.reportedInvestedWon,v.reportedRemainingInvestmentWon].every(Number.isSafeInteger) ||
            v.reportedTotalInvestmentWon-v.reportedInvestedWon !== v.reportedRemainingInvestmentWon) continue;
        lines.push(`공시 생산시설 투자 · 계획 ${amount(v.reportedTotalInvestmentWon)} · 집행 ${amount(v.reportedInvestedWon)} · 잔여 ${amount(v.reportedRemainingInvestmentWon)} (설비 가동·증가 매출 미확인)`);
        for (const p of (Array.isArray(v.projects) ? v.projects : []).slice(0,3)) if (typeof p.entity === "string" && typeof p.reportedInvestmentPeriod === "string")
          lines.push(`${p.entity} · 공시 투자 기간 ${p.reportedInvestmentPeriod}`);
      }
      const mix = d.salesMix;
      if (mix?.futureSalesVerified === false && positive(mix.reportedTotalSalesWon) && Array.isArray(mix.parts)) {
        for (const p of [...mix.parts].filter(p => typeof p.label === "string" && Number.isSafeInteger(p.reportedSalesWon) && Number.isFinite(p.sharePct)).sort((a,b)=>b.reportedSalesWon-a.reportedSalesWon).slice(0,4))
          lines.push(`보고서 매출 대조 · ${p.label} ${amount(p.reportedSalesWon)} (${p.sharePct}%)`);
      }
      const comparison = d.salesMixComparison;
      if (comparison?.futureSalesVerified === false && comparison.sameBusinessCompositionVerified === false && Array.isArray(comparison.parts)) {
        for (const p of [...comparison.parts].sort((a,b)=>Math.abs(b.changeWon)-Math.abs(a.changeWon)).slice(0,4))
          if (typeof p.label === "string" && Number.isSafeInteger(p.changeWon)) lines.push(`전년 동일 기간 ${p.label} 매출 증감 ${amount(p.changeWon)} (동일 사업 구성 미검증)`);
      }
    }
    if (a?.usedForValuation === false && a.forecastVerified === false && a.annualSalesCoverageVerified === false &&
        ["valuationBasisPending", "forwardRevenueEvidenceInsufficient"].includes(a.state)) {
      if (a.state === "forwardRevenueEvidenceInsufficient") {
        lines.push("요구 성장률 달성 가능성: 연도별 미래 매출 근거 미확인");
        for (const s of (Array.isArray(a.requiredGrowthScenarios) ? a.requiredGrowthScenarios : []).slice(0,2)) {
          if (!positive(s.multiple) || !Number.isSafeInteger(s.requiredAnnualSalesGrowthBps) || !Number.isSafeInteger(s.requiredTerminalSalesIncreaseWon)) continue;
          const observed = Number.isSafeInteger(s.observedYtdSalesGrowthBps) ? ` · 최근 누적 매출 증가 ${(s.observedYtdSalesGrowthBps/100).toFixed(1)}%` : " · 과거 비교값 미확인";
          lines.push(`종료 ${s.multiple}배 · 요구 연 매출 성장 ${(s.requiredAnnualSalesGrowthBps/100).toFixed(1)}%${observed} · 추가 종료 매출 ${amount(s.requiredTerminalSalesIncreaseWon)} (과거 실적은 전망 아님)`);
          const mix = s.unchangedMixRequirement;
          if (mix?.futureMixVerified === false && typeof mix.label === "string" && positive(mix.requiredTerminalPrimarySalesWon))
            lines.push(`현재 사업 비중 유지 가정 · ${mix.label}의 종료 연간 매출 ${amount(mix.requiredTerminalPrimarySalesWon)} 필요 (기업 전망치 아님)`);
        }
      }
      for (const item of (isTextArray(a.nextEvidence) ? a.nextEvidence : []).slice(0,3)) lines.push(`확인: ${item}`);
    }
    return lines;
  }

  function renderBusinessFiling(detail, t) {
    const lines = businessFilingLines(t), d = t?.businessFilingEvidence;
    if (!lines.length) return;
    const block = el("details", null, "detail-group");
    block.append(el("summary", "사업 전망 및 요구 성장률의 달성 근거"));
    const body = el("div", null, "detail-group-body");
    for (const line of lines) body.append(el("p", line));
    if (/^[0-9]{14}$/.test(d?.receipt || "")) {
      const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${d.receipt}`, "사업의 내용 원문");
      if (link) body.append(link);
    }
    for (const n of (Array.isArray(d?.recentBusinessNotices) ? d.recentBusinessNotices : []).slice(-3)) {
      if (!/^[0-9]{14}$/.test(n.receipt || "") || typeof n.title !== "string") continue;
      const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${n.receipt}`, n.title);
      if (link) { const p = el("p", "추가 원문 확인 · "); p.append(link); body.append(p); }
    }
    for (const q of (Array.isArray(d?.orders?.qualifiers) ? d.orders.qualifiers : []).slice(0,2)) {
      if (typeof q.text === "string" && Number.isSafeInteger(q.block)) body.append(el("p", `원문 ${q.block}번째 블록 · ${q.text}`));
    }
    for (const q of (Array.isArray(d?.capacityQualifiers) ? d.capacityQualifiers : []).slice(0,2)) {
      if (typeof q.text === "string" && Number.isSafeInteger(q.block)) body.append(el("p", `원문 ${q.block}번째 블록 · ${q.text}`));
    }
    block.append(body); detail.append(block);
  }

  function renderThesis(detail, t, hasScenarios = false) {
    if (!t) return;
    detail.append(el("p", "성장 가설 검토", "review-strong"));
    if (t.evidenceStatus === "observed") {
      detail.append(el("p", t.businessEvidence), el("p", `판단을 바꿀 신호: ${t.counterpoint}`),
        el("p", `다음 확인: ${t.nextCheck}`));
      const source = sourceLink(t.source, t.section);
      if (source) detail.append(source);
      if (t.filingChecks?.length) {
        detail.append(el("p", "공시에서 추가 확인", "review-strong"));
        for (const check of t.filingChecks) detail.append(el("p", check));
      }
    } else {
      detail.append(el("p", t.evidenceStatus === "notCurrent" ? "최신 공시에서 성장 근거 재확인 필요" : "성장이 반복되는지 확인할 사업 근거 미확보"));
    }
    if (t.reportedTrend) {
      const f = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 1, signDisplay: "exceptZero" });
      detail.append(el("p", `전년 동기 대비 매출 ${f.format(t.reportedTrend.salesGrowthPct)}% · 영업이익률 ${f.format(t.reportedTrend.operatingMarginChangePp)}%p`));
    }
    for (const line of businessGrowthLines(t)) detail.append(el("p", line));
    renderProfitBridge(detail,t.profitBridge);
    renderShareholderGrowth(detail,t.shareholderGrowth);
    renderOperatingCashDrivers(detail,t.operatingCashDrivers);
    renderAssetEfficiency(detail,t.assetEfficiency,t.assetEfficiencyStatus);
    renderCustomerExposure(detail,t.customerExposure,t.customerExposureStatus);
    renderSegmentProfit(detail,t.segmentProfit,t.segmentProfitStatus);
    renderResearchInvestment(detail,t.researchInvestment,t.researchInvestmentStatus);
    renderAcquisitionEvidence(detail,t.acquisitionEvidence,t.acquisitionEvidenceStatus,t.scopeRoster);
    renderFundamentalHistory(detail,t.fundamentalHistory,t.annualCashHistory);
    renderBusinessFiling(detail, t);
    const line = momentumEvidenceLine(t.quarterMomentum);
    if (line) {
      const p = el("p", line.text);
      const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${line.receipt}`, "공시 원문");
      if (link) p.append(document.createTextNode(" · "), link);
      detail.append(p);
    }
    const history = ownMultipleHistoryLine(t.ownMultipleHistory);
    if (history) detail.append(el("p", history));
    renderIssuerSectorEvidence(detail, t.valuationAssumptionSupport);
    const p = t.priceRequirement;
    if (hasScenarios) return;
    if (p) {
      detail.append(el("p", `현재 종가가 요구하는 실적: ${p.years}년 뒤 주당 기준이익 ${price(p.terminalEpsWon)} · 연 ${(p.annualGrowthBps/100).toFixed(1)}% 성장`),
        el("p", `종료 이익배수 ${p.multiple}배 · 요구 수익률 연 ${p.returnBps/100}% 가정 (시장 전망치 아님)`));
    } else {
      detail.append(el("p", "현재 가격이 요구하는 실적: 검증된 가치 산정 근거 부족"));
    }
  }

  function verifiedCashNotes(x,f){
    const allowed=["tangibleSpendWon","intangibleSpendWon","leaseSpendWon"], totals=new Map();
    if(!x || x.executionEnabled!==false || x.independentApproval!==false || x.periodEnd!==f.periodEnd ||
       x.scope!==f.scope || !x.periods || !x.supplements)return null;
    for (const p of ["annual","prior","recent"]){
      const rc=f.receipts[p], year=Number(f.periodEnd.slice(0,4))-1;
      const end=p==="annual"?year+"-12-31":p==="prior"?year+f.periodEnd.slice(4):f.periodEnd;
      if(rc!==x.receipts?.[p] || !/^\d{14}$/.test(rc)) return null;
      for(const part of ["cash","notes"]){
        if(x.method==="zero" && p==="annual" && part==="notes")continue;
        const a=x.documents?.[p+":"+part];
        if(!a || a.receipt!==rc || a.periodEnd!==end || !/^[a-f0-9]{64}$/.test(a.sha256) ||
           a.source!=="https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+rc ||
           !Array.isArray(a.versions) || a.versions[0]!==rc || new Set(a.versions).size!==a.versions.length ||
           a.versions.some(v=>!/^\d{14}$/.test(v)||v>rc) || a.corrected!==(a.versions.length>1))return null;
      }
    }
    const n=Number.isSafeInteger, first=x.periods.prior, compare=x.periods.comparison;
    if(!first || !compare || first.sectionWon!==compare.sectionWon || !n(first.sectionWon))return null;
    const pairs={prior:"prior",comparison:"prior",annual:"annual",recent:"recent"};
    if(x.method==="lease"){
      for(const [p,term]of Object.entries(pairs)){
        const v=x.periods[p];
        if(!v || v.method!=="financingLease" || !n(v.won)||v.won<=0||!n(v.noteThousand) ||
           !n(v.roundingDifferenceWon)||Math.abs(v.roundingDifferenceWon)>500 ||
           v.won!==v.noteThousand*1000+v.roundingDifferenceWon ||
           !/^금융리스부채의(지급|상환|원금지급)$/.test(v.cashRow) && !/^리스부채의(지급|상환|원금지급)$/.test(v.cashRow))return null;
        if(p==="comparison" && first.won!==v.won)return null;
        totals.set(term+":leaseSpendWon",v.won);
      }
    }else if(x.method==="components"){
      for(const [p,term] of Object.entries(pairs)){
        const v=x.periods[p];
        if(!v || !v.components || !n(v.sectionWon) || ![v.grossPpeWon,v.rightOfUseWon,v.payablesMovementWon,
          v.paymentDifferenceWon,v.intangibleNoteWon].every(n))return null;
        for(const k of allowed.slice(0,2)){
          const amt=v.spendWon?.[k], components=Object.entries(v.components[k] || {}).filter(([,z])=>z!=null);
          if(!n(amt)||amt<0||!components.length||!components.every(([,z])=>n(z)&&z>=0)||
             components.reduce((sum,[,z])=>sum+z,0)!==amt || p==="comparison" && first.spendWon?.[k]!==amt)return null;
          if(p==="comparison" && JSON.stringify(components.sort())!==JSON.stringify(Object.entries(first.components?.[k]||{}).filter(([,z])=>z!=null).sort()))return null;
          totals.set(term+":"+k,amt);
        }
        if(v.grossPpeWon-v.rightOfUseWon+v.paymentDifferenceWon!==v.spendWon.tangibleSpendWon ||
           Math.abs(v.paymentDifferenceWon)!==Math.abs(v.payablesMovementWon) ||
           v.intangibleNoteWon!==v.spendWon.intangibleSpendWon)return null;
      }
    }else if(x.method==="zero"){
      if(x.periods.annual?.method!=="explicitAnnualZero" || x.periods.annual.won!==0) return null;
      for(const v of [first,compare]){
        if (v.method!=="zeroResidual" || v.won!==0 ||
            ![v.assetOpeningThousand,v.assetEndingThousand,v.movementThousand].every(n) ||
            v.assetOpeningThousand+v.movementThousand!==v.assetEndingThousand ||
            v.assetOpeningThousand!==first.assetOpeningThousand || v.assetEndingThousand!==first.assetEndingThousand)return null;
      }
      totals.set("prior:intangibleSpendWon",0);
    }else return null;
    const completed={};
    for(const [p,entries] of Object.entries(x.supplements)){
      if(!["annual","recent","prior","directPrior"].includes(p))return null;
      for(const [k,v] of Object.entries(entries)){
        if(!allowed.includes(k)||!n(v)||v<0 || f.periods?.[p]?.[k]!=null ||
           totals.get((p==="directPrior"?"prior":p)+":"+k)!==v)return null;
      }
    }
    for(const p of ["annual","recent","prior","directPrior"]){
      completed[p]={...f.periods?.[p],...x.supplements[p]};
      for(const k of allowed){
        const v=totals.get((p==="directPrior"?"prior":p)+":"+k);
        if(v!==undefined && v!==completed[p][k])return null;
      }
    }
    return completed;
  }

  function missingFilingLinks(info) {
    const missing=info?.missingOriginalReceipts, events=info?.automaticReview?.unresolvedEvents;
    if(!Array.isArray(missing) || !Array.isArray(events))return [];
    const result=[];
    for(const id of new Set(missing)){
      if(typeof id!=="string"||!/^\d{14}$/.test(id)||info.originalReceipts?.includes(id))continue;
      const source="https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+id;
      const hits=events.filter(x=>x?.receipt===id&&x.source===source);
      if(hits.length!==1||typeof hits[0].title!=="string"||!hits[0].title.trim())continue;
      const attempts=info.originalDiagnostics?.[id]?.sourceAttempts;
      const absent=Array.isArray(attempts)&&["ko","en"].every(lang=>attempts.some(x=>
        x?.endpoint===lang&&x.issue==="originalDocumentApiRejected"&&x.dartStatus==="014"));
      result.push({source,label:hits[0].title.trim().slice(0,100)+" · "+id,
        reason:absent?"국문·영문 API 모두 원문 파일 미제공(014). 원문 대조 보류.":"공시 원문 확보 전까지 보류."});
    }
    return result;
  }

  function profitNoteLines(feed,book,code,row) {
    const f=row?.accountingFacts, refs=f?.receipts;
    if(row?.status!=="held" || !refs || !feed?.asOf || feed.asOf!==f.observedOn ||
       !["CFS","OFS"].includes(f.scope) || book?.usedForValuation!==false || book.executionEnabled!==false)return [];
    const rec=book.records?.[code+":"+f.scope+":"+refs.recent], note=rec?.profitNoteCheck;
    if(!note || note.usedForValuation!==false || note.executionEnabled!==false || note.asOf!==feed.asOf ||
       rec.code!==code || rec.recentReceipt!==refs.recent || rec.usedForValuation!==false ||
       rec.periodEnd!==f.periodEnd || note.code!==code || note.periodEnd!==f.periodEnd || note.scope!==f.scope ||
       !["annual","recent","prior"].every(k=>/^\d{14}$/.test(refs[k]) && refs[k]===note.receipts?.[k])) return [];
    const sections=Object.keys(note.documents||{});
    if(!["recent","prior","notes"].every(k=>sections.includes(k)))return [];
    if(sections.length>5 || sections.some(k=>!Array.isArray(note.documents[k]?.versions)))return [];
    for (const k of sections) {
      if(!["recent","prior","notes","recentEquity","priorEquity"].includes(k))return [];
      const doc=note.documents?.[k], id=refs[k.startsWith("prior")?"prior":"recent"];
      if(doc?.versions?.[0]!==id || doc.corrected!==(doc.versions.length>1) ||
         new Set(doc.versions).size!==doc.versions.length || doc.versions.some(r=>!/^\d{14}$/.test(r)||r>id) || !/^[a-f0-9]{64}$/.test(doc.sha256) ||
          typeof doc.link!=="string" || !doc.link.startsWith("https://dart.fss.or.kr/report/viewer.do?rcpNo="+id+"&"))return [];
      if(k!=="prior" && k!=="recent" && (doc.link.split("&eleId=")[0]!==note.documents[k.startsWith("prior")?"prior":"recent"].link?.split("&eleId=")[0] ||
         doc.link===note.documents[k.startsWith("prior")?"prior":"recent"].link))return [];
    }
    const {current:a,comparative:b,quarter:q,priorQuarter:p}=note.amounts||{};
    const int=Number.isSafeInteger, pos=x=>int(x)&&x>0;
    const missing=[];
    for(const k of ["salesWon","operatingWon","ownerWon","pretaxWon"]){
      if(![a,b].every(t=>int(t?.[k])) || (k!=="ownerWon" && ![q,p].every(t=>int(t?.[k]))))return [];
      for(const period of ["recent","prior","directPrior"]){
        const v=f.periods?.[period]?.[k];
        if(k==="ownerWon" && v==null)missing.push(period);
        else if(v!==(period==="recent"?a:b)[k])return [];
      }
    }
    if(JSON.stringify(missing)!==JSON.stringify(note.statementOwnerOnly||[]))return [];
    const n=v=>v.toLocaleString("ko-KR"), amt=v=>(v/1e8).toLocaleString("ko-KR",{maximumFractionDigits:2})+"억 원";
    const pair=(x,y)=>amt(x)+" → "+amt(y);
    const lines=[f.periodEnd+" "+(f.scope==="CFS"?"연결":"별도")+" · 전년 동기 → 당기 누적 영업이익 "+pair(b.operatingWon,a.operatingWon)+
      " · 최근 3개월만 비교하면 "+pair(p.operatingWon,q.operatingWon)+"."];
    const pct=x=>x.toLocaleString("ko-KR",{maximumFractionDigits:1})+"%";
    if([a,b,q,p].every(x=>pos(x.salesWon))){
      const margin=x=>pct(100*x.operatingWon/x.salesWon);
      lines.push("영업이익률 · 누적 "+margin(b)+" → "+margin(a)+" · 최근 3개월 "+margin(p)+" → "+margin(q)+".");
    }
    const {recent,prior,directPrior}=f.periods;
    if(int(prior.cfoWon) && prior.cfoWon===directPrior.cfoWon && int(recent.cfoWon) &&
       f.directPriorMatchedFields?.includes("cfoWon")){
      lines.push("누적 영업현금 "+pair(prior.cfoWon,recent.cfoWon)+
        (a.operatingWon>0 && recent.cfoWon<0?" · 영업 흑자지만 현금이 유출됐습니다. 매출채권·재고 회수 확인이 필요합니다.":"."));
    }
    const improving=a.operatingWon>b.operatingWon && q.operatingWon>p.operatingWon && q.operatingWon>0 && a.operatingWon>0;
    const checks=[];
    if(note.scopeAddition===true)checks.push("연결 범위 변경");
    if(a.operatingWon>0 && int(recent.cfoWon) && recent.cfoWon<0 && prior.cfoWon===directPrior.cfoWon &&
       f.directPriorMatchedFields?.includes("cfoWon"))checks.push("영업현금 유출");
    if(Object.keys(note.gains||{}).length)checks.push("평가·인수 이익 확인");
    if(note.incomeEvents?.previousSaleWon>note.incomeEvents?.saleWon)checks.push("전년 처분이익 감소");
    if(note.incomeEvents?.derivativeWon)checks.push("파생상품평가이익 포함");
    if(note.eps?.basicWon>note.eps?.dilutedWon)checks.push("기본 EPS보다 낮은 희석 EPS");
    if(note.options?.unexercised>0)checks.push("미행사 선택권 잔존");
    lines.unshift((improving?"누적·최근 3개월 모두 영업이익 개선":"누적·최근 3개월 동반 개선 미확인")+
      (checks.length?" · "+checks.join(" · "):"")+" · 장기 지속성은 미확정");
    if(missing.length)lines.push("수집표의 지배주주 순이익 빈칸은 "+
      (sections.some(k=>k.endsWith("Equity"))?"손익계산서와 자본변동표":"당기·전년 손익계산서")+
      "로 대조했습니다. 누적 지배주주 순이익 "+pair(b.ownerWon,a.ownerWon)+". 검토 가격에는 쓰지 않습니다.");
    if(note.documents.prior.corrected===true)lines.push("전년 동기는 최초 공시가 아닌 정정 보고서와 대조했습니다.");
    const ev=note.incomeEvents||{};
    if(pos(ev.previousSaleWon) && int(ev.saleWon))
      lines.push("관계기업투자처분이익 "+pair(ev.previousSaleWon,ev.saleWon)+" · 이 항목만 제외한 누적 세전이익 "+
        pair(b.pretaxWon-ev.previousSaleWon,a.pretaxWon-ev.saleWon)+". 세후 정상 이익은 아닙니다.");
    if(pos(ev.derivativeWon))lines.push("금융수익 중 파생상품평가이익 "+amt(ev.derivativeWon)+
      " · 희석 주당이익 계산에서 조정하는 금액과 구분합니다.");
    const tax=a.pretaxWon-a.ownerWon, prev=b.pretaxWon-b.ownerWon;
    if(f.scope==="OFS" && a.pretaxWon>0 && b.pretaxWon>0)
      lines.push("세전이익과 순이익 차이 "+pair(prev,tax)+" · 순이익 "+pair(b.ownerWon,a.ownerWon)+".");
    if(note.scopeAddition===true && f.scope==="CFS")lines.push("종속기업이 편입돼 기존 사업만의 성장률은 분리 확인이 필요합니다.");
    for(const [k,v] of Object.entries(note.gains||{})){
      if(!["염가매수차익","파생상품평가이익","파생상품자산평가이익"].includes(k) || !pos(v?.amountWon) || !pos(v.table))return [];
      lines.push(k+" "+amt(v.amountWon)+"만 뺄 경우 누적 세전이익 "+pair(a.pretaxWon,a.pretaxWon-v.amountWon)+
        ". 세금과 지분 귀속을 반영한 정상 이익은 아닙니다.");
    }
    if([a,b,q,p].every(t=>pos(t.salesWon)) && (q.operatingWon*p.salesWon<p.operatingWon*q.salesWon) &&
       a.operatingWon>b.operatingWon)
      lines.push("누적 영업이익은 증가했지만 최근 3개월 영업이익률은 전년 동기보다 낮습니다.");
    const {eps,weights,options,debt}=note;
    if(note.incomeStatementPeriods?.length)
      lines.push("손익계산서와 포괄손익계산서가 나뉘어 있어 연결손익계산서의 순이익을 사용했습니다.");
    if(eps && int(eps.basicWon) && int(eps.dilutedWon) && eps.basicWon>=eps.dilutedWon){
      lines.push("누적 기본 EPS "+n(eps.basicWon)+"원 · 희석 EPS "+n(eps.dilutedWon)+"원"+
        (eps.duplicateCaption?" · 본문에 같은 항목명이 반복돼 주석으로 두 값을 재계산했습니다.":""));
      if(weights){
        const {basic:x,diluted:y}=weights;
        const ok=(t,v)=>pos(t?.shares) && int(t.numeratorWon) && Math.abs(t.numeratorWon-v*t.shares)*2<=t.shares+1000;
        if(!ok(x,eps.basicWon)||!ok(y,eps.dilutedWon)||x.shares>y.shares||Math.abs(x.numeratorWon-a.ownerWon)>500)return [];
        if(y.unitWon && (![x,y].every(t=>[1,1000].includes(t.unitWon) && pos(t.table)) ||
           Math.abs(x.numeratorWon-a.ownerWon)*2>x.unitWon ||
           (y.sameByNote && (!["noPotential","noEffect"].includes(y.sameByNote) || eps.basicWon!==eps.dilutedWon ||
               x.shares!==y.shares || x.numeratorWon!==y.numeratorWon)) ||
           (y.derivativeAdjustmentWon!=null && (!int(y.interestWon)||!int(y.derivativeAdjustmentWon)||
              x.numeratorWon+y.derivativeAdjustmentWon+y.interestWon!==y.numeratorWon ||
              !pos(note.incomeEvents?.derivativeWon) || note.incomeEvents.derivativeWon < -y.derivativeAdjustmentWon ||
              !pos(y.optionShares)||!pos(y.convertibleShares)||x.shares+y.optionShares+y.convertibleShares!==y.shares)) ||
           (y.afterTaxInterestWon!=null && (!pos(y.afterTaxInterestWon)||x.numeratorWon+y.afterTaxInterestWon!==y.numeratorWon)) ||
           (y.optionShares!=null && y.convertibleShares==null && (!int(y.optionShares)||y.optionShares<0 ||
              x.shares+y.optionShares!==y.shares))))return [];
        lines.push("가중평균 주식 수 "+n(x.shares)+"주 → "+n(y.shares)+"주. 현재 발행주식 수와는 다릅니다.");
        if(y.sameByNote==="noPotential")lines.push("당분기 희석성 잠재보통주가 없다는 주석을 확인했습니다. 이후 발행 여부는 별도입니다.");
        if(y.sameByNote==="noEffect")lines.push("주식선택권은 있으나 당기에는 희석 효과가 없었습니다. 향후 행사 가능성은 남습니다.");
        if(pos(y.optionShares))lines.push("희석 계산에 포함된 선택권 효과 "+n(y.optionShares)+"주"+
          (pos(y.convertibleShares)?" · 전환가능상품 "+n(y.convertibleShares)+"주":"")+".");
        if(pos(y.afterTaxInterestWon) && x.numeratorWon+y.afterTaxInterestWon===y.numeratorWon)
          lines.push("전환사채·신주인수권부사채의 세후 이자 "+amt(y.afterTaxInterestWon)+"을 더해 희석 EPS를 검산했습니다.");
        if(int(y.derivativeAdjustmentWon) && y.derivativeAdjustmentWon<0 && int(y.interestWon) &&
           x.numeratorWon+y.derivativeAdjustmentWon+y.interestWon===y.numeratorWon && ev.derivativeWon>=-y.derivativeAdjustmentWon)
          lines.push("희석 EPS 계산에서 이자 "+amt(y.interestWon)+"을 더하고 평가이익 "+amt(-y.derivativeAdjustmentWon)+
            "을 뺐습니다. 파생상품평가이익 전액을 중복 차감하지 않습니다.");
        if(int(y.derivativeAdjustmentWon) && int(y.interestWon) && !y.unitWon && y.derivativeAdjustmentWon<0 && y.interestWon>=0 &&
           x.numeratorWon+y.derivativeAdjustmentWon+y.interestWon===y.numeratorWon)
          lines.push("희석 EPS 분자: "+amt(x.numeratorWon)+" + 이자 "+amt(y.interestWon)+" − 평가이익 조정 "+
            amt(-y.derivativeAdjustmentWon)+" = "+amt(y.numeratorWon)+". 세전 평가이익을 다시 빼지 않습니다.");
      }
    }
    const pending=[];
    const interim=note.interimTie, year=note.annualTie;
    const yr=Number(f.periodEnd.slice(0,4))-1;
    function filing(source,end,keys){
      const no=source?.receipt;
      if(!/^\d{14}$/.test(no)||source?.end!==end||no>=refs.recent||
          no.slice(0,8)<end.replaceAll("-","")||no.slice(0,8)>feed.asOf.replaceAll("-",""))return false;
      const ids=keys.map(k=>{
        const v=source[k];
        if(v?.versions?.[0]!==no || !Array.isArray(v.versions) || v.corrected!==(v.versions.length>1) ||
           v.versions.some(r=>!/^\d{14}$/.test(r)||r>no) || !/^[a-f0-9]{64}$/.test(v.sha256) ||
           typeof v.link!=="string" || !v.link.startsWith("https://dart.fss.or.kr/report/viewer.do?rcpNo="+no+"&"))return null;
        return v.link.split("&eleId=")[0];
      });
      return !!ids[0] && ids.every(id=>id===ids[0]) && new Set(keys.map(k=>source[k].link)).size===keys.length;
    }
    const tie=note.epsTie;
    if(tie){
      const {current:t,annual,half,status}=tie;
      const basis=tie.halfMissing?"halfPending":status==="matched"?undefined:status;
      if(note.epsBasis!==basis)return [];
      if(!eps || weights || note.cumulativeEPS || tie.usedForValuation!==false || tie.executionEnabled!==false ||
         tie.receipt!==refs.recent || tie.end!==f.periodEnd || tie.scope!==f.scope || !tie.end.endsWith("-09-30"))return [];
      const fits=(p,s,v)=>int(p)&&pos(s)&&int(v)&&2*Math.abs(p-s*v)<s;
      function valid(x){
        if(!pos(x?.baseTable)||!pos(x.adjustmentTable)||x.baseTable===x.adjustmentTable ||
           ![x.basicWon,x.dilutedWon,x.profitWon,x.basicShares,x.dilutedShares].every(pos) ||
           !int(x.addedShares)||x.addedShares<0||!int(x.adjustmentWon)||
           x.basicShares+x.addedShares!==x.dilutedShares||x.basicWon<x.dilutedWon||
           !fits(x.profitWon,x.basicShares,x.basicWon)||!fits(x.profitWon+x.adjustmentWon,x.dilutedShares,x.dilutedWon))return false;
        if(x.method==="bond")return x.addedShares>0&&x.adjustmentWon>0;
        if(x.method==="options")return !x.adjustmentWon;
        if(x.method==="owner")return !x.addedShares;
        return ["noSecurities","noPotential"].includes(x.method)&&!x.adjustmentWon&&!x.addedShares;
      }
      if(status==="annualOnly"){
        const y=annual?.calculation;
        if(t||half||!filing(annual,yr+"-12-31",["income","notes"])||annual.receipt!==refs.annual||
           ![y?.profitWon,y?.basicShares,y?.basicWon,y?.opening,y?.closing,y?.movement,y?.baseTable].every(pos)||
           y.basicWon!==y.dilutedWon || !fits(y.profitWon,y.basicShares,y.basicWon) ||
           !["cancelled","issued"].includes(y.method) ||
           (y.method==="cancelled"?y.opening-y.movement!==y.closing||y.closing!==y.basicShares:
             y.opening+y.movement!==y.closing))return [];
        lines.push(yr+"년 사업보고서 · "+n(y.profitWon)+"원 ÷ "+n(y.basicShares)+"주 = "+n(y.basicWon)+
          "원. 당시 희석 효과가 없다는 주석과 일치합니다. 올해 누적 희석 EPS는 별도 보류입니다.");
        lines.push("올해 발행주식 "+n(y.opening)+"주 → "+n(y.closing)+"주 · "+
          (y.method==="cancelled"?"자기주식 소각 ":"전환권 행사로 발행 ")+n(y.movement)+"주. 기말 수량은 기간 평균이 아닙니다.");
        pending.push(y.method==="cancelled"?"당기 가중평균 주식 수와 선택권의 희석 효과":"전환일·자기주식 처분일별 가중치와 전환 전 이자");
      }else{
        if(annual||!valid(t)||t.profitWon!==a.ownerWon||t.basicWon!==eps.basicWon||t.dilutedWon!==eps.dilutedWon)return [];
        if(half){
          const h=half.calculation;
          if(tie.halfMissing||!filing(half,(yr+1)+"-06-30",["income","notes"])||!valid(h)||h.method!==t.method||
             h.conflictingProfitWon!=null||(h.method==="owner"&&h.adjustmentWon)||
             (int(q.ownerWon)&&h.profitWon+q.ownerWon!==t.profitWon))return [];
          const diff=int(q.ownerWon)?" · 반기 이익 + 3분기 단독 이익 = 9개월 누적 이익":"";
          lines.push("반기보고서 대조 · 상반기 희석 EPS "+n(h.dilutedWon)+"원 검산 일치"+diff+".");
        }else if(tie.halfMissing===true)pending.push("반기 손익과 주당이익 주석 재대조");
        else return [];
        const conflict=t.conflictingProfitWon!=null, adjustment=t.method==="owner"&&t.adjustmentWon!==0;
        if((t.noteQuarterWon!=null)!==conflict || (half && t.method==="options" && !int(q.ownerWon)))return [];
        if(status!==(conflict?"basicConflict":adjustment?"adjustmentUnknown":"matched"))return [];
        if(conflict){
          if(t.method!=="options"||t.quarterWon!==q.ownerWon||!int(t.noteQuarterWon)||t.conflictingProfitWon>=0||
             !fits(t.conflictingProfitWon,t.basicShares,t.conflictingBasicWon)||t.conflictingBasicWon>=0||
             t.noteQuarterWon-t.quarterWon!==t.conflictingProfitWon-t.profitWon)return [];
          lines.push("기본 EPS 주석 불일치 · 누적 "+n(t.conflictingProfitWon)+"원("+n(t.conflictingBasicWon)+
            "원/주), 손익계산서 "+n(t.profitWon)+"원("+n(t.basicWon)+"원/주). 3개월과 누적의 차이가 각각 "+
            n(Math.abs(t.conflictingProfitWon-t.profitWon))+"원으로 같습니다. 원문은 유지했습니다.");
          pending.push("기본 주당이익 주석 정정 또는 회사 설명");
        }
        if(adjustment){
          lines.push("희석 이익 "+n(t.profitWon+t.adjustmentWon)+"원과 기본 이익 "+n(t.profitWon)+
            "원의 차이 "+n(t.adjustmentWon)+"원. 같은 EPS로 반올림되지만 조정 사유는 미확인입니다.");
          pending.push("희석 이익 조정액의 세부 내역");
        }
        const how={noPotential:"잠재적 보통주 미발행",noSecurities:"희석증권 없음",bond:"전환사채 세후 이자 "+
          n(t.adjustmentWon)+"원 가산 · 전환 가정 "+n(t.addedShares)+"주",owner:"선택권 추가 주식 0주",
          options:"선택권 반영 "+n(t.addedShares)+"주"};
        lines.push((status==="matched"?"누적 희석 EPS 검산 일치":"누적 희석 EPS 산술 일치 · 해석 보류")+" · "+
          n(t.profitWon+t.adjustmentWon)+"원 ÷ "+n(t.dilutedShares)+"주 = "+n(t.dilutedWon)+"원(반올림). "+how[t.method]+".");
        if(t.method==="bond")pending.push("전환가 조정 및 추가 상장");
        if(t.method==="options"||t.method==="owner")pending.push("선택권 행사와 소멸 내역");
      }
    }
    if(year || interim){
      if(f.scope!=="CFS" || !f.periodEnd.endsWith("-09-30") || weights || !eps ||
         (!note.cumulativeEPS && !note.priorQuarterHold))return [];
      if(year){
        const yrEps=year.annualEPS;
        if(!filing(year,yr+"-12-31",["income","notes"]) || year.receipt!==refs.annual ||
           year.executionEnabled!==false || year.usedForValuation!==false || year.carriedForward!==false ||
           ![yrEps?.ownerWon,yrEps?.basicShares,yrEps?.dilutedShares,yrEps?.basicWon,yrEps?.dilutedWon].every(pos) ||
           !int(yrEps.effectShares) || yrEps.effectShares<0 || yrEps.basicShares+yrEps.effectShares!==yrEps.dilutedShares ||
           yrEps.basicWon<yrEps.dilutedWon ||
           Math.abs(yrEps.ownerWon-yrEps.basicShares*yrEps.basicWon)*2>yrEps.basicShares ||
           Math.abs(yrEps.ownerWon-yrEps.dilutedShares*yrEps.dilutedWon)*2>yrEps.dilutedShares)return [];
        lines.push(yr+"년 연간 희석 EPS 검산 일치 · "+n(yrEps.ownerWon)+"원 ÷ ("+n(yrEps.basicShares)+"주 + "+
          n(yrEps.effectShares)+"주) = "+n(yrEps.dilutedWon)+"원(반올림). 이 주식 수는 당기 누적에 적용하지 않았습니다.");
        if(note.cumulativeEPS && (!pos(year.priorAward?.awarded) || year.priorAward.awarded!==yrEps.effectShares ||
           !pos(year.priorAward.treasury) || year.priorAward.treasury+yrEps.basicShares!==note.cumulativeEPS.current?.issued))return [];
        if(note.shareRoll && year.restatedForBonus!==true)return [];
        if(year.restatedForBonus){
          const v=year.priorClosingBasis;
          if(!note.shareRoll||!pos(v?.treasury)||v.periodEndOutstanding+v.treasury!==note.shareRoll.opening||
             v.periodEndOutstanding+note.shareRoll.bonus!==year.annualEndOnNewBasis)return [];
          lines.push("전년 사업보고서는 무상증자를 반영해 주당이익을 재계산했습니다. 주식 수 기준이 바뀌어도 순이익 귀속액 차이는 남습니다.");
        }
      }
      if(interim && (note.priorQuarterHold ? !interim.bridge : !interim.awards))return [];
      if(interim && (interim.usedForValuation!==false || interim.executionEnabled!==false ||
          interim.currentDilutedRecomputed!==false ||
          !filing(interim.half,(yr+1)+"-06-30",note.priorQuarterHold?["income"]:["income","notes"])))return [];
      if(interim?.awards){
        const x=interim.awards;
        if(!note.cumulativeEPS || x.zeroDilutionAssumed!==false ||
           ![x.half?.treasury,x.half?.awarded,x.quarter?.treasury,x.decrease,x.halfBasicShares,x.halfOwnerWon].every(pos) ||
           x.quarter.awarded!==0 || x.half.treasury-x.quarter.treasury!==x.decrease || x.decrease!==x.half.awarded ||
           x.halfBasicWon!==x.halfDilutedWon || !pos(x.halfBasicWon) ||
           Math.abs(x.halfOwnerWon-x.halfBasicWon*x.halfBasicShares)*2>x.halfBasicShares)return [];
        lines.push("반기 주석의 양도제한주식 "+n(x.half.awarded)+"주와 자기주식 감소분("+n(x.half.treasury)+"주 → "+
          n(x.quarter.treasury)+"주)이 일치합니다. 이 변동만으로 희석 효과를 0으로 보지 않습니다.");
      }
    }
    if(note.unverified?.annualTie || note.unverified?.interimTie)
      pending.push("정정 이력과 동일 기간의 반기·사업보고서 대조 재시도");
    if(note.cumulativeEPS){
      const proof=note.cumulativeEPS;
      if(weights || note.epsBasis!=="basicRecomputed" || proof.dilutedDenominatorVerified!==false ||
         eps?.basicWon!==eps?.dilutedWon || !note.incomeStatementPeriods?.includes("recent"))return [];
      for(const [t,owner] of [[proof.current,a.ownerWon],[proof.comparative,b.ownerWon]]){
        if(!pos(t?.table)||!pos(t.shareTable)||!pos(t.issued)||!int(t.treasury)||t.treasury<0||
           !pos(t.shares)||t.issued-t.treasury!==t.shares || t.numeratorWon!==owner||
           !int(t.printedWon)||Math.abs(owner-t.shares*t.printedWon)*2>t.shares)return [];
      }
      const t=proof.current;
      if(t.printedWon!==eps.basicWon || t.table===proof.comparative.table)return [];
      lines.push("기본 EPS 검산: 지배주주 순이익 "+n(t.numeratorWon)+"원 ÷ 가중평균 "+n(t.shares)+"주 = "+
        n(t.printedWon)+"원(반올림). 전년 동기 "+n(proof.comparative.printedWon)+"원도 주석과 일치합니다.");
      lines.push("주석의 희석 EPS도 기본과 같지만, 희석 계산용 주식 수가 따로 확인되지 않아 독립 재계산은 보류했습니다.");
      pending.push("잠재 주식 변동과 희석 분모 산출 근거");
    }else if(note.epsBasis==="basicRecomputed")return [];
    if(note.priorQuarterHold){
      const h=note.priorQuarterHold, old=h.priorReported, cmp=h.currentComparative;
      if(note.reviewScope!=="cumulativeOnly" || h.basis!=="priorQuarterOnly" || h.resolved!==false ||
         h.usedForValuation!==false || !sections.includes("recentEquity") || p.ownerWon!=null ||
         ![old,cmp].every(t=>int(t?.ownerWon)&&int(t.minorityWon)&&int(t.totalWon)) ||
         old.totalWon!==cmp.totalWon || !int(h.differenceWon) || !h.differenceWon ||
         cmp.ownerWon+cmp.minorityWon!==cmp.totalWon ||
         old.ownerWon+old.minorityWon-old.totalWon!==h.differenceWon)return [];
      lines.push("누적 검산 통과 · 전년 동기 3개월 귀속액은 보류. 전년 원문에서 지배·비지배 합계와 순이익의 차이가 "+
        n(h.differenceWon)+"원입니다. 당기 비교 열로 덮어쓰지 않았습니다.");
      lines.push("전년 3개월 지배주주 순이익 · 전년 원문 "+n(old.ownerWon)+"원 / 당기 비교 열 "+n(cmp.ownerWon)+
        "원. 누적치는 연결자본변동표와도 일치합니다.");
      const proof=interim?.bridge;
      if(proof){
        if(!filing(interim.priorHalf,yr+"-06-30",["income","equity"]) || interim.priorHalf.receipt>=refs.prior ||
            proof.officialCorrectionConfirmed!==false || proof.usedForValuation!==false || proof.matchesNewComparative!==true ||
            proof.priorNine?.ownerWon!==b.ownerWon)return [];
        const cols=["ownerWon","minorityWon","totalWon"], {priorNine:m,priorHalf:s,impliedQuarter:t,reportedLessImplied:g}=proof;
        if(![m,s,t].every(r=>cols.every(k=>int(r?.[k])) && r.ownerWon+r.minorityWon===r.totalWon) ||
           !cols.every(k=>m[k]-s[k]===t[k] && t[k]===cmp[k] && old[k]-t[k]===g?.[k]) ||
           g.ownerWon+g.minorityWon!==h.differenceWon)return [];
        lines.push("전년 3분기 3개월 역산 · 지배주주 "+n(m.ownerWon)+" − "+n(s.ownerWon)+" = "+n(t.ownerWon)+
          "원, 비지배 "+n(t.minorityWon)+"원. 두 반기보고서와 당기 비교 열이 일치합니다.");
        lines.push("전년 원문과 역산값의 차이 · 지배주주 "+n(g.ownerWon)+"원, 비지배 "+n(g.minorityWon)+
          "원. 연결 순이익 합계는 같습니다. 회사의 공식 정정으로 간주하지 않습니다.");
      }
      pending.push("전년 3개월 귀속액 정정 또는 회사 설명");
    }else if(note.reviewScope==="cumulativeOnly")return [];
    if(note.shareRoll){
      const s=note.shareRoll;
      if(![s.opening,s.bonus,s.converted,s.options,s.closing,s.parWon,s.table,s.capitalTable].every(pos) ||
         s.opening+s.bonus+s.converted+s.options!==s.closing || !int(s.parWon*s.closing))return [];
      lines.push("발행주식 수 대조 · 기초 "+n(s.opening)+"주 + 무상증자 "+n(s.bonus)+"주 + 전환사채 전환 "+
        n(s.converted)+"주 + 선택권 행사 "+n(s.options)+"주 = 기말 "+n(s.closing)+"주. EPS에 쓰는 가중평균과는 다릅니다.");
      if(s.issueFullyConverted)lines.push("주석에서 해당 전환사채의 전액 전환을 확인했습니다. 이미 발행한 주식은 중복 가산하지 않습니다.");
      if(interim?.closingBasis){
        const closing=interim.closingBasis;
        if(!pos(closing.treasury)||!pos(closing.periodEndOutstanding)||
            closing.treasury+closing.periodEndOutstanding!==s.closing)return [];
        lines.push("기말 발행주식에서 자기주식 "+n(closing.treasury)+"주를 뺀 잔량은 "+
          n(closing.periodEndOutstanding)+"주입니다. 누적 희석 EPS 분모로 대체하지 않습니다.");
      }
      pending.push(year?.restatedForBonus?"선택권별 가중치·평균 시가와 전환 전 조정 이자":"무상증자 후 전년 EPS 재표시와 미행사 선택권");
    }
    if(!eps)pending.push("기본·희석 주당이익 표의 단위와 누적 열");
    if(!note.gains && !ev.derivativeWon && !int(ev.saleWon))
      pending.push("처분·평가손익과 환입 항목의 세후 영향");
    if(eps && !note.cumulativeEPS && !weights && !tie){
      lines.push("손익계산서의 EPS만 확인했습니다. 주석에서 희석 계산의 이익과 가중평균 주식 수를 함께 검산하지 못했습니다.");
      if(note.unverified?.epsTie)pending.push("반기·사업보고서와 당기 주석의 기간 및 산출표 재대조");
      pending.push("희석 EPS 산출표와 잠재 주식 수");
    }
    if(note.awardLots && pos(note.awardLots.lots) && pos(note.awardLots.companyCount)){
      const grants=note.awardLots;
      if(!pos(grants.parentAwards)||!pos(grants.parentOptions)||grants.parentAwards>=grants.lots)return [];
      lines.push("선택권 부여 "+n(grants.lots)+"건 중 모회사 "+n(grants.parentAwards)+"건의 잔량 "+
        n(grants.parentOptions)+"주. 종속회사 물량은 제외했습니다. 전량이 당기 희석 주식 수는 아닙니다.");
      pending.push("모회사 선택권의 기간별 가중치와 전환상품별 조정액");
    }
    if(options && pos(options.unexercised) && pos(options.strikeWon) && options.exercisable===0 && options.firstDate>f.periodEnd){
      lines.push("기말 미행사 주식선택권 "+n(options.unexercised)+"주 · 행사 시작 "+options.firstDate+" · 행사가 "+n(options.strikeWon)+"원.");
      pending.push("선택권 소멸·행사와 상장 주식 수 변동");
    }
    const {cb,bw,settled}=debt||{};
    if(cb && pos(cb.faceWon) && pos(cb.strikeWon) && cb.issuedOn<=f.periodEnd && cb.firstDate>cb.issuedOn){
      lines.push("기말 전환사채 액면 "+amt(cb.faceWon)+" · 공시 전환가 "+n(cb.strikeWon)+"원 · 전환 청구 시작 "+cb.firstDate+".");
      pending.push("전환가 조정·상환 및 추가 상장");
    }
    if(settled && pos(settled.series) && pos(settled.principalWon) && settled.date>f.periodEnd && settled.date<=feed.asOf)
      lines.push(settled.date+" 제"+settled.series+"회 전환사채 원금 "+amt(settled.principalWon)+" 전액 상환. 당기 희석 EPS는 공시값을 유지합니다.");
    if(bw && pos(bw.faceWon) && pos(bw.strikeWon)){
      lines.push("기말 신주인수권부사채 액면 "+amt(bw.faceWon)+" · 공시 행사가 "+n(bw.strikeWon)+"원.");
      pending.push("신주인수권 잔량·행사가 조정 및 행사 내역");
    }
    if(weights?.diluted?.sameByNote==="noEffect" || weights?.diluted?.optionShares)
      pending.push("선택권 행사·소멸과 실제 상장 주식 변동");
    if(weights?.diluted?.convertibleShares || weights?.diluted?.afterTaxInterestWon)
      pending.push("전환·행사가 조정과 추가 상장");
    if(weights?.diluted?.derivativeAdjustmentWon && ev.derivativeWon)pending.push("우선주 전환·평가손익과 세후 조정");
    if(note.gains?.["파생상품자산평가이익"])pending.push("매출채권·재고 회수와 평가손실 상계");
    if(weights?.diluted?.sameByNote==="noPotential")pending.push("보고기간 말 이후 발행·부여 공시");
    const next=ev.previousSaleWon?"처분이익 제외 후 세금과 지배주주 귀속액":
      ev.derivativeWon || note.gains?.["파생상품자산평가이익"]?"평가손익을 제외한 세후 이익과 현금 회수":
      note.scopeAddition?"인수 전후 같은 범위의 이익과 세후 귀속액":
      note.gains?.["파생상품평가이익"]?"평가손익을 제외한 세후 이익과 영업현금":"세금 효과를 분리한 이익과 현금의 지속 여부";
    lines.push("남은 확인: "+[next,...pending].join(" · ")+".");
    return lines;
  }

  function cashFollowup(feed,book,code,r) {
    const f=r?.accountingFacts, ref=f?.receipts, key="autoCashReconciliationPending";
    if (r?.status!=="held" || !r.reasonCodes?.includes(key) || !ref || !feed?.asOf ||
        feed.asOf!==f.observedOn || !book || book.executionEnabled!==false || book.usedForValuation!==false) return null;
    const row=book.records?.[code+":"+f.scope+":"+ref.recent], note=row?.dailyCashFollowup;
    if(!note || note.executionEnabled!==false || note.usedForValuation!==false || note.asOf!==feed.asOf ||
       (r.discovery?.automaticReview && r.discovery.automaticReview.checks?.cash!==false) ||
       note.scope!==f.scope || note.periodEnd!==f.periodEnd || note.code!==code || row.code!==code ||
       row.scope!==f.scope || row.periodEnd!==f.periodEnd || row.usedForValuation!==false ||
       !Number.isSafeInteger(note.remaining) || note.remaining<0 || !Number.isSafeInteger(note.originalCount) ||
       !Array.isArray(note.gaps) || !Array.isArray(note.verifiedComparisons??[]) ||
       note.originalCount!==note.remaining+note.gaps.length+(note.verifiedComparisons?.length??0) ||
       (note.remaining ? !note.nextCheck?.startsWith("현금흐름 재확인:") : note.nextCheck!==null))return null;
    const ledger=r.filingEvidenceLedger?.topics?.cash;
    if(!ledger || ledger.unverifiedRows+ledger.differences?.length+ledger.priorDifferences?.length!==note.originalCount)return null;
    for(const k of ["annual","recent","prior"]) {
      const src=row["matched"+k[0].toUpperCase()+k.slice(1)], doc=src?.value;
      if(!/^\d{14}$/.test(ref[k]) || ref[k]!==note.receipts?.[k] || doc?.receipt!==ref[k] ||
          !/^[a-f0-9]{64}$/.test(doc?.documentSha256) || doc.documentSha256!==note.documentHashes?.[k] ||
          src.source?.observedOn!==feed.asOf)return null;
    }
    const proof=note.proof;
    if (!note.gaps.length) return note.remaining ? note : null;
    if (!proof || proof.executionEnabled!==false || proof.scope!==f.scope || proof.periodEnd!==f.periodEnd ||
        !Array.isArray(proof.rows) || proof.rows.length!==note.gaps.length || new Set(note.gaps).size!==note.gaps.length) return null;
    if (new Set(proof.rows.map(hit=>hit?.period+":"+hit?.field)).size!==proof.rows.length ||
        !["recent","annual","prior"].every(k=>proof.receipts?.[k]===ref[k])) return null;
    const signed=proof.taxSubtotals;
    const notes=proof.verifiedNotes, basis=notes?verifiedCashNotes(notes,f):f.periods;
    if(!basis)return null;
    if(note.verifiedComparisons?.length && (!notes ||
       new Set(note.verifiedComparisons).size!==note.verifiedComparisons.length ||
       note.verifiedComparisons.some(k=>!note.gaps.includes("prior:"+k) || proof.verifiedNotes.supplements?.directPrior?.[k]!==basis.prior?.[k] ||
          basis.prior?.[k]!==basis.directPrior?.[k])))return null;
    for(const hit of proof.rows){
      const {period:p,field:k,won:v}=hit, signedTax=k==="cashTaxPaidWon" && signed?.recent;
      const doc=proof.documents?.[p+":"+(k==="pretaxWon"?"income":"cash")];
      if(!note.gaps.includes(p+":"+k) || !doc || !Number.isSafeInteger(v) || proof.receipts?.[p]!==ref[p] ||
         doc.receipt!==ref[p] || doc.source!=="https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+ref[p] ||
         !/^[a-f0-9]{64}$/.test(doc.sha256) || doc.versions?.[0]!==ref[p] ||
         ![1,1000,1000000].includes(hit.unitWon) || (signedTax?-v:v)!==basis?.[p]?.[k] ||
         (notes && (hit.origin!=="originalAndNotes" || hit.method!==notes.method ||
           (notes.supplements[p]?.[k]??(p==="prior"?notes.supplements.directPrior?.[k]:null))!==v)) ||
         (p==="prior" && !signedTax && (hit.comparison?.comparativeWon!==v || basis?.directPrior?.[k]!==v))) return null;
    }
    if(signed?.recent){
      if (!["annual","prior","recent"].every(k=>note.gaps.includes(k+":cashTaxPaidWon")))return null;
      for (const [p,period] of Object.entries({annual:"annual",prior:"directPrior",recent:"recent",comparative:"prior"})){
        const part=signed[p], a=f.periods?.[period];
        if(!Array.isArray(part)||part.length!==5||!part.every(Number.isSafeInteger)||part[4]>=0||
           part[4]!==a?.cashTaxPaidWon||part[0]!==a?.cfoWon||part[0]!==part.slice(1).reduce((x,y)=>x+y,0))return null;
      }
      if(!signed.prior.every((n,i)=>n===signed.comparative[i])) return null;
    }
    if(note.remaining===0){
      for(const k of ["cfoWon","tangibleSpendWon","intangibleSpendWon","leaseSpendWon","cashTaxPaidWon","pretaxWon"]){
        if(!["annual","recent","prior","directPrior"].every(p=>Number.isSafeInteger(basis[p]?.[k])) ||
            basis.prior[k]!==basis.directPrior[k]) return null;
      }
    }
    return note;
  }

  function comparisonBasis(proof){
    if(!proof?.periods)return [];
    const p=proof.periods, a=accountingAmount, recent=p.recent, old=p.prior, y=p.annual;
    const won=n=>Number.isSafeInteger(n)?n.toLocaleString("ko-KR")+"원":"검산 대기";
    if(proof.method==="lease")return [
      "전년 동기 리스 원금 "+won(old.won)+" · 전년 원문의 상환과 당기 비교열의 지급 금액 일치",
      "리스부채 주석 합계 "+old.noteThousand.toLocaleString("ko-KR")+"천원 · 원 단위 현금 지급액과 "+Math.abs(old.roundingDifferenceWon)+"원 차이(표시 단위 검산). 이자비용 제외."];
    if(proof.method==="zero")return [
      "전년 동기 무형자산 취득 0원 · 공란만으로 판단하지 않았습니다.",
      "전년 원문과 당기 비교열의 투자현금 소계에 남는 차액이 모두 0원입니다. 두 무형자산 주석에 취득이 없고 전년 연간 현금흐름표도 0원을 명시했습니다."];
    if(proof.method==="components")return [
      ...[["당기 누적",recent],["전년 동기",old],["전년 연간",y]].map(([label,x])=>
        label+" · 유형자산 "+a(x.spendWon.tangibleSpendWon)+" / 무형자산 "+a(x.spendWon.intangibleSpendWon)),
      "취득·증가 행의 현금 지출을 투자활동 소계와 검산했습니다. 사용권자산, 투자부동산, 사업결합 지출은 취득액과 구분했습니다.",
      "당기 유형자산 취득 중 사용권자산 제외 후 주석과의 차이 "+won(Math.abs(recent.paymentDifferenceWon))+" · 취득 관련 미지급금 변동의 크기와 일치합니다."];
    return [];
  }

  function reviewWithCash(feed,book,code,r) {
    const note=cashFollowup(feed,book,code,r);
    if(!note)return r;
    const key="autoCashReconciliationPending", closed=note.remaining===0;
    const financial="periodFinancialsUnreconciled", basis=r.accountingFacts;
    const original=Object.values(r.holdDiagnostics||{}).flat();
    const old=new Set(original.filter(x=>x.code===key).map(x=>x.nextCheck));
    const values=note.proof?.verifiedNotes?verifiedCashNotes(note.proof.verifiedNotes,basis):basis.periods;
    const missing=Object.entries({ownerWon:"지배주주순이익",cfoWon:"영업현금",tangibleSpendWon:"유형자산 취득",intangibleSpendWon:"무형자산 취득"})
      .filter(([k])=>!["annual","recent","prior","directPrior"].every(p=>Number.isSafeInteger(values?.[p]?.[k])) ||
            values.prior[k]!==values.directPrior[k]).map(([,v])=>v);
    const gap=r.reasonCodes.includes(financial) && missing.length ? "최근 12개월 재구성: "+missing.join(" · ")+" 확인." : null;
    const restored=closed && !!note.proof?.verifiedNotes && r.reasonCodes.includes(financial) &&
      !missing.length && ["ownerWon","cfoWon","tangibleSpendWon","intangibleSpendWon"].every(k=>
          Number.isSafeInteger(values.annual[k]+values.recent[k]-values.prior[k]) &&
          (basis.directPriorMatchedFields?.includes(k) || note.verifiedComparisons?.includes(k)));
    if(gap || restored) for(const x of original) if(x.code===financial)old.add(x.nextCheck);
    const revised={...r,cashFollowup:note,reasonCodes:r.reasonCodes.filter(k=>!closed||k!==key),
      nextChecks:r.nextChecks.filter(x=>!old.has(x)),holdDiagnostics:Object.fromEntries(
        Object.entries(r.holdDiagnostics||{}).map(([group,entries])=>[group,entries.filter(x=>!closed||x.code!==key)
          .map(x=>x.code===key?{...x,nextCheck:note.nextCheck}:gap && x.code===financial?{...x,nextCheck:gap}:x)]))};
    if(gap)revised.nextChecks.push(gap);
    if(!closed)revised.nextChecks.push(note.nextCheck);
    if(restored){
      revised.reasonCodes=revised.reasonCodes.filter(k=>k!==financial);
      for(const [group,entries]of Object.entries(revised.holdDiagnostics))
        revised.holdDiagnostics[group]=entries.filter(x=>x.code!==financial);
    }
    return revised;
  }

  function renderHold(detail, categories) {
    if (!categories) return false;
    for (const [key, title] of Object.entries(holdGroups)) {
      if (!categories[key].length) continue;
      detail.append(el("p", title, "review-strong"));
      const list = el("ul");
      for (const entry of categories[key]) {
        const label = labels[entry.code] || "검토 근거 재확인";
        const amount = key === "confirmedWeakness" ? ` · ${entry.periodEnd} 누적 ${won.format(entry.valueWon)}원` : "";
        const row = el("li", `${label}${amount}: ${entry.nextCheck}`);
        const source = entry.source && sourceLink(entry.source, "공식 공시");
        if (source) row.append(document.createTextNode(" "), source);
        list.append(row);
      }
      detail.append(list);
    }
    return Object.values(categories).some((items) => items.length > 0);
  }

  const evidenceTopics = { earnings: "일회성 손익", cash: "현금흐름", dilution: "주식 희석" };
  const evidenceStates = { notVerified: "미확인", observed: "공시 표기 확인 · 대조 대기",
    reconciled: "대조 완료 · 가격 미반영", usedByValuation: "검토 가격에 반영" };

  function filingEvidenceLines(record) {
    const e = record.filingEvidenceLedger;
    if (!e || e.schema !== 1 || e.executionEnabled !== false || e.valuationStatus !== record.status) return [];
    const rows = Object.entries(evidenceTopics).map(([key, label]) => ({ label, entry:
      key==="cash" && record.cashFollowup && e.topics?.cash ? {...e.topics.cash,
        state:record.cashFollowup.remaining ? "observed" : "reconciled", nextCheck:record.cashFollowup.nextCheck} : e.topics?.[key] }));
    if (rows.some(({ entry }) => !entry || !Object.hasOwn(evidenceStates, entry.state) ||
      (entry.state === "usedByValuation" && record.status !== "calculated"))) return [];
    return rows.map(({ label, entry }) => ({ label, state: evidenceStates[entry.state],
      followUp: typeof entry.nextCheck === "string" && entry.nextCheck.length <= 160 ? entry.nextCheck : null }));
  }

  function filingNoteWorkLines(record) {
    const work = record.filingNoteWork;
    if (work?.schema !== 1 || work.usedForValuation !== false) return [];
    const topics = { earnings: "일회성 손익", scope: "연결 범위", dilution: "주식 희석" };
    const states = { reconciled: "기존 증거 대조 통과", indexPending: "공시 주석 추출 중",
      interpretationPending: "주석 추출 완료 · 금액 및 적용 여부 대조 필요", basisUnverified: "판단 근거 미확인" };
    const sources = { sourceUnavailable: "공시 원문 수집 또는 열람 실패", originalUnavailable: "공시 원문 재수집 실패",
      originalMissingOrUnreadable: "공시 원문 누락 또는 열람 실패", receiptOrScopeNotCurrent: "접수번호 또는 연결 범위 재확인",
      statementNotesNotLocated: "원문 확보 · 해당 범위 주석을 찾지 못함", documentOrScopeChanged: "원문 또는 연결 범위 변경",
      indexChanged: "주석 색인 변경", continuityMismatch: "저장 위치 대조 필요" };
    const receiptLike = (v) => typeof v === "string" && /^\d{14}$/.test(v);
    const count = (v) => Number.isSafeInteger(v) && v >= 0;
    const lines = [];
    for (const [key, label] of Object.entries(topics)) {
      const item = work.topics?.[key];
      if (!item || !Object.hasOwn(states, item.state) || !count(item.indexed) || !count(item.remaining)) continue;
      const next = item.nextIndex;
      const resume = item.remaining > 0 && receiptLike(next?.receipt) && positive(next.position);
      const comparison = item.nextComparison;
      const review = item.state === "interpretationPending" && receiptLike(comparison?.receipt) && positive(comparison.block);
      const progress = item.indexed || item.remaining ? ` · 추출 ${item.indexed}건 / 남음 ${item.remaining}건` : "";
      const resolution = count(item.resolved) && count(item.interpretationPending) && item.resolved + item.interpretationPending === item.indexed
        ? ` · 자동 확인 ${item.resolved}건 / 해석 대기 ${item.interpretationPending}건` : "";
      lines.push({ text: `${label}: ${states[item.state]}${progress}${resolution}${resume ? ` · 이어 읽을 위치 ${next.position}번째` : ""}`,
        receipt: resume ? next.receipt : review ? comparison.receipt : null });
    }
    for (const item of (Array.isArray(work.sourceGaps) ? work.sourceGaps : []).slice(0, 8)) {
      if (receiptLike(item?.receipt) && Object.hasOwn(sources, item.state)) {
        lines.push({ text: sources[item.state], receipt: item.receipt });
      }
    }
    return lines;
  }

  function cbEvidenceLines(record) {
    const dilution = record.filingEvidenceLedger?.topics?.dilution;
    const cb = dilution?.cbRollforward;
    const base = dilution?.cbBaseline;
    const baselineStates = {
      originalNotRequested: "이번 회차에 정기보고서 원문 미요청",
      reportBasisUnverified: "발행사와 기준 보고서 대조 필요",
      originalCollectionFailed: "원문 수집 실패: 보고서 접수번호와 수집 상태 재확인",
      originalVerificationFailed: "원문 검증 실패: 접수번호 및 문서 무결성 재확인",
      balanceTableUnreconciled: "잔액 근거는 있으나 회차·발행사·단위·금액 대조 미완료",
      parentBalanceReportedInScaledUnits: "기말 잔액 표기 확인 · 원 단위 잔액과 후속 변동 미대조",
      otherIssuerBalanceOnly: "확인된 잔액은 타 발행사 것: 이 회사의 잔액은 미확인",
      issueTermsOnly: "발행 당시 조건만 확인: 기준일 잔액은 미확인",
      noBalanceEvidenceObserved: "읽은 자료에서 잔액표 미확인: CB 없음으로 판단하지 않음",
      reviewableParentBalance: "이 회사의 기준일 잔액 확인: 후속 공시 결과는 미확인",
    };
    const states = {
      coverageUnavailable: "공시 목록 미확인: 조회 범위와 분기보고서 접수번호 재확인",
      noRelevantNoticeInWindow: "조회 기간에 관련 후속 공시 없음: 현재 잔액은 미확인",
      unresolvedNotices: "후속 공시 대조 보류: 전환·정정·발행 조건 또는 원문 확인 필요",
      reportedBuybackReconciled: "취득 공시 기재 금액 대조 완료: 등록 말소·현재 잔액은 미확인",
    };
    const lines = [];
    const hasTimeline = cb && cb.usedForValuation === false && Object.hasOwn(states, cb.state) && Array.isArray(cb.bonds);
    const receiptLike = (v) => typeof v === "string" && /^\d{14}$/.test(v);
    if (base?.usedForValuation === false && Object.hasOwn(baselineStates, base.state)) {
      const text = base.state === "reviewableParentBalance" && hasTimeline ?
        (positive(base.unmatchedTables) ? "전환사채 · 일부 잔액표 추가 대조 필요" : null) :
        `전환사채 · ${baselineStates[base.state]}`;
      if (text) lines.push({ text, receipt: receiptLike(base.receipt) ? base.receipt : null });
    }
    if (base?.state === "parentBalanceReportedInScaledUnits" && base.usedForValuation === false &&
        Array.isArray(dilution.reportedIssueTerms)) {
      for (const term of dilution.reportedIssueTerms.slice(0, 8)) {
        if (!term || term.issuerRelation !== "parent" || term.includedInParentShareBasis !== false ||
            ![1000, 1000000].includes(term.balanceScaleWon) || !positive(term.series) ||
            !Number.isSafeInteger(term.reportedOutstandingFaceWon) || term.reportedOutstandingFaceWon < 0 ||
            !positive(term.reportedConversionPriceWon) || !receiptLike(term.receipt) ||
            !/^\d{4}-\d{2}-\d{2}$/.test(term.periodEnd)) continue;
        lines.push({ text: `${term.series}회차 · ${term.periodEnd} 기말 표기 ${won.format(term.reportedOutstandingFaceWon / term.balanceScaleWon)}${term.balanceScaleWon === 1000 ? "천원" : "백만원"} · 당시 전환가 ${price(term.reportedConversionPriceWon)} · 현재 잔액 미확인`,
          receipt: term.receipt });
      }
    }
    if (!hasTimeline) return lines;
    const dateLike = (v) => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v);
    const amount = (v) => Number.isSafeInteger(v) && v >= 0;
    const windowEnd = dateLike(cb.coverageThrough) ? ` (${cb.coverageThrough} 접수분까지)` : "";
    lines.push({ text: `전환사채 · ${states[cb.state]}${windowEnd} · 검토 가격 미반영` });
    for (const bond of cb.bonds.slice(0, 8)) {
      if (!bond || !positive(bond.series) || !dateLike(bond.periodEnd) || !amount(bond.quarterEndFaceWon) ||
          !positive(bond.quarterEndConversionPriceWon)) continue;
      lines.push({ text: `${bond.series}회차 · ${bond.periodEnd} 잔액 ${won.format(bond.quarterEndFaceWon)}원 · 당시 전환가 ${price(bond.quarterEndConversionPriceWon)}`,
        receipt: receiptLike(bond.receipt) ? bond.receipt : null });
      if (cb.state !== "reportedBuybackReconciled" || !dateLike(bond.reportedFaceEffectiveDate) || !amount(bond.reportedFaceAfterLastBuybackWon)) continue;
      const last = Array.isArray(bond.reconciledBuybacks) ? bond.reconciledBuybacks.at(-1) : null;
      if (!last || !amount(last.reportedAcquisitionPaymentWon) || !positive(last.conversionPriceWon) || !receiptLike(last.receipt)) continue;
      lines.push({ text: `${bond.reportedFaceEffectiveDate} 공시상 취득 후 잔액 ${won.format(bond.reportedFaceAfterLastBuybackWon)}원 · 공시 기재 취득금액 ${won.format(last.reportedAcquisitionPaymentWon)}원 · 공시 전환가 ${price(last.conversionPriceWon)}`,
        receipt: last.receipt });
    }
    if (cb.state === "unresolvedNotices" && Array.isArray(cb.unresolvedNotices)) {
      for (const notice of cb.unresolvedNotices.slice(0, 4)) {
        if (notice && receiptLike(notice.receipt) && typeof notice.title === "string") {
          lines.push({ text: `추가 확인: ${notice.title.slice(0, 100)}`, receipt: notice.receipt });
        }
      }
    }
    return lines;
  }

  function derivativeEvidenceLine(record) {
    const item = record.filingEvidenceLedger?.topics?.earnings?.derivativeBridge;
    if (!item || item.usedForValuation !== false || item.normalizedOwnerEarningsAdjustmentWon !== null ||
        item.basis !== "interimYearToDatePretaxFinanceLines" || !/^\d{14}$/.test(item.receipt)) return null;
    const parts = ["valuationGainWon", "valuationLossWon", "tradingGainWon", "tradingLossWon"]
      .map((k) => item.components?.[k]?.won);
    if (parts.some((n) => !Number.isSafeInteger(n) || n < 0)) return null;
    const [vg, vl, tg, tl] = parts;
    if (!Number.isSafeInteger(item.derivativeNetWon) || vg - vl + tg - tl !== item.derivativeNetWon) return null;
    const relative = positive(item.reportedPretaxWon) && Number.isFinite(item.derivativeNetPctOfReportedPretax) &&
      Math.abs(item.derivativeNetPctOfReportedPretax - 100 * item.derivativeNetWon / item.reportedPretaxWon) <= .0051 ?
      ` · 세전이익 대비 ${item.derivativeNetPctOfReportedPretax}%` : "";
    return { text: `누적 세전 파생상품 · 평가 순액 ${won.format(vg - vl)}원 · 거래 순액 ${won.format(tg - tl)}원 · 합계 ${won.format(item.derivativeNetWon)}원${relative} · 세후 귀속 조정 미확인`,
      receipt: item.receipt };
  }

  function cashEvidenceLines(record) {
    const cash = record.filingEvidenceLedger?.topics?.cash || record.latestCashAnalysis;
    if (!cash) return [];
    const trend = cash.cashTrend, tax = cash.cashTaxPresentation;
    const lines = [];
    const receiptLike = r => typeof r === "string" && /^\d{14}$/.test(r);
    const amount = n => `${won.format(n)}원`;
    const states = { turnedNegative: "투자·리스 차감 후 적자 전환", returnedNonNegative: "투자·리스 차감 후 음수 해소",
      deficitNarrowed: "현금 부족폭 축소", deficitWidened: "현금 부족폭 확대", deficitUnchanged: "현금 부족폭 유지",
      surplusImproved: "차감 후 현금 개선", surplusDeclined: "차감 후 현금 감소", surplusUnchanged: "차감 후 현금 유지" };
    if (trend?.schema === 1 && trend.basis === "matchedReportedInterimCash" && trend.usedForValuation === false &&
        Object.hasOwn(states, trend.state) && /^\d{4}-\d{2}-\d{2}$/.test(trend.periodEnd)) {
      const a = trend.periods?.prior, b = trend.periods?.recent;
      const valid = p => receiptLike(p?.receipt) && [p.cfoWon, p.investmentAndFinancingLeaseWon,
        p.cashAfterInvestmentAndFinancingLeaseWon].every(Number.isSafeInteger) && p.investmentAndFinancingLeaseWon >= 0 &&
        p.cfoWon - p.investmentAndFinancingLeaseWon === p.cashAfterInvestmentAndFinancingLeaseWon;
      const direction = (old, now) => old >= 0 && now < 0 ? "turnedNegative" : old < 0 && now >= 0 ? "returnedNonNegative" :
        now < 0 ? (now > old ? "deficitNarrowed" : now < old ? "deficitWidened" : "deficitUnchanged") :
        now > old ? "surplusImproved" : now < old ? "surplusDeclined" : "surplusUnchanged";
      if (valid(a) && valid(b) && a.receipt < b.receipt &&
          trend.state === direction(a.cashAfterInvestmentAndFinancingLeaseWon, b.cashAfterInvestmentAndFinancingLeaseWon) && ["cfoWon", "investmentAndFinancingLeaseWon",
          "cashAfterInvestmentAndFinancingLeaseWon"].every(k => b[k] - a[k] === trend.changesWon?.[k])) {
        lines.push({ text: `${trend.periodEnd} 누적 ${states[trend.state]} · 영업현금 ${amount(b.cfoWon)} · 투자·리스 ${amount(b.investmentAndFinancingLeaseWon)} · 차감 후 ${amount(b.cashAfterInvestmentAndFinancingLeaseWon)} (전년 ${amount(a.cashAfterInvestmentAndFinancingLeaseWon)}) · 정규화 이익·가격 판단 별도`, receipt: b.receipt });
        const g = trend.growthAlignment, labels = {growthWithCashDeficit: "매출·영업이익 증가에도 투자 후 현금 적자",
          growthWithLowerResidualCash: "매출·영업이익 증가에도 투자 후 현금 감소",
          growthWithHigherResidualCash: "매출·영업이익과 투자 후 현금 동반 증가",
          growthWithUnchangedResidualCash: "매출·영업이익 증가, 투자 후 현금 정체",
          turnaroundWithCashDeficit: "매출 증가·영업흑자 전환에도 투자 후 현금 적자",
          turnaroundWithNonNegativeCash: "매출 증가·영업흑자 전환, 투자 후 현금 비음수",
          notBothGrowingFromPositiveOperating: "매출·양수 영업이익 동반 증가 미충족"};
        if (g?.schema === 1 && g.basis === "matchedReportedSalesOperatingAndPostInvestmentCash" &&
            g.usedForValuation === false && g.normalizedFutureCashVerified === false && g.scope === trend.scope &&
            g.periodEnd === trend.periodEnd && g.priorReceipt === a.receipt && g.recentReceipt === b.receipt &&
            Object.hasOwn(labels, g.state) && [g.priorCashToSalesBps,g.recentCashToSalesBps,g.cashChangeWon,
              g.cfoChangeWon,g.investmentAndLeaseChangeWon].every(Number.isSafeInteger) &&
            g.cashChangeWon === trend.changesWon.cashAfterInvestmentAndFinancingLeaseWon &&
            g.cfoChangeWon-g.investmentAndLeaseChangeWon === g.cashChangeWon) {
          lines.push({text: `${labels[g.state]} · 매출 대비 투자 후 현금 ${(g.priorCashToSalesBps/100).toFixed(2)}% → ${(g.recentCashToSalesBps/100).toFixed(2)}% · 영업현금 증감 ${amount(g.cfoChangeWon)}, 투자·리스 증감 ${amount(g.investmentAndLeaseChangeWon)} (보고 실적, 장기 회수·정상 이익 미확인)`, receipt: b.receipt});
        }
        lines.push({ text: "전년 동기 비교 원문", receipt: a.receipt });
      }
    }
    if (tax?.state === "comparativePresentationReconciled" && tax.field === "cashTaxPaidWon" &&
        positive(tax.paymentWon) && tax.previousInterpretationWon === -tax.paymentWon &&
        receiptLike(tax.directReport?.receipt) && receiptLike(tax.comparativeReport?.receipt)) {
      lines.push({ text: `전년 법인세 납부 ${amount(tax.paymentWon)} · 비교 보고서와 대조하여 표기 부호 해소`, receipt: tax.directReport.receipt });
      lines.push({ text: "법인세 비교표 원문", receipt: tax.comparativeReport.receipt });
    }
    return lines;
  }

  function earningsCapitalEvidenceLines(record) {
    const topics = record.filingEvidenceLedger?.topics;
    const e = topics?.earnings?.interpretation || record.latestEarningsCapitalAnalysis?.earnings;
    const d = topics?.dilution?.interpretation || record.latestEarningsCapitalAnalysis?.dilution;
    const receiptLike = r => typeof r === "string" && /^\d{14}$/.test(r);
    const signed = n => Number.isSafeInteger(n);
    const count = n => signed(n) && n >= 0;
    const valid = v => v?.usedForValuation === false && receiptLike(v.receipt);
    const lines = [];
    const groups = { tangibleDisposal: "유형자산 처분", intangibleDisposal: "무형자산 처분", investmentPropertyDisposal: "투자부동산 처분", derivativeValuation: "파생상품 평가" };
    if (valid(e) && e.basis === "reportedInterimPretaxComponents" && e.allEarningsAdjustmentsVerified === false) {
      for (const [key, label] of Object.entries(groups)) {
        const item = e.groups?.[key];
        if (!item || item.afterTaxOwnerAdjustmentWon !== null) continue;
        const gain = item.entries?.gain?.reportedEffectWon, loss = item.entries?.loss?.reportedEffectWon;
        const parts = [];
        if (count(gain)) parts.push(`이익 ${won.format(gain)}원`);
        if (signed(loss) && loss <= 0) parts.push(`손실 ${won.format(-loss)}원`);
        if (!parts.length) continue;
        if (count(gain) && signed(loss) && loss <= 0 && item.reportedNetPretaxWon === gain + loss) parts.push(`세전 순액 ${won.format(gain + loss)}원`);
        else parts.push("반대 항목 미확정");
        if (count(gain) && positive(e.reportedPretaxWon) && Number.isFinite(item.grossGainPctOfReportedPretax) &&
            Math.abs(item.grossGainPctOfReportedPretax - 100 * gain / e.reportedPretaxWon) <= .0051) {
          parts.push(`총이익/세전이익 ${item.grossGainPctOfReportedPretax}%`);
        }
        if (key !== "derivativeValuation" && positive(gain) && item.grossGainStressCandidateWon === gain) {
          parts.push(`보수적 차감 검토 ${won.format(gain)}원 (미반영)`);
        }
        lines.push({ text: `${label} 누적 · ${parts.join(" · ")} · ${key === "derivativeValuation" ? "대응 계약 확인" : "손실 가산하지 않음"} · 세후 정상 이익 미확정`, receipt: e.receipt });
      }
      if (Array.isArray(e.unclassifiedDurationOrSign) && e.unclassifiedDurationOrSign.length) {
        lines.push({ text: `손익 후보 ${e.unclassifiedDurationOrSign.length}건 · 기간·부호 또는 중복 대조 미완료`, receipt: e.receipt });
      }
    }
    if (valid(d)) {
      const bridge = d.shareBridge;
      if (bridge?.state === "completedChangesIncludedInReportedShares" && bridge.usedForValuation === false &&
          [bridge.openingCommonShares, bridge.convertedCommonShares, bridge.exercisedOptionShares, bridge.closingCommonShares].every(count) &&
          bridge.openingCommonShares + bridge.convertedCommonShares + bridge.exercisedOptionShares === bridge.closingCommonShares &&
          bridge.additionalSharesForCompletedChanges === 0 && bridge.otherDilutionUnverified === true) {
        lines.push({ text: `기말 주식 수 대조 ${won.format(bridge.openingCommonShares)}주 → ${won.format(bridge.closingCommonShares)}주 · 전환 ${won.format(bridge.convertedCommonShares)}주 · 옵션 행사 ${won.format(bridge.exercisedOptionShares)}주 이미 포함 · 중복 가산 금지`, receipt: d.receipt });
        if (positive(bridge.verifiedListedShares) && bridge.listedMinusPeriodCommon === bridge.verifiedListedShares - bridge.closingCommonShares) {
          lines.push({ text: `대조 상장주식 수 ${won.format(bridge.verifiedListedShares)}주 · 기말과 차이 ${won.format(bridge.listedMinusPeriodCommon)}주 · 현재 희석 별도 확인`, receipt: d.receipt });
        }
      }
      const options = d.options;
      if (options?.state === "reportedPeriodEndOptions" && options.usedForValuation === false &&
          count(options.parentOptions) && count(options.otherIssuerOptions) && options.settlementAndCurrentBalanceVerified === false) {
        lines.push({ text: `기말 옵션 · 모회사 ${won.format(options.parentOptions)}주 · 타 발행사 ${won.format(options.otherIssuerOptions)}주 (모회사 분모 제외) · 결제 조건 및 현재 잔량 미확인`, receipt: d.receipt });
      }
      if (d.periodStatement?.state === "issuerReportsNoDilutiveSecuritiesForPeriod" && d.periodStatement.currentDilutionVerified === false) {
        lines.push({ text: d.periodStatement.potentialInstrumentAlsoReported === true ?
          "보고기간 주당이익 주석의 희석증권 미보유 문구와 잠재주식 표기 동시 확인 · 현재 희석 별도 검토" :
          "보고기간 희석증권 미보유 문구 확인 · 현재 희석 없음으로 확정하지 않음", receipt: d.receipt });
      }
      for (const item of (Array.isArray(d.instruments) ? d.instruments : []).slice(0, 8)) {
        if (item.usedForValuation !== false || item.currentMaximumDilutionVerified !== false || !receiptLike(item.receipt) ||
            !count(item.reportedConvertibleShares) || typeof item.issuer !== "string" ||
            !["periodEndBalanceTerms", "originalIssueTerms"].includes(item.basis) ||
            !["excludeOtherIssuer", "currentTermsUnverified"].includes(item.parentShareTreatment)) continue;
        lines.push({ text: `${item.issuer} · ${item.basis === "periodEndBalanceTerms" ? "기말" : "발행 당시"} 전환 가능 ${won.format(item.reportedConvertibleShares)}주 · ${item.parentShareTreatment === "excludeOtherIssuer" ? "모회사 주식 분모에서 제외" : "현재 최저가·잔량 미확인"}`, receipt: item.receipt });
      }
    }
    return lines;
  }

  function renderEvidence(detail, record) {
    const lines = filingEvidenceLines(record);
    const work = filingNoteWorkLines(record);
    if (!lines.length && !work.length) return;
    const group = el("details", null, "detail-group");
    group.append(el("summary", "공시 대조 기록"));
    const list = el("ul");
    for (const line of lines) list.append(el("li", `${line.label}: ${line.state}${line.followUp ? ` · ${line.followUp}` : ""}`));
    for (const line of [...work, ...cashEvidenceLines(record), ...earningsCapitalEvidenceLines(record), derivativeEvidenceLine(record), ...cbEvidenceLines(record)].filter(Boolean)) {
      const item = el("li", line.text);
      if (line.receipt) {
        const link = el("a", " [공시 원문]");
        link.href = `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${line.receipt}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        item.append(link);
      }
      list.append(item);
    }
    group.append(list);
    detail.append(group);
  }

  function fill(detail, r, code) {
    r=reviewWithCash(current,accountingBook,code,r);
    const profitLines=profitNoteLines(current,accountingBook,code,r);
    if(profitLines.length){
      detail.append(el("p","이익 지속성·주식 희석 · 공시 대조 결과","review-strong"));
      for(const line of profitLines)detail.append(el("p",line));
      const refs=r.accountingFacts.receipts, links=el("div",null,"link-list");
      const note=accountingBook.records[code+":"+r.accountingFacts.scope+":"+refs.recent].profitNoteCheck;
      for(const [no,label] of [[refs.recent,"당기 손익·주석"],[refs.prior,"전년 동기 손익"],
          [note.annualTie?.receipt||note.epsTie?.annual?.receipt,"전년 사업보고서"],[note.interimTie?.half?.receipt||note.epsTie?.half?.receipt,"당기 반기보고서"],
          [note.interimTie?.priorHalf?.receipt,"전년 반기보고서"]]){
        if(!no)continue;
        const a=sourceLink("https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+no,label);
        if(a)links.append(a);
      }
      detail.append(links);
    }
    const proof=r.cashFollowup?.proof || r.viewerCashProof || r.discovery?.automaticReview?.viewerCashProof;
    if (proof?.rows?.length && proof.executionEnabled===false) {
      detail.append(el("p",`DART 원문 추가 확인 ${proof.rows.length}건 · ${r.cashFollowup?.remaining===0 || r.viewerCashMatched===true || r.discovery?.automaticReview?.checks?.cash===true ? "현금흐름 대조 완료" : "일부 항목 대조 완료"}`,"review-strong"));
      if(proof.taxSubtotals?.recent) detail.append(el("p","법인세 납부 "+accountingAmount(-proof.taxSubtotals.recent[4])+" · 영업현금 소계와 전년 비교열 검산 일치. 영업현금에서 다시 차감하지 않습니다."));
      for (const line of comparisonBasis(proof.verifiedNotes)) detail.append(el("p",line));
      if(proof.verifiedNotes)detail.append(el("p","정정 이력: "+(Object.values(proof.documents).some(x=>x.corrected)?"최신 정정본 대조":"보고서별 추가 정정본 없음"),"data-caption"));
      const confirmed=new Set(proof.rows.map(x=>x.field==="cashTaxPaidWon"?"법인세 납부·환급":accountingFields[x.field]).filter(Boolean));
      if(confirmed.size)detail.append(el("p","확인한 항목: "+[...confirmed].join(" · ")));
      const links=el("div",null,"link-list");
      for(const [label,receipt] of Object.entries(proof.receipts || {})){
        if(!/^\d{14}$/.test(receipt)) continue;
        const anchor=sourceLink("https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+receipt,
          ({annual:"연간",prior:"전년 동기",recent:"당기"})[label]+" "+receipt);
        if(anchor) links.append(anchor);
      }
      detail.append(links);
    }
    if (r.discovery) {
      const info = r.discovery;
      const tracks = { verified: "매출·이익률", profitLed: "이익률 중심", salesImproving: "매출 성장·마진 개선" };
      const topic = { earnings: "일회성 이익", scope: "연결 범위", dilution: "희석" };
      const route = tracks[info.track] || "시장 선별";
      detail.append(el("p", `시장 선별 · ${route}${info.newInTop ? " · 신규 진입" : ""}`));
      detail.append(el("p", info.statementStatus === "notCollected" ? "정밀 공시 미수집" :
        `공시 원문 확인 ${info.originalReceipts.length}건 · 추가 확보 ${info.missingOriginalReceipts.length}건`));
      for(const doc of missingFilingLinks(info)){
        const link=sourceLink(doc.source,doc.label);
        if(link){
          const line=el("p","원문 미확인 · ");
          line.append(link,document.createTextNode(" · "+doc.reason));
          detail.append(line);
        }
      }
      const m = info.manifestCoverage;
      if (m && Number.isSafeInteger(m.automaticallyResolvedCount) && m.automaticallyResolvedCount >= 0 &&
          Number.isSafeInteger(m.interpretationPendingCount) && m.interpretationPendingCount >= 0) {
        detail.append(el("p", `주석 자동 확인 ${m.automaticallyResolvedCount}건 · 회계 해석 대기 ${m.interpretationPendingCount}건`));
      }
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
    for (const line of regularCloseDiagnosticLines(r)) detail.append(el("p", line));
    renderEvidence(detail, r);
    renderThesis(detail, r.thesisReview, renderValueScenarios(detail, r.valuationScenarios));
    if (r.recheck) {
      const item = r.recheck;
      detail.append(el("p", `자동 재검토 ${item.checkedOn} · ${recheckTriggers[item.trigger]} · ${recheckOutcomes[item.outcome]}`));
      if (item.resolvedReasons.length) {
        detail.append(el("p", `해소된 보류 사유: ${item.resolvedReasons.map((code) => labels[code] || code).join(" · ")}`));
      }
      if (item.newReasons.length) {
        detail.append(el("p", `새로 확인할 항목: ${item.newReasons.map((code) => labels[code] || code).join(" · ")}`));
      }
      if (item.newReceipts.length) {
        const links = el("div", null, "link-list");
        item.newReceipts.forEach((id, index) => {
          const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${id}`, `재검토 계기 공시 ${index + 1}`);
          if (link) links.append(link);
        });
        detail.append(links);
      }
      if (item.nextCheckOn) detail.append(el("p", `${item.nextCheckOn}부터 재검토 예정`));
    }
    detail.append(el("p", r.status === "held" ? "보류 사유" : "가격 판단", "review-strong"));
    const categorized = renderHold(detail, r.holdDiagnostics);
    if (!categorized) detail.append(el("p", reason(r)));
    if (typeof r.finding === "string" && r.finding) detail.append(el("p", r.finding));
    const shown = new Set(Object.values(r.holdDiagnostics || {}).flat().map((entry) => entry.nextCheck));
    const checks = r.nextChecks.filter((item) => !shown.has(item));
    if (checks.length) {
      detail.append(el("p", "다음에 확인할 자료", "review-strong"));
      const next = el("ul");
      for (const item of checks) next.append(el("li", item));
      detail.append(next);
    }
    const links = el("div", null, "link-list");
    for (const source of r.sources) {
      const item = sourceLink(source, "공식 공시 " + (links.childElementCount + 1));
      if (item) links.append(item);
    }
    if (links.childElementCount) detail.append(links);
  }

  // This affects research order only. Do not change status, prices or release gates.
  function originalWindows(book, feed, code, row, signal) {
    const t=signal.originalMomentum;
    const record=accountingRecord(book,{code,scope:signal.scope,recentReceipt:signal.recentReceipt});
    const info=record?.interimOriginals, docs=info?.documents, api=record?.reportedApi?.value;
    if(!docs || !api || info.name!==row.name || info.executionEnabled!==false || info.usedForValuation!==false ||
       !/^\d{4}-\d{2}-\d{2}$/.test(info.checkedOn) || info.checkedOn<feed.asOf ||
       api.observedOn!==record.reportedApi.source?.observedOn || api.observedOn>feed.asOf ||
       api.basis!=="reportedDartStatementRows" || api.usedForValuation!==false ||
       t?.basis!=="pairedDartIncomeStatements" || t.usedForValuation!==false ||
       t.periodEnd!==api.periodEnd || api.periodEnd!==record.periodEnd || api.scope!==record.scope ||
       !["CFS","OFS"].includes(api.scope) || !["06-30","09-30"].includes(api.periodEnd.slice(5)))return null;
    const earlier=t.earlierYearToDateExcludingQuarter, last=t.latestQuarter;
    for (const [key,side] of [["recent","current"],["prior","prior"]]) {
      const d=docs[key], id=api.receipts?.[key];
      if(!/^\d{14}$/.test(id) || id!==d?.receipt || d.document?.versions?.[0]!==id ||
         !/^[a-f0-9]{64}$/.test(d.document?.sha256) || ![1,1000,1000000].includes(d.unitWon) ||
         id.slice(0,8)>=feed.asOf.replaceAll("-","") ||
         !d.document.link?.startsWith("https://dart.fss.or.kr/report/viewer.do?rcpNo="+id+"&"))return null;
      for(const field of ["salesWon","operatingWon"]){
        const single=d.single?.[field], ytd=d.cumulative?.[field];
        if(!Number.isSafeInteger(single)||!Number.isSafeInteger(ytd)||!api.directPriorMatchedFields?.includes(field) ||
           single!==last?.[side]?.[field] || ytd!==t.yearToDate?.[side]?.[field] ||
           ytd!==api.periods?.[key]?.[field] || ytd!==earlier?.[side]?.[field]+single ||
           (row.accountingFacts && (row.accountingFacts.receipts?.[key]!==id ||
             row.accountingFacts.scope!==api.scope || row.accountingFacts.periodEnd!==api.periodEnd ||
             row.accountingFacts.periods?.[key]?.[field]!==ytd)) ||
           (key==="prior" && (docs.recent.comparisonSingle?.[field]!==single ||
             docs.recent.comparisonCumulative?.[field]!==ytd || api.periods?.directPrior?.[field]!==ytd)))return null;
      }
    }
    return {api,docs,checked:info.checkedOn,cash:info.cashDocuments};
  }

  function cashStatementPair(signal, originals, f){
    const proof=signal.originalCash;
    if(proof?.basis!=="pairedDartCashStatements"||proof.executionEnabled!==false||proof.usedForValuation!==false ||
       !originals || ![null,"flat"].includes(proof.noteMethod)) return null;
    for(const k of ["recent","prior"]){
      const d=originals.cash?.[k], p=proof.periods?.[k], id=f.receipts[k];
      if(!p || !d || p.receipt!==id || d.receipt!==id || d.document?.versions?.[0]!==id ||
         d.document?.sha256!==p.documentSha256 || ![1,1000,1000000].includes(d.unitWon) ||
         !d.document?.link?.startsWith("https://dart.fss.or.kr/report/viewer.do?rcpNo="+id+"&"))return null;
      if(proof.noteMethod==="flat"){
        const note=d.note;
        if(note?.kind!=="flat" || p.intangibleSpendWon!==0 || note.document?.versions?.[0]!==id ||
           !/^[0-9a-f]{64}$/.test(note.document?.sha256)||note.balancesThousand?.length!==2 ||
           !note.balancesThousand.every(t=>t.length===3 && t[0]>0 && t[0]===t[1] && t[1]===t[2]))return null;
      }
      for(const key of ["cfoWon","tangibleSpendWon","intangibleSpendWon","leaseSpendWon"]){
        for(const part of k==="prior"?[k,"directPrior"]:[k]){
          const v=f.periods[part]?.[key];
          if(v!==p[key] && !(v==null && (key==="leaseSpendWon" || (key==="intangibleSpendWon" && proof.noteMethod==="flat"))))return null;
        }
      }
    }
    if(proof.noteMethod==="flat" && !originals.cash.recent.note.balancesThousand[1].every(
       (x,j)=>x===originals.cash.prior.note.balancesThousand[0][j]))return null;
    return proof.periods;
  }

  function persistenceView(feed, book) {
    const proof=book?.growthPersistence, late=feed?.scanFollowup;
    if (book?.schema!==1 || book.executionEnabled!==false || book.usedForValuation!==false ||
        !feed?.companies || feed.executionEnabled!==false || proof?.schema!==1 || proof.executionEnabled!==false ||
        proof.usedForValuation!==false || proof.asOf!==feed.asOf || proof.observedAt!==feed.observedAt ||
        proof.followupAt!==(late?.scanAt??null) || !proof.items) return null;
    const extras=late?supplementalEntries(feed):[];
    if (!extras) return null;
    const rows=[...Object.entries(feed.companies),...extras];
    if (!rows.length || Object.keys(proof.items).length!==rows.length) return null;
    const states={
      recentReversal:["최근 적자 전환","누적치보다 최근 분기 손실을 먼저 확인하세요. 신규 수주가 납품·대금 회수로 이어졌는지 대조할 차례입니다."],
      repeatCashConfirmed:["성장·현금 동반","이익률 상승과 현금 개선이 다음 분기에도 이어지는지, 일회성 이익과 주식 희석이 있는지 확인합니다."],
      cashLag:["현금 전환 둔화","이익 증가와 달리 투자 후 현금액이나 매출 대비 비중이 감소 또는 정체했습니다. 투자 확대와 매출채권·재고 증가를 구분합니다."],
      cashDeficit:["투자 후 현금 적자","영업현금으로 투자·리스 지출을 충당했는지, 확장 중 차입·증자 필요성이 커지는지 확인합니다."],
      marginCheck:["수익성 재확인","매출과 영업이익은 두 구간 모두 증가했지만 이익률은 그렇지 않았습니다. 단가·원가·제품 구성을 확인합니다."],
      documentPending:["공시 영향 미확인","공시 사건과 원문 해석이 끝나기 전에는 현금 개선을 지속 성장으로 분류하지 않습니다."],
      cashPending:["현금 근거 보완","같은 기간 현금흐름표와 투자·리스 지출을 원문으로 대조해야 합니다. 적자로 판정하지 않습니다."],
      turnaround:["최근 흑자 전환","전년 동기 적자여서 이익 증가율을 비교하지 않았습니다. 흑자 지속 여부를 확인합니다."],
      recentOnly:["최근 성장 전환","최근 분기 성장세가 다음 공시에서도 이어지는지 확인합니다."],
      recentBreak:["최근 성장 약화","최근 분기 매출·영업이익의 동반 성장이 확인되지 않았습니다. 누적 실적만으로 판단하지 않습니다."],
    };
    const list=[], pending=[], number=new Intl.NumberFormat("ko-KR",{maximumFractionDigits:1});
    let repeated=0, strong=0, reversal=0, cash=0;
    for (const [code,r] of rows){
      const s=proof.items[code];
      if (s?.state==="notComparable") {
        const cause=proof.originalGaps?.[code];
        const reason=["sourceUnavailable","timeBudget","originalPending"].includes(cause)?"원문 재수집 대기":
          cause==="correctionCheck"?"최신 정정본 확인 필요":
          ["priorOriginalMismatch","otherQuarterMismatch","originalApiMismatch","priorApiMismatch","liveConflict"].includes(cause)?
            "금액 불일치 · 정정 내역과 재작성 주석 확인":"접수번호·재무제표 범위·비교 열 확인 필요";
        pending.push(r.name+" · "+reason);
        continue;
      }
      const original=s?.originalMomentum ? originalWindows(book,feed,code,r,s) : null;
      if (s?.originalMomentum && !original) return null;
      const t=s.originalMomentum??r.thesisReview?.quarterMomentum, f=original?.api??r.accountingFacts, q=t?.latestQuarter;
      if (!Object.hasOwn(states,s?.state) || !momentumEvidenceLine(t,original?"pairedDartIncomeStatements":undefined) || (!original && f?.observedOn!==feed.asOf) || f?.usedForValuation!==false ||
          s.scope!==f.scope || t.scope!==s.scope || s.periodEnd!==t.periodEnd || f.periodEnd!==s.periodEnd ||
          s.recentReceipt!==t.recentReceipt || s.priorReceipt!==t.priorReceipt ||
          s.recentReceipt!==f.receipts?.recent || s.priorReceipt!==f.receipts?.prior ||
          typeof s.slowdown!=="boolean" || typeof s.twoWindows!=="boolean" || typeof s.marginExpandedTwice!=="boolean")return null;
      const money=x=>Number.isSafeInteger(x) && Math.abs(x)<2**53;
      const c=r.discovery?.automaticReview, direct=s.originalCash;
      const pair=direct?cashStatementPair(s,original,f):c?.cashTrend?.periods;
      if(direct && (!pair || s.recentCashWon===null || s.priorCashWon===null))return null;
      const periods=[t.earlierYearToDateExcludingQuarter,q];
      function grew(p){
        return p.current.salesWon>p.prior.salesWon && p.current.operatingWon>p.prior.operatingWon && p.prior.operatingWon>0;
      }
      if(!periods.every(z=>["current","prior"].every(k=>money(z?.[k]?.operatingWon)&&positive(z?.[k]?.salesWon))))return null;
      const [early,last]=periods;
      for(const [k,p] of [["recent","current"],["prior","prior"]]){
        if(!["salesWon","operatingWon"].every(key=>early[p][key]+last[p][key]===f.periods?.[k]?.[key]))return null;
      }
      if(s.twoWindows!==periods.every(grew) ||
         s.marginExpandedTwice!==periods.every(z=>BigInt(z.current.operatingWon)*BigInt(z.prior.salesWon)>
             BigInt(z.prior.operatingWon)*BigInt(z.current.salesWon)) ||
         s.slowdown!==(s.twoWindows && t.operatingGrowthDirection==="lower"))return null;
      if (s.recentCashWon!==null || s.priorCashWon!==null) {
        for (const k of ["recent","prior"]){
          const p=pair?.[k], after=s[k+"CashWon"];
          if(!money(after)||p?.receipt!==f.receipts[k]||p.cashAfterInvestmentAndFinancingLeaseWon!==after ||
             !/^[a-f0-9]{64}$/.test(p.documentSha256) ||
             !["cfoWon","tangibleSpendWon","intangibleSpendWon","leaseSpendWon"].every(col=>
               money(p[col])&&(direct||p[col]===f.periods[k][col])&&(col==="cfoWon"||p[col]>=0)) ||
             (p.constructionWon!=null&&(!direct||!money(p.constructionWon)||p.constructionWon<0)) ||
             p.cfoWon-p.tangibleSpendWon-p.intangibleSpendWon-p.leaseSpendWon-(p.constructionWon??0)!==after)return null;
        }
        cash++;
      }
      let state;
      if(q.prior.operatingWon>0 && q.current.operatingWon<0)state="recentReversal";
      else if(!grew(q))state=q.prior.operatingWon<=0&&q.current.operatingWon>0?"turnaround":"recentBreak";
      else if(!s.twoWindows)state="recentOnly";
      else if(!s.marginExpandedTwice)state="marginCheck";
      else if(s.recentCashWon===null)state="cashPending";
      else if(s.recentCashWon<=0)state="cashDeficit";
      else if(s.recentCashWon<=s.priorCashWon ||
          BigInt(s.recentCashWon)*BigInt(f.periods.prior.salesWon)<=BigInt(s.priorCashWon)*BigInt(f.periods.recent.salesWon))state="cashLag";
      else if(!direct && r.discovery?.sourceEvidenceReady===true && c?.checks?.events===true)state="repeatCashConfirmed";
      else state="documentPending";
      if(state!==s.state)return null;
      if (s.ytdProfitUp!==grew(t.yearToDate))return null;
      if(s.twoWindows)repeated++;
      if(state==="recentReversal")reversal++;
      if(state==="repeatCashConfirmed")strong++;
      const [label,question]=states[state];
      const change=period=>period.operatingProfitGrowthPct===null?
        (period.current.operatingWon<0?"적자 지속":period.current.operatingWon>0?"흑자 전환":"손익분기"):
        number.format(period.operatingProfitGrowthPct)+"%";
      const gap=proof.cashGaps?.[code];
      const conflict=["leaseNoteConflict","leaseCaptionMismatch","leaseBridgeMismatch"].includes(gap);
      const cashNotice=conflict?"리스 지급액 · 전년 분류와 당기 주석 재확인":
        gap==="cashColumnsMismatch"?"전년 원문과 비교 열 불일치":
        gap==="outflowSubtotal"?"현금 유출 소계 불일치":
        gap==="movementChanged"||gap==="intangibleMovement"?"무형자산 주석 변동 재확인":
        gap?"현금흐름표 원문·주석 대조 보류":"투자 후 현금 대조 대기";
      const residual=s.recentCashWon==null?cashNotice:
        "투자 후 현금(전년 동기 → 당기 누적) "+number.format(s.priorCashWon/1e8)+"억 → "+number.format(s.recentCashWon/1e8)+"억원";
      const extraSpend=original?.cash?.recent?.investing?.filter(z=>
        ["투자부동산의취득","사용권자산의취득","연결범위변동으로인한순현금유출"].includes(z[0]) && z[1] && z[1]!=="-")??[];
      const season=Number(s.periodEnd.slice(5,7))/3;
      list.push({code,name:r.name,state,label,question,slowdown:s.slowdown,
        cashFiles:direct||conflict?original?.cash:null,
        cashDetail:direct?("영업현금 "+number.format(pair.recent.cfoWon/1e8)+"억 · 유형 "+number.format(pair.recent.tangibleSpendWon/1e8)+
          "억 · 무형 "+number.format(pair.recent.intangibleSpendWon/1e8)+"억 · 리스 "+number.format(pair.recent.leaseSpendWon/1e8)+"억"+
          (pair.recent.constructionWon!=null?" · 건설중인자산 "+number.format(pair.recent.constructionWon/1e8)+"억 별도 차감":"")+
          (direct.noteMethod==="flat"?" · 무형자산 취득액은 투자활동 합계와 주석 변동표로 0원 추정":"")+
          (extraSpend.length?" · 위 계산에서 제외한 항목: "+extraSpend.map(z=>z[0]+" "+
            number.format(Math.abs(Number(z[1].replace(/[,()]/g,"")))*original.cash.recent.unitWon/1e8)+"억").join(", "):"")):
          conflict?"전년 재무활동 분류가 달라졌고 당기 주석으로도 리스 지급액이 맞지 않아 현금 비교를 보류합니다.":null,
        originals:original?{checked:original.checked,recent:s.recentReceipt,prior:s.priorReceipt}:null,
        text:"영업이익 전년 대비 · 누적 "+change(t.yearToDate)+" / "+(season===3?"상반기":"1분기")+" "+change(early)+
          " → "+season+"분기 단독 "+change(q)+(s.slowdown?" (증가율 둔화)":"")+
          " · "+residual,executionEnabled:false,usedForValuation:false});
    }
    const order=["recentReversal","repeatCashConfirmed","cashDeficit","cashLag","marginCheck","documentPending",
                 "cashPending","recentBreak","turnaround","recentOnly"];
    list.sort((x,y)=>order.indexOf(x.state)-order.indexOf(y.state)||x.code.localeCompare(y.code));
    if(!list.length)return null;
    return {list,repeated,slowing:list.filter(x=>x.slowdown).length,strong,reversal,cash,total:rows.length,missing:rows.length-list.length,
            pending,originals:list.filter(x=>x.originals).length,
            usedForValuation:false,executionEnabled:false};
  }

  function appendWindowSources(target,item){
    if(!item?.originals)return;
    const o=item.originals;
    if(item.cashDetail)target.append(el("p",item.cashDetail));
    const files=item.cashFiles;
    if(files){
      const docs=el("p","현금흐름표 · ");
      for(const [key,label] of [["recent","당기"],["prior","전년"]]){
        if(key==="prior")docs.append(" · ");
        const d=files[key];
        for(const [meta,title] of [[d?.document,label],[d?.note?.document,"주석"]]){
          if(!meta)continue;
          const link=sourceLink(meta.link,title);
          if(link)docs.append(" ",link);
        }
      }
      target.append(docs);
    }
    const line=el("p","손익계산서 3개월·누적 및 전년 비교 열 대조 ("+o.checked+") · ");
    for(const [key,title] of [["recent","당기 원문"],["prior","전년 원문"]]){
      if(key==="prior")line.append(" · ");
      line.append(sourceLink("https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+o[key],title));
    }
    target.append(line);
  }

  function renderPersistence(target,view){
    if(!view)return;
    const box=el("details",null,"detail-group");
    box.append(el("summary",`성장 지속성 · 두 구간 매출·영업이익 증가 ${view.repeated}사 · 이익률·현금 동반 개선 및 공시 대조 ${view.strong}사 · 최근 적자 전환 ${view.reversal}사`));
    const body=el("div",null,"detail-group-body");
    body.append(el("p",`본 검토와 같은 거래일 보충분을 합한 ${view.total}사 중 분기 비교 ${view.list.length}사(공시 원문 보완 ${view.originals}사) · 투자 후 현금 대조 ${view.cash}사 · 분기 비교 자료 부족 ${view.missing}사. 자료 부족은 성장 실패로 세지 않습니다.`));
    for(const message of view.pending)body.append(el("p",message));
    body.append(el("p",`두 구간에 걸쳐 성장한 ${view.repeated}사 중 ${view.slowing}사는 최근 분기 영업이익 증가율이 앞 기간보다 낮습니다. 성장 둔화와 적자 전환을 구분합니다.`));
    body.append(el("p","최근 분기와 그 분기를 뺀 앞 기간을 각각 전년 동기와 비교합니다. 두 기간 매출·영업이익·영업이익률이 함께 늘고, 누적 투자 후 현금이 양수이며 금액과 매출 비중까지 증가했는지 봅니다. 투자 후 현금은 영업현금에서 유형·무형자산 취득과 리스 지급을 뺀 값입니다."));
    body.append(el("p","정기 재검토 순서가 같을 때 적자 전환, 성장·현금 동반 개선 순으로 재확인합니다. 새 공시와 수집 실패 건이 우선입니다. 매수 승인이나 적정가 산정에는 쓰지 않습니다.","review-strong"));
    for(const item of view.list){
      const section=el("details",null,"detail-group");
      section.append(el("summary",item.name+" · "+item.label+(item.slowdown?" · 이익 증가율 둔화":"")));
      const detail=el("div",null,"detail-group-body");
      detail.append(el("p",item.text),el("p",item.question));
      appendWindowSources(detail,item);
      section.append(detail);
      body.append(section);
    }
    box.append(body);
    target.append(box);
  }

  function renderList() {
    const target = document.getElementById("growthReviewRows");
    if (!target) return;
    target.replaceChildren();
    renderObservations(target, observations);
    if (!current) return;
    const healthLines = reviewEvidenceHealthLines(current);
    if (healthLines.length) {
      const audit = el("details", null, "detail-group");
      audit.append(el("summary", healthLines[0]));
      const list = el("ul", null, "detail-group-body");
      for (const line of healthLines.slice(1)) list.append(el("li", line));
      audit.append(list);
      target.append(audit);
    }
    renderValuationWatch(target, current);
    const noteLines = noteContinuityLines(current);
    if (noteLines.length) {
      const audit = el("details", null, "detail-group");
      audit.append(el("summary", noteLines[0]));
      const list = el("ul", null, "detail-group-body");
      for (const line of noteLines.slice(1)) list.append(el("li", line));
      audit.append(list);
      target.append(audit);
    }
    const entryLines = firstEntryLines(current);
    if (entryLines.length) {
      const audit = el("details", null, "detail-group");
      audit.append(el("summary", "첫 매수 가격 관측 · 체결 아님"));
      const list = el("ul", null, "detail-group-body");
      for (const line of entryLines) list.append(el("li", line));
      audit.append(list);
      target.append(audit);
    }
    const timingLines = entryTimingLines(current);
    if (timingLines.length) {
      const audit = el("details", null, "detail-group");
      audit.append(el("summary", "바로 진입 vs 검토 상한 대기 · 시가 관측"));
      const list = el("ul", null, "detail-group-body");
      for (const line of timingLines) list.append(el("li", line));
      audit.append(list);
      target.append(audit);
    }
    const persistence=persistenceView(current,accountingBook);
    renderPersistence(target,persistence);
    const entries = Object.entries(current.companies);
    const supplemental = supplementalEntries(current);
    const filter = document.getElementById("growthReviewFilter").value;
    const watches = new Map(watchedEntries(current));
    const effective = ([code, r]) => r.status === "calculated" && watches.has(code) &&
      !watchSummary(watches.get(code), current.asOf).active ? "held" : r.status;
    const matching = (rows) => rows.filter(row => filter === "all" || effective(row) === filter).sort((a, b) =>
      Number(effective(b) === "calculated") - Number(effective(a) === "calculated") || a[1].name.localeCompare(b[1].name, "ko"));
    const visible = matching(entries);
    function appendRow([code, r]) {
      const row = el("details", null, "review-row");
      row.dataset.code = code;
      const summary = el("summary");
      const group = el("span", null, "review-summary");
      const approved = effective([code, r]) === "calculated";
      group.append(el("span", `${r.name} · ${code}`),
        el("span", approved ? (r.reasonCodes.includes("regularPriceWithinCeiling") ? "가격 기준 이내" : "가격 대기") : "보류",
          approved ? "review-strong" : "review-held"),
        el("span", approved ? `상한 ${price(r.reviewCeilingWon)}` : "현재 가격 미확정"));
      summary.append(group);
      const evidence=persistence?.list.find(item=>item.code===code);
      const body = el("div", null, "review-row-content");
      if(evidence){
        body.append(el("p","성장 지속성 · "+evidence.label,"review-strong"),
          el("p",evidence.text),el("p","확인할 내용 · "+evidence.question));
        appendWindowSources(body,evidence);
      }
      if (watches.has(code) && r.status === "calculated" && !approved) renderWatchDetail(body, watches.get(code), current.asOf);
      else fill(body, r, code);
      row.append(summary, body);
      target.append(row);
    }
    visible.forEach(appendRow);
    const extra = supplemental ? matching(supplemental) : [];
    if (supplemental && (extra.length || filter === "all")) {
      target.append(el("h3", `같은 거래일 새 후보 · ${supplemental.length}종목`));
      extra.forEach(appendRow);
    }
    if (!visible.length && !extra.length) target.append(el("p", "해당 상태의 종목이 없습니다."));
    const calculated = entries.filter(row => effective(row) === "calculated").length;
    document.getElementById("growthReviewCounts").textContent = `${entries.length}종목 · 가격 ${calculated} · 보류 ${entries.length - calculated}`;
  }

  const watchStates = {
    initialVerificationRequired: "기존 근거 확인 대기", unchangedBasis: "기존 가치 근거 유지", recalculated: "가치 재계산 완료",
    recheckRequired: "재검토 필요", detailedReviewHeld: "가격 보류", notMonitoredThisSession: "오늘 확인 차례 대기",
  };
  const watchReasons = {
    quoteUnverified: "당일 정규장 시세 또는 주식수 미확인", financialsUnverified: "비교 재무 미확인",
    growthScreenChanged: "성장 재무 기준 변경", noticeCoverageIncomplete: "공시 목록 확인 미완료",
    newMaterialFilings: "새 중요 공시", initialVerificationRequired: "이전 가격의 근거 재검증 필요",
    financialBasisChanged: "재무 및 보고서 기준 변경", shareBasisChanged: "상장주식수 변동",
    periodicRefreshDue: "정기 원문 재검토 시점 도래", previousReviewUnresolved: "이전 정밀 검토 미해결",
    originalProofUnavailable: "정기 공시 원문 확인 미완료", currentBasisMismatch: "현재 재무·주식 수·가격 근거 불일치",
  };

  function watchedEntries(feed) {
    const book = feed?.valuationWatch;
    if (!book || book.schema !== 1 || book.executionEnabled !== false || book.asOf !== feed.asOf || !book.records) return [];
    return Object.entries(book.records).filter(([code, r]) => /^[A-Z0-9]{6}$/.test(code) && r?.code === code &&
      typeof r.name === "string" && Object.hasOwn(watchStates, r.state));
  }

  function watchSummary(row, session) {
    const active = ["unchangedBasis", "recalculated"].includes(row.state) && row.lastMonitoredOn === session &&
      positive(row.currentReviewCeilingWon) && positive(row.currentCloseWon);
    const label = active ? (row.currentCloseWon <= row.currentReviewCeilingWon ? "검토 상한 이내" : "상한 대기") :
      ["unchangedBasis", "recalculated"].includes(row.state) ? "현재 가격 미확인" : watchStates[row.state];
    const close = row.lastMonitoredOn === session && positive(row.currentCloseWon) ? ` · 종가 ${price(row.currentCloseWon)}` : " · 당일 시세 미확인";
    const value = active ? ` · 현재 상한 ${price(row.currentReviewCeilingWon)}` :
      positive(row.lastApproved?.reviewCeilingWon) ? ` · 과거 상한 ${price(row.lastApproved.reviewCeilingWon)} (현재 효력 미확인)` : "";
    return { active, text: `${row.name} · ${label}${close}${value}` };
  }

  function renderWatchDetail(target, row, session, includeSummary = true, includeScenarios = true, includeOwnHistory = true) {
    const summary = watchSummary(row, session);
    if (includeSummary) target.append(el("p", summary.text));
    if (/^\d{4}-\d{2}-\d{2}$/.test(row.lastApproved?.asOf || "")) {
      target.append(el("p", `마지막 가격 승인 ${row.lastApproved.asOf}${row.lastFullReviewOn ? ` · 정밀 원문 검토 ${row.lastFullReviewOn}` : ""}`));
    }
    if (summary.active && positive(row.currentImprovementScenarioWon)) {
      target.append(el("p", `개선 시나리오 ${price(row.currentImprovementScenarioWon)}`));
    }
    if (summary.active && includeScenarios) renderValueScenarios(target, row.currentValuationScenarios);
    const history = includeOwnHistory && ownMultipleHistoryLine(row.ownMultipleHistory);
    if (history) target.append(el("p", history));
    if (includeOwnHistory) renderIssuerSectorEvidence(target, row.valuationAssumptionSupport);
    if (includeOwnHistory) renderFundamentalHistory(target,row.fundamentalHistorySummary,row.annualCashHistory);
    if (row.normalizedHistoryStatus === "reviewedEvidenceStored") {
      const lines = normalizedHistoryLines(row.normalizedHistorySummary);
      if (lines.length) {
        const group = el("details", null, "detail-group");
        group.append(el("summary", "조정 이익·희석 주식 수 검토 기록"));
        const list = el("ul", null, "detail-group-body");
        for (const line of lines) list.append(el("li", line));
        group.append(list);
        target.append(group);
      }
    }
    const change = row.lastValueChange;
    if (positive(change?.previousCeilingWon) && positive(change.newCeilingWon) && /^\d{4}-\d{2}-\d{2}$/.test(change.asOf)) {
      target.append(el("p", `${change.asOf} 마지막 상한 변경 ${price(change.previousCeilingWon)} → ${price(change.newCeilingWon)}`));
      const triggers = (Array.isArray(change.triggers) ? change.triggers : []).map(v => watchReasons[v]).filter(Boolean);
      if (triggers.length) target.append(el("p", `변경 계기: ${triggers.join(" · ")}`));
    }
    const revision = row.valueRevisionSummary;
    if (row.valueRevisionIdentityVerified === true && revision?.basis === "reviewedValueBasisHistory" && revision.usedForValuation === false && positive(revision.observations) &&
        /^\d{4}-\d{2}-\d{2}$/.test(revision.asOf || "") &&
        [revision.currentCeilingWon, revision.currentUpperWon, revision.currentBaseWon].every(positive)) {
      const components = {earningsOrCashBase: "기준이익", capital: "희석·상환", filingEvidence: "공시 근거", reviewPrice: "가치 범위",
        growth: "성장 가정", multiple: "종료 배수", returnAndCosts: "기간·수익률·비용", cashTax: "세금 가정"};
      const changed = (Array.isArray(revision.changedComponents) ? revision.changedComponents : []).map(k => components[k]).filter(Boolean);
      target.append(el("p", `검증된 가치 근거 기록 ${revision.observations}건 · 마지막 ${revision.asOf} 상한 ${price(revision.currentCeilingWon)}`));
      if (positive(revision.previousCeilingWon) && positive(revision.previousUpperWon) && positive(revision.previousBaseWon)) {
        target.append(el("p", `이전→새 상한 ${price(revision.previousCeilingWon)} → ${price(revision.currentCeilingWon)} · 개선 평가 ${price(revision.previousUpperWon)} → ${price(revision.currentUpperWon)}${changed.length ? ` · 변경 구성: ${changed.join(" · ")}` : ""}`));
      }
    }
    const metrics = row.currentFinancials;
    if (metrics && Number.isFinite(metrics.recentGrowth) && Number.isFinite(metrics.operatingMargin) && row.lastMonitoredOn === session) {
      target.append(el("p", `누적 매출 증가율 ${metrics.recentGrowth.toFixed(1)}% · 영업이익률 ${metrics.operatingMargin.toFixed(1)}%`));
      if ([metrics.sales, metrics.op, metrics.net].every(Number.isFinite)) {
        const amount = v => `${(v / 1e8).toLocaleString("ko-KR", { maximumFractionDigits: 1 })}억원`;
        target.append(el("p", `누적 매출 ${amount(metrics.sales)} · 영업이익 ${amount(metrics.op)} · 순이익 ${amount(metrics.net)}`));
      }
    }
    const reasons = (Array.isArray(row.reasons) ? row.reasons : []).map(v => watchReasons[v]).filter(Boolean);
    if (reasons.length) target.append(el("p", reasons.join(" · ")));
    if (!summary.active && isTextArray(row.latestDetailedReasons) && row.latestDetailedReasons.length) {
      target.append(el("p", reason({ reasonCodes: row.latestDetailedReasons })));
    }
    for (const [receipt, notice] of Object.entries(row.pendingNotices || {}).slice(0, 5)) {
      if (!/^\d{14}$/.test(receipt) || typeof notice?.title !== "string") continue;
      const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receipt}`, notice.title);
      if (link) {
        const p = el("p"); p.append(link);
        if (notice.kind === "business") p.append(document.createTextNode(notice.originalStatus === "capturedForInterpretation" ?
          " · 원문 확보, 영향 해석 대기" : notice.originalStatus === "unavailable" ? " · 원문 수집 실패" : " · 원문 검토 대기"));
        target.append(p);
      }
    }
    if (!summary.active && isTextArray(row.latestNextChecks)) {
      for (const next of row.latestNextChecks.slice(0, 3)) target.append(el("p", next));
    }
    if (row.latestThesis?.evidenceStatus === "observed" && typeof row.latestThesis.businessEvidence === "string") {
      target.append(el("p", `마지막 정밀 검토의 성장 근거: ${row.latestThesis.businessEvidence}`));
    }
    if (row.lastMonitoredOn === session && includeOwnHistory && row.latestThesis && row.currentFinancials?.recentReceipt) {
      const driver = row.latestThesis.reportedGrowthDrivers, requirement = row.latestThesis.businessPriceRequirement;
      const profitCurrent=row.latestThesis.profitBridge?.current?.financial?.receipt===row.currentFinancials.recentReceipt?row.latestThesis.profitBridge:null;
      const currentThesis = { reportedGrowthDrivers: driver?.recentReceipt === row.currentFinancials.recentReceipt ? driver : null, profitBridge:profitCurrent,
        businessPriceRequirement: summary.active && requirement?.recentReceipt === row.currentFinancials.recentReceipt &&
          requirement?.closeWon === row.currentCloseWon && requirement?.reviewedBaseWon === row.currentValuationScenarios?.valuationBaseWon ? requirement : null };
      for (const line of businessGrowthLines(currentThesis)) target.append(el("p", line));
      renderProfitBridge(target,profitCurrent);
      if (row.latestThesis.shareholderGrowth?.current?.receipt===row.currentFinancials.recentReceipt)
        renderShareholderGrowth(target,row.latestThesis.shareholderGrowth);
      if (row.latestThesis.operatingCashDrivers?.current?.receipt===row.currentFinancials.recentReceipt)
        renderOperatingCashDrivers(target,row.latestThesis.operatingCashDrivers);
      if (row.latestThesis.assetEfficiency?.current?.receipt===row.currentFinancials.recentReceipt)
        renderAssetEfficiency(target,row.latestThesis.assetEfficiency,row.latestThesis.assetEfficiencyStatus);
      if (row.latestThesis.customerExposure?.current?.receipt===row.currentFinancials.recentReceipt)
        renderCustomerExposure(target,row.latestThesis.customerExposure,row.latestThesis.customerExposureStatus);
      if (row.latestThesis.segmentProfit?.current?.receipt===row.currentFinancials.recentReceipt)
        renderSegmentProfit(target,row.latestThesis.segmentProfit,row.latestThesis.segmentProfitStatus);
      if (row.latestThesis.researchInvestment?.current?.receipt===row.currentFinancials.recentReceipt)
        renderResearchInvestment(target,row.latestThesis.researchInvestment,row.latestThesis.researchInvestmentStatus);
      const acquisitionCurrent=row.latestThesis.acquisitionEvidence?.current?.receipt===row.currentFinancials.recentReceipt;
      const rosterCurrent=row.latestThesis.scopeRoster?.current?.financial?.receipt===row.currentFinancials.recentReceipt;
      if (acquisitionCurrent||rosterCurrent)
        renderAcquisitionEvidence(target,acquisitionCurrent?row.latestThesis.acquisitionEvidence:null,row.latestThesis.acquisitionEvidenceStatus,
          rosterCurrent?row.latestThesis.scopeRoster:null);
      if (row.latestThesis.businessFilingEvidence?.receipt === row.currentFinancials.recentReceipt) {
        renderBusinessFiling(target, { businessFilingEvidence: row.latestThesis.businessFilingEvidence,
          growthFeasibility: summary.active && currentThesis.businessPriceRequirement ? row.latestThesis.growthFeasibility :
            row.latestThesis.growthFeasibility?.state === "valuationBasisPending" ? row.latestThesis.growthFeasibility : null });
      }
    }
    if (/^\d{4}-\d{2}-\d{2}$/.test(row.latestQuarterMomentum?.asOf || "")) {
      const momentum = momentumEvidenceLine(row.latestQuarterMomentum);
      if (momentum) {
        const p = el("p", `${row.latestQuarterMomentum.asOf} 분기 대조 · ${momentum.text}`);
        const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${momentum.receipt}`, "공시 원문");
        if (link) p.append(document.createTextNode(" · "), link);
        target.append(p);
      }
    }
    if (/^\d{4}-\d{2}-\d{2}$/.test(row.latestCashAnalysis?.asOf || "")) {
      const lines = cashEvidenceLines(row);
      if (lines.length) {
        target.append(el("p", `현금흐름 분석일 ${row.latestCashAnalysis.asOf}`));
        for (const line of lines) {
          const p = el("p", line.text);
          const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${line.receipt}`, "공시 원문");
          if (link) p.append(document.createTextNode(" · "), link);
          target.append(p);
        }
      }
    }
    if (/^\d{4}-\d{2}-\d{2}$/.test(row.latestEarningsCapitalAnalysis?.asOf || "")) {
      const lines = earningsCapitalEvidenceLines(row);
      if (lines.length) {
        target.append(el("p", `손익·희석 분석일 ${row.latestEarningsCapitalAnalysis.asOf}`));
        for (const line of lines) {
          const p = el("p", line.text);
          const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${line.receipt}`, "공시 원문");
          if (link) p.append(document.createTextNode(" · "), link);
          target.append(p);
        }
      }
    }
  }

  function renderValuationWatch(target, feed) {
    const rows = watchedEntries(feed);
    if (!rows.length) return;
    const panel = el("details", null, "detail-group");
    const active = rows.filter(([, row]) => watchSummary(row, feed.asOf).active).length;
    panel.append(el("summary", `매수 검토 가격 지속 추적 · ${rows.length}종목 · 당일 유효 ${active}종목`));
    for (const [, row] of rows.sort((a, b) => a[1].name.localeCompare(b[1].name, "ko"))) {
      const item = el("details", null, "review-row");
      item.append(el("summary", watchSummary(row, feed.asOf).text));
      const detail = el("div", null, "detail-group-body");
      renderWatchDetail(detail, row, feed.asOf, false);
      item.append(detail);
      panel.append(item);
    }
    target.append(panel);
  }

  function noteContinuityLines(feed) {
    const report = feed?.filingNoteContinuity;
    const labels = {
      resumed: "같은 원문에서 이전 위치부터 재개",
      notSelectedThisRun: "이번 회차 재검토 대상 아님",
      receiptNotInCurrentCapture: "이번 수집에서 같은 접수번호 미대조",
      originalUnavailable: "해당 원문 확보 실패",
      documentOrScopeChanged: "원문 또는 회계 범위 변경",
      indexChanged: "읽을 항목 목록 변경",
      checkpointNotRetained: "체크포인트 보존 범위 밖",
      alreadyIndexedThisSession: "같은 거래일에 이미 처리",
      continuityMismatch: "체크포인트 불일치",
    };
    const count = (v) => Number.isSafeInteger(v) && v >= 0;
    if (!report || report.executionEnabled !== false || report.asOf !== feed.asOf ||
        !count(report.remainingItems) || !count(report.indexedItemsThisRun) ||
        !report.states || typeof report.states !== "object" || Array.isArray(report.states)) return [];
    const lines = [`공시 이어읽기 · 이번에 ${won.format(report.indexedItemsThisRun)}개 · 남은 ${won.format(report.remainingItems)}개`];
    if (count(report.remainingIssuers) && count(report.remainingDocuments)) {
      lines.push(`이어읽기 대기: ${won.format(report.remainingIssuers)}개 기업 · ${won.format(report.remainingDocuments)}건 공시`);
      if (positive(report.olderThanRetentionWindowDocuments)) {
        lines.push(`45일 초과 미완료 공시: ${won.format(report.olderThanRetentionWindowDocuments)}건 (기록 유지)`);
      }
    }
    const flow = report.queueFlow;
    if (flow && [flow.previousRemainingItems, flow.resumedItems, flow.indexCompletedDocuments,
      flow.newOrChangedPendingDocuments, flow.newOrChangedPendingItems].every(count) &&
      flow.resumedItems <= flow.previousRemainingItems && flow.indexCompletedDocuments <= report.previouslyOpenDocuments) {
      lines.push(`기존 대기 ${won.format(flow.previousRemainingItems)}개 중 ${won.format(flow.resumedItems)}개 이어읽음 · 색인 완료 ${won.format(flow.indexCompletedDocuments)}건`);
      lines.push(`신규·변경 대기 ${won.format(flow.newOrChangedPendingDocuments)}건 · ${won.format(flow.newOrChangedPendingItems)}개 (회계 해석과 별도)`);
    }
    for (const [state, label] of Object.entries(labels)) {
      if (positive(report.states[state])) lines.push(`${label}: ${report.states[state]}건`);
    }
    const reserved = report.reservedContinuation;
    if (reserved?.clearedForValuation === false && /^[A-Z0-9]{6}$/.test(reserved.code) && /^[0-9]{14}$/.test(reserved.receipt)) {
      if (reserved.state === "resumed" && reserved.priorCheckpointReused === true && count(reserved.previousOffset) &&
          positive(reserved.indexedNow) && count(reserved.remainingUnindexed) &&
          reserved.previousOffset === reserved.indexedBefore && reserved.previousRemaining === reserved.remainingUnindexed + reserved.indexedNow) {
        lines.push(`우선 이어읽기 ${reserved.code} · ${reserved.previousOffset} → ${reserved.previousOffset + reserved.indexedNow}번째 · 남은 ${reserved.remainingUnindexed}개`);
      } else if (reserved.state !== "resumed" && Object.hasOwn(labels, reserved.state)) {
        lines.push(`우선 확인 ${reserved.code} · ${labels[reserved.state]}`);
      }
    }
    return lines;
  }

  function firstEntryLines(feed) {
    const journal = feed?.firstEntryEvidence;
    if (!journal || journal.schema !== 1 || journal.executionEnabled !== false || journal.performanceMeasured !== false ||
        journal.asOf !== feed.asOf || !Array.isArray(journal.cases)) return [];
    const states = {
      waitingForRegularOpen: "다음 정규장 시가 대기", nextRegularOpenUnverified: "정규장 시가 미확인",
      sessionGapNotVerified: "다음 거래일 확인 필요", shareBasisChanged: "상장주식수 변동으로 비교 보류",
      openAboveCeiling: "시가 상한 초과", openAtOrBelowCeiling: "시가 상한 이내",
    };
    const rows = journal.cases.filter((r) => r && typeof r.name === "string" && /^\d{4}-\d{2}-\d{2}$/.test(r.signalDate) &&
      positive(r.closeWon) && positive(r.reviewBasis?.reviewCeilingWon) && Object.hasOwn(states, r.status)).slice(0, 5).map((r) => {
      const opening = positive(r.openingPriceWon) && r.openingIsNotAFill === true ? ` ${price(r.openingPriceWon)}` : "";
      const etf = opening && positive(r.etfOpen?.openWon) ? ` · 지수 ETF 시가 ${price(r.etfOpen.openWon)}` : "";
      return `${r.signalDate} · ${r.name.slice(0, 50)} · 종가 ${price(r.closeWon)} / 상한 ${price(r.reviewBasis.reviewCeilingWon)} · ${states[r.status]}${opening}${etf}`;
    });
    const counts = journal.longTerm;
    if (counts && [counts.archivedCases, counts.verifiedOpeningPairs, counts.dueForThreeYearReview]
      .every((n) => Number.isSafeInteger(n) && n >= 0) && counts.archivedCases >= counts.verifiedOpeningPairs &&
      counts.verifiedOpeningPairs >= counts.dueForThreeYearReview) {
      rows.unshift(`장기 장부 ${counts.archivedCases}건 · 주식·ETF 시가 대조 ${counts.verifiedOpeningPairs}건 · 3년 도래 ${counts.dueForThreeYearReview}건`);
    }
    return rows;
  }

  function reviewEvidenceHealthLines(feed) {
    if (!feed || feed.executionEnabled !== false) return [];
    const packets = [feed.reviewEvidenceHealth, feed.scanFollowup?.reviewEvidenceHealth].filter(Boolean);
    if (!packets.length) return ["정기 실행 자료 점검 · 새 기록 점검 결과 미게시"];
    const count = (v) => Number.isSafeInteger(v) && v >= 0;
    const healthLabel = {checked: "기록 점검 완료", awaitingEvidence: "검증 근거 대기", incomplete: "기록 확인 필요"};
    const outcomes = {recorded: "새 기록", unchangedBasis: "기존 근거 유지", inputUnverified: "입력 미확인", archiveUnverified: "기존 장부 미확인", missingOutcome: "기록 결과 누락"};
    const topicLabel = {normalizedHistory: "조정 이익 장부", valueRevision: "가치 변경 장부"};
    const peerLabel = {awaitingFirstUniverseScan: "선별 전 업종 비교 첫 스캔 대기", awaitingFreshUniverseScan: "새 업종 비교 스캔 대기",
      scanAfterReviewCutoff: "검토 기준일 이후 스캔 · 다음 정기 검토에서 비교", unverifiedSnapshot: "업종 비교 근거 미확인", available: "업종 비교 근거 확보"};
    const lines = [];
    for (const p of packets) {
      if (p.schema !== 1 || p.asOf !== feed.asOf || p.usedForValuation !== false || p.executionEnabled !== false ||
          !["daily","supplement"].includes(p.scope) || !Object.hasOwn(healthLabel, p.status) ||
          ![p.tracked,p.monitored,p.fullReviewRequested,p.fullApproved].every(count) || p.monitored > p.tracked ||
          p.fullApproved > Math.min(p.fullReviewRequested,p.monitored) ||
          !p.recordOutcomes || !p.storedCompanies || !Object.hasOwn(peerLabel,p.peerSnapshot?.state)) continue;
      const valid = Object.keys(topicLabel).every(k => count(p.storedCompanies[k]) && p.storedCompanies[k] <= p.tracked &&
        p.recordOutcomes[k] && Object.entries(p.recordOutcomes[k]).every(([s,n]) => Object.hasOwn(outcomes,s) && count(n)) &&
        Object.values(p.recordOutcomes[k]).reduce((sum,n) => sum+n,0) === p.fullApproved);
      if (!valid) continue;
      lines.push(`${p.scope === "daily" ? "정기" : "추가"} 검토 · ${healthLabel[p.status]} · 추적 ${p.monitored}/${p.tracked}개 · 정밀 검토 요청 ${p.fullReviewRequested}개, 근거 충족 ${p.fullApproved}개`);
      const h = p.holds;
      if (h?.categoriesOverlap === true && count(h.held) &&
          [h.collectionFailure,h.interpretationNeeded,h.confirmedWeakness,h.unclassified].every(n => count(n) && n <= h.held)) {
        lines.push(`보류 ${h.held}개 · 수집 실패 ${h.collectionFailure}개 · 해석 필요 ${h.interpretationNeeded}개 · 확인된 약점 ${h.confirmedWeakness}개 · 미분류 ${h.unclassified}개 (사유 중복 포함)`);
      }
      for (const [topic,label] of Object.entries(topicLabel)) {
        const items = Object.entries(p.recordOutcomes[topic]).filter(([,n]) => n > 0).map(([s,n]) => `${outcomes[s]} ${n}건`);
        lines.push(`${label}: ${items.length ? items.join(" · ") : "이번 기록할 승인 근거 없음"} · 누적 장부 ${p.storedCompanies[topic]}종목`);
      }
      const peer = p.peerSnapshot;
      lines.push(`${peerLabel[peer.state]}${peer.state === "available" && count(peer.eligible) && count(peer.matched) && peer.matched <= peer.eligible ?
        ` · 조회 ${peer.eligible}개 중 대조 ${peer.matched}개` : ""}${count(peer.attachedCompanies) ? ` · 종목 근거 연결 ${peer.attachedCompanies}개` : ""}`);
      for (const gap of (Array.isArray(p.archiveGaps) ? p.archiveGaps : []).slice(0,10)) {
        if (gap && /^[A-Z0-9]{6}$/.test(gap.code) && Object.hasOwn(topicLabel,gap.topic) && Object.hasOwn(outcomes,gap.state)) {
          lines.push(`${gap.code} · ${topicLabel[gap.topic]}: ${outcomes[gap.state]}`);
        }
      }
    }
    if (!lines.length) return ["정기 실행 자료 점검 · 점검 결과 검증 불가"];
    return [`정기 실행 자료 점검 · ${packets.some(p => p.status === "incomplete") ? "기록 확인 필요" : "기록 현황"}`, ...lines];
  }

  function entryTimingLines(feed) {
    const data = feed?.entryTimingComparison;
    const health = feed?.entryTimingHealth;
    const dateLike = (v) => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v);
    const healthStates = { updated: "관측 기록 갱신", checkedNoNewObservations: "점검 완료 · 새 관측 없음",
      incomplete: "점검 일부 미완료", carriedForward: "갱신 실패 · 이전 관측 기록 유지", notAvailable: "비교 기록 미갱신" };
    const healthLines = [];
    if (health && health.asOf === feed.asOf && Object.hasOwn(healthStates, health.status)) {
      const observed = dateLike(health.observationsAsOf) ? ` · 비교 기록 기준 ${health.observationsAsOf}` : "";
      const latest = dateLike(health.latestVerifiedOpenSession) ? ` · 마지막 시가 확인 ${health.latestVerifiedOpenSession}` : "";
      const counts = { verifiedOpen: "시가 확인", openUnverified: "거래일 시가 미확인", marketClosed: "공식 휴장",
        calendarFetchFailed: "달력 수집 실패", calendarFetchRecovered: "달력 재수집 성공",
        calendarRecoveredFromQuote: "정규장 일봉으로 거래일 확인", calendarUnverified: "거래일 달력 미확인", quoteDeferred: "시세 확인 이월" };
      const details = Object.entries(counts).filter(([key]) => positive(health.counts?.[key]))
        .map(([key, label]) => `${label} ${health.counts[key]}건`);
      healthLines.push(`${healthStates[health.status]}${observed}${latest}${details.length ? " · " + details.join(" · ") : ""}`);
    }
    const carried = health?.status === "carriedForward" && healthLines.length && data?.asOf === health.observationsAsOf;
    if (!data || data.schema !== 1 || data.mode !== "sameSignalOpenOnly" || data.executionEnabled !== false ||
        data.performanceMeasured !== false || (!carried && data.asOf !== feed.asOf) || !Array.isArray(data.recent) ||
        !positive(data.waitCalendarDays) || !positive(data.commonHorizonYears) ||
        !Number.isSafeInteger(data.total) || data.total < 0) return healthLines;
    const immediate = { notYetObserved: "다음 정규장 시가 대기", firstOpenUnverified: "다음 정규장 시가 미확인",
      shareBasisChanged: "상장주식 수 변경", calendarUnverified: "다음 거래일 미확인", noTradingSession: "기간 내 거래일 없음" };
    const waiting = { waiting: "관찰 중", shareBasisChanged: "상장주식 수 변경으로 중단",
      windowUnverified: "기간 종료 · 미확인 평일 있음", noQualifyingObservedOpen: "기간 종료 · 관측 시가 상한 초과" };
    const lines = [...healthLines, `${data.total}건 · 최대 ${data.waitCalendarDays}일 관찰 · 공통 평가 ${data.commonHorizonYears}년 · 체결·수익률 미측정`];
    for (const r of data.recent.slice(0, 5)) {
      if (!r || typeof r.name !== "string" || !dateLike(r.signalDate) || !dateLike(r.waitThrough) ||
          !dateLike(r.commonReviewOnOrAfter) || !positive(r.ceilingWon)) continue;
      const a = r.immediate;
      const b = r.waitForCeiling;
      const open = (obs) => dateLike(obs?.session) && positive(obs.openWon) ? `${obs.session} ${price(obs.openWon)}` : null;
      const x = a?.state === "observedOpen" ? open(a) : Object.hasOwn(immediate, a?.state) && immediate[a.state];
      const y = b?.state === "observedOpenAtOrBelowCeiling" && b.openWon <= r.ceilingWon ? open(b) :
        Object.hasOwn(waiting, b?.state) && waiting[b.state];
      if (!x || !y) continue;
      const gapParts = [];
      if (positive(b?.unverifiedCalendarDays)) gapParts.push(`거래일 미확인 ${b.unverifiedCalendarDays}일`);
      if (positive(b?.missingTradingDayQuotes)) gapParts.push(`거래일 시가 미확인 ${b.missingTradingDayQuotes}일`);
      if (positive(b?.confirmedClosedWeekdays)) gapParts.push(`공식 휴장 ${b.confirmedClosedWeekdays}일`);
      if (!gapParts.length && positive(b?.unverifiedWeekdays)) gapParts.push(`휴장·시세 미확인 평일 ${b.unverifiedWeekdays}일 포함`);
      const gaps = gapParts.length ? ` · ${gapParts.join(" · ")}` : "";
      lines.push(`${r.signalDate} · ${r.name.slice(0, 50)} · 상한 ${price(r.ceilingWon)} · 바로: ${x} · 대기: ${y}${gaps} · 평가 예정 ${r.commonReviewOnOrAfter} 이후`);
    }
    return lines;
  }

  const observationRoutes = { salesGrowthOnly: "매출증가율", operatingMarginOnly: "영업이익률" };

  function validateObservations(data) {
    if (!data || data.schema !== 1 || data.mode !== "matchedObservationOnly" || data.executionEnabled !== false) return false;
    if (data.status === "awaitingFirstScan") return data.routes === undefined;
    const { slotsPerRoute: seats, routes, companies, coverage, groups } = data;
    if (!Number.isFinite(Date.parse(data.scanAt)) || !Number.isSafeInteger(seats) || seats < 0 || seats > 10 ||
        !companies || !routes || !coverage || !Number.isSafeInteger(coverage.sampled) || coverage.sampled < 0 ||
        !Number.isSafeInteger(coverage.compared) || coverage.compared < 0 || coverage.compared > coverage.sampled ||
        !Array.isArray(groups) || groups.length !== seats || !groups.every((group, i) =>
          group?.slot === i + 1 && Array.isArray(group.codes) && new Set(group.codes).size >= 2)) return false;
    return Object.keys(observationRoutes).every((route) => Array.isArray(routes[route]) && routes[route].length === seats &&
      new Set(routes[route].map((entry) => entry?.code)).size === seats && routes[route].every((entry, i) => {
        const row = companies[entry?.code];
        return entry?.slot === i + 1 && groups[i].codes.includes(entry.code) && /^[A-Z0-9]{6}$/.test(entry.code) && row?.code === entry.code &&
          typeof row.name === "string" && row.name.length <= 80 && typeof row.industry === "string" &&
          row.industry.length <= 100 && [row.salesGrowthPct, row.operatingMarginPct].every(Number.isFinite) &&
          /^[0-9]{14}$/.test(row.receipt) && row.source === `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${row.receipt}`;
      }));
  }

  function renderObservations(target, data) {
    if (!validateObservations(data)) return;
    const group = el("details", null, "detail-group");
    group.append(el("summary", "별도 관찰 후보 · 매수 기준 미반영"));
    const body = el("div", null, "detail-group-body");
    if (data.status === "awaitingFirstScan") {
      body.append(el("p", "첫 주간 수집 대기"));
    } else {
      body.append(el("p", `${data.scanAt.slice(0, 10)} · 순환 표본 ${data.coverage.sampled}개사 · 공시 대조 ${data.coverage.compared}개사 · 조건별 ${data.slotsPerRoute}자리`));
      for (const [route, label] of Object.entries(observationRoutes)) {
        body.append(el("p", `${label} 상위`, "review-strong"));
        const list = el("ul");
        for (const item of data.routes[route]) {
          const row = data.companies[item.code];
          const rate = route === "salesGrowthOnly" ? row.salesGrowthPct : row.operatingMarginPct;
          const detail = { active: "복합 재무 기준 통과", watch: "복합 기준 관찰",
            annualFail: "복합 진입 기준 미충족", recentFail: "복합 진입 기준 미충족" }[row.compositeStatus] || "복합 기준 자료 미확인";
          const li = el("li", `${row.name} · ${row.industry} · ${label} ${rate}% · ${detail} `);
          const link = sourceLink(row.source, "공시");
          if (link) li.append(link);
          list.append(li);
        }
        if (!data.routes[route].length) list.append(el("li", "이번 표본에 비교 가능한 조합 없음"));
        body.append(list);
      }
    }
    group.append(body);
    target.append(group);
  }

  async function loadObservations(preferRemote) {
    const urls = preferRemote ? [observationRemote, observationFile] : [observationFile, observationRemote];
    for (const url of urls) {
      try {
        const res = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(5000) });
        if (!res.ok) continue;
        const data = await res.json();
        if (validateObservations(data)) return data;
      } catch { /* Observation data is optional. */ }
    }
    return null;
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
    const supplemental = supplementalEntries(current);
    if (supplemental) parts.push(`동일 거래일 스캔 추가 검토 ${supplemental.length}종목`);
    const cb = current.cbEvidenceCoverage;
    if (cb?.usedForValuation === false && Number.isSafeInteger(cb.eligibleCount) && cb.eligibleCount >= 0) {
      parts.push(`CB 후속 대조 대상 ${cb.eligibleCount}종목`);
    }
    const rechecks = current.holdRechecks;
    if (rechecks && Number.isSafeInteger(rechecks.reviewedToday) && Number.isSafeInteger(rechecks.dueDeferred)) {
      parts.push(`보류 재검토 ${rechecks.reviewedToday}종목 · 차례 대기 ${rechecks.dueDeferred}종목`);
      if (positive(rechecks.notCollectedToday)) parts.push(`재검토 자료 미확보 ${rechecks.notCollectedToday}종목`);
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
    const r = current?.companies[target.dataset.code] || supplementalEntries(current)?.find(([code]) => code === target.dataset.code)?.[1];
    const watch = watchedEntries(current).find(([code]) => code === target.dataset.code)?.[1];
    const active = watch && watchSummary(watch, current.asOf).active;
    const summary = watch ? (active ? `매수 검토 가격 · ${price(watch.currentReviewCeilingWon)} 이하` : "매수 검토 가격 · 추적 중") :
      r?.status === "calculated" ? `매수 검토 가격 · ${price(r.reviewCeilingWon)} 이하` : "매수 검토 가격";
    panel.append(el("summary", summary));
    const body = el("div", null, "detail-group-body");
    body.append(el("p", timeLabel(), "review-time"));
    const showPrimary = r && (!watch || active || r.status !== "calculated");
    if (watch) renderWatchDetail(body, watch, current.asOf, true, !(active && scenarioEvidenceLines(r?.valuationScenarios).length), !showPrimary);
    if (showPrimary) fill(body, r, target.dataset.code);
    else if (current && !watch) body.append(el("p", "일일 정밀 검토 목록에 포함되지 않아 가격을 산정하지 않았습니다."));
    panel.append(body);
    target.append(panel);
    const candidate = accountingCandidates.find(c => c.code === target.dataset.code);
    if (candidate && accountingBook) {
      const observation = accountingRecord(accountingBook, candidate);
      const section = el("details", null, "detail-group");
      section.append(el("summary", "정상화 이익·투자 후 현금 검토"));
      const content = el("div", null, "detail-group-body");
      renderAccountingLines(content, observation, candidate);
      section.append(content);
      target.append(section);
    }
  }

  const accountingPath = "data/growth-accounting-evidence.json";
  const accountingAmount = n => Number.isSafeInteger(n) ? (n / 1e8).toLocaleString("ko-KR", { maximumFractionDigits: 2 }) + "억원" : "미확인";
  const accountingFields = { cfoWon: "영업현금", tangibleSpendWon: "유형자산 취득", intangibleSpendWon: "무형자산 취득", leaseSpendWon: "재무활동 리스", cashTaxPaidWon: "납부세금", pretaxWon: "세전이익" };

  function accountingRecord(book, candidate) {
    if (!book || book.schema !== 1 || book.executionEnabled !== false || book.usedForValuation !== false) return null;
    const r = book.records?.[`${candidate.code}:${candidate.scope}:${candidate.recentReceipt}`];
    if (!r || r.usedForValuation !== false || r.summary?.usedForValuation !== false || r.code !== candidate.code || r.scope !== candidate.scope || r.recentReceipt !== candidate.recentReceipt) return null;
    return r;
  }

  function accountingStatus(record, candidate) {
    const s = record?.summary;
    if (!s) return { profit: "공시 대조 대기", normalized: "미확정", cash: "미확인", comparison: "미확인", checks: ["해당 공시번호의 원문과 재무표 대조"] };
    const a = s.reported?.recent || {}, p = s.reported?.priorDirect || {}, c = s.cash?.recent || {}, old = s.cash?.prior || {};
    const n = s.historicalAdjustment;
    const normal = n?.currentApproval === false && n.annualReceipt === candidate.annualReceipt && Number.isSafeInteger(n.periods?.recent?.adjustedOwnerWon) ? n : null;
    const op = Number.isSafeInteger(a.operatingWon) ? accountingAmount(a.operatingWon) : Number.isFinite(candidate.recentOperatingMargin) ? `이익률 ${candidate.recentOperatingMargin}% (선별 자료)` : "미확인";
    let cash = "미확인";
    if (Number.isSafeInteger(c.matchedPostInvestmentWon)) cash = `${accountingAmount(c.matchedPostInvestmentWon)} (원문·재무표 대조)`;
    else if (Number.isSafeInteger(c.originalReplayPostInvestmentWon)) cash = `${accountingAmount(c.originalReplayPostInvestmentWon)} (원문, 일부 재무표 미대조)`;
    else if (Number.isSafeInteger(c.apiPostInvestmentWon)) cash = `${accountingAmount(c.apiPostInvestmentWon)} (재무표만, 원문 미완료)`;
    else if (Number.isSafeInteger(c.upperBoundWon)) cash = `${accountingAmount(c.upperBoundWon)} 이하 (${c.upperBoundBasis === "originalAndApi" ? "확인된 항목 차감" : c.upperBoundBasis === "kindTangibleOnly" ? "유형자산만 차감" : "재무표 일부 차감"})`;
    let comparison = "직접 비교 미확인";
    if (s.directCashComparison && Number.isSafeInteger(s.matchedCashChangeWon)) comparison = `${accountingAmount(old.matchedPostInvestmentWon)} → ${accountingAmount(c.matchedPostInvestmentWon)}`;
    else if (Number.isSafeInteger(s.apiCashChangeWon)) comparison = `${accountingAmount(old.apiPostInvestmentWon)} → ${accountingAmount(c.apiPostInvestmentWon)} (재무표만)`;
    const checks = [];
    if (s.earningsCashQuality?.operatingUpCashDown === true) checks.push("영업이익 증가 · 영업현금 감소");
    if (s.taxPaymentConflict === true) checks.push(taxOutflowConfirmed(record) ?
      "법인세 납부 방향 확인 · 세금 비용의 귀속 별도 검토" : "법인세 납부·환급 부호 불일치: 차액 계산 보류");
    const currentCash = c.matchedPostInvestmentWon ?? c.originalReplayPostInvestmentWon ?? c.apiPostInvestmentWon ?? c.upperBoundWon;
    if (Number.isSafeInteger(currentCash) && currentCash < 0) checks.push("투자 후 현금 적자 또는 적자 상한: 자금 회수 확인");
    if (Number.isSafeInteger(s.matchedCashChangeWon) && s.matchedCashChangeWon < 0 && a.operatingWon > p.operatingWon) checks.push("영업이익 증가에도 투자 후 현금 감소");
    else if (Number.isSafeInteger(s.apiCashChangeWon) && s.apiCashChangeWon < 0 && a.operatingWon > (p.operatingWon ?? s.reported?.priorAsFiled?.operatingWon)) checks.push("보고 영업이익 증가에도 투자 후 현금 감소 (재무표 기준)");
    if (record.kindInterpretation?.value?.decisionChangeCondition) checks.push(record.kindInterpretation.value.decisionChangeCondition);
    if (normal && normal.periods.recent.stressedCashWon < normal.periods.prior.stressedCashWon) checks.push("과거 검토: 조정 이익과 달리 세금 스트레스 후 현금 감소");
    if (!normal) checks.push(s.normalizationNextCheck || "일회성 손익·세후 귀속액 및 반복성 미확정");
    const review=current?.companies?.[record.code];
    const checked=review && cashFollowup(current,accountingBook,record.code,review);
    const proved=new Set(checked?.remaining===0?checked.proof.rows.filter(x=>x.period==="recent").map(x=>x.field):[]);
    const missing=(c.missingMatchedFields||[]).filter(k=>!proved.has(k));
    if(missing.length) checks.push("원문 추가 대조: "+missing.map(k=>accountingFields[k]||k).join(" · "));
    if (!s.directCashComparison) checks.push("전년 동기 직접 비교 확인");
    if (record.earningsNotes?.value?.groups?.derivativeValuation) checks.push("파생상품 평가손익의 헤지 대응·세후 귀속 확인");
    if (record.profitBridge?.value?.comparisonState === "directMismatch") checks.push("손익 비교 원문 불일치 해결");
    return {profit: `${op} / ${accountingAmount(a.ownerWon)}`, normalized: normal ? `${accountingAmount(normal.periods.recent.adjustedOwnerWon)} (과거 ${normal.reviewSession})` : "미확정", cash, comparison, checks};
  }

  function accountingInterpretationLines(r) {
    const lines = [];
    const a = accountingAmount, ctx = r?.businessCashContext?.value?.review || {}, k = r?.kindOperatingContext?.value?.details || {};
    const kind = r?.kindInterpretation?.value;
    if (kind?.officialFinding) lines.push(kind.officialFinding);
    if (ctx.workingCapitalNoteRoundedWon) {
      const w = ctx.workingCapitalNoteRoundedWon;
      lines.push(`운전자본 현금 변화: 매출채권 ${a(w.receivablesWon?.[0])} · 재고 ${a(w.inventoryWon?.[0])} · 매입채무 ${a(w.tradePayablesWon?.[0])}. 신규 채권의 연령과 회수 확인 필요.`);
    }
    if (ctx.selectedOrdersTotal) {
      const t=ctx.selectedOrdersTotal;
      lines.push(`공시 일부 수주 ${a(t.contractWon)} 중 납품 ${a(t.suppliedWon)}, 수금 ${a(t.receivedWon)} (${t.paymentPctOfSelectedContractValue}%). 전체 수주·연체액으로 해석하지 않음.`);
    }
    if (ctx.contractAssetsWonFromCurrentAndPriorYearEnd) lines.push(`계약자산 ${a(ctx.contractAssetsWonFromCurrentAndPriorYearEnd[1])} → ${a(ctx.contractAssetsWonFromCurrentAndPriorYearEnd[0])}. EPC가 매출 증가의 ${ctx.epcShareOfGroupRevenueGrowthPct}%를 설명; 프로젝트 수금·반복 수익 확인.`);
    if (ctx.distributionSharePct != null) lines.push(`유통 경로 집중도 ${ctx.distributionSharePct}% · 3분기 단독 매출 증가율 ${ctx.singleQuarterRevenueGrowthPct}%. 실제 반복 사용 수익 미확인.`);
    if (ctx.dramShareOfRevenueGrowthPct != null) lines.push(`DRAM이 매출 증가의 ${ctx.dramShareOfRevenueGrowthPct}% 설명. HBM 전용 매출 및 반복 주문 금액 미확인.`);
    if (ctx.reagentShareOfReportedRevenuePct != null) lines.push(`시약 매출 비중 ${ctx.reagentShareOfReportedRevenuePct}% · 3분기 영업이익 증가율 ${ctx.singleQuarterOperatingProfitGrowthPct}%. 반복 주문 확인 필요.`);
    if (ctx.orderRollforwardWon?.[0]) lines.push(`보고 수주잔고 ${a(ctx.orderRollforwardWon[1]?.ending)} → ${a(ctx.orderRollforwardWon[0].ending)}. 계약별 수금은 미확인.`);
    if (ctx.phcShareOfGroupSalesIncreasePct != null) lines.push(`PHC 부문이 연결 매출 증가의 ${ctx.phcShareOfGroupSalesIncreasePct}% 설명. 기존 기기 매출 증가율 ${ctx.ottProductRevenueGrowthPct}%; 동일 범위 유기적 성장과 현금 회수 확인.`);
    if (ctx.exportGrowthPct != null) lines.push(`수출 매출 증가율 ${ctx.exportGrowthPct}%. 반복 고객 매출과 판촉비 차감 후 채널별 이익 미확인.`);
    if (ctx.reportedSpecificSalesMilestoneReceivedUsd) lines.push(`공시 마일스톤 ${ctx.reportedSpecificSalesMilestoneReceivedUsd.toLocaleString("ko-KR")}달러 수령. 최종 누적 판매 마일스톤 이후 로열티 개시 조건; 반복 로열티 확인 전 정상 이익에 합산하지 않음.`);
    if (ctx.periodEndBalancesWon?.[0]) lines.push(`재고 ${a(ctx.periodEndBalancesWon[1]?.inventory)} → ${a(ctx.periodEndBalancesWon[0].inventory)}, 채권 ${a(ctx.periodEndBalancesWon[1]?.tradeReceivables)} → ${a(ctx.periodEndBalancesWon[0].tradeReceivables)}. 지역별 수금 미확인.`);
    if (ctx.postQuarterLicenseSpend) { const l=ctx.postQuarterLicenseSpend; lines.push(`보고기간 이후 ${l.date} 기술 도입: 고정 지급 약정 ${l.totalFixedOutlayUsd.toLocaleString("ko-KR")}달러(계약 종결 지급 ${l.paidAtCloseUsd.toLocaleString("ko-KR")}달러). 조건부 지급 및 미래 매출 별도 검증.`); }
    if (k.coreReportedWon) lines.push(`핵심 바이오케미컬 사업 영업이익 ${a(k.coreReportedWon.op?.[1])} → ${a(k.coreReportedWon.op?.[0])}. 다른 부문 손실·투자·세금 적용 후 현금과 구분.`);
    if (k.productRevenueWon && Array.isArray(k.productRevenueWon)) lines.push(`보고 제품 매출 ${a(k.productRevenueWon[1])} → ${a(k.productRevenueWon[0])}. 제품별 이익과 수금 미확인.`);
    if (k.quarterExportSalesIncreaseWon != null) lines.push(`3분기 수출 증가 ${a(k.quarterExportSalesIncreaseWon)} 중 화장품 증가 ${a(k.quarterExportCosmeticsIncreaseWon)}. 의료·화장품 구분 및 반복 수출·마진·현금 회수 확인.`);
    return lines;
  }

  function normalizationLines(r) {
    const s = r?.summary, lines = [], a = accountingAmount;
    const tax = s?.taxCashDifference;
    if (s?.taxPaymentConflict === true) lines.push(taxOutflowConfirmed(r) ?
      "법인세 납부 방향은 영업현금 소계로 확인했습니다. 법인세비용의 귀속이 불명확해 정상화 조정은 보류합니다." :
      "법인세 현금 방향이 원문과 재무표에서 다릅니다. 지급·환급과 비용 차이는 대조 전까지 보류합니다.");
    else if (tax?.usedForValuation === false && [tax.expenseWon,tax.paidNetRefundWon,tax.expenseLessPaidWon].every(Number.isSafeInteger)) {
      const source = {originalAndApi:"원문·재무표 대조",archivedOriginal:"보관 원문",reportedApi:"기존 재무표"};
      const cash = tax.paidNetRefundWon < 0 ? `순환급 ${a(-tax.paidNetRefundWon)}` : `순납부 ${a(tax.paidNetRefundWon)}`;
      lines.push(`법인세비용 ${a(tax.expenseWon)} · ${tax.paidBasis === "reportedApi" ? "재무표상 " : "현금 "}${cash} (${source[tax.paidBasis] || "보고값"}${tax.paidBasis === "reportedApi" ? ", 원문·부호 확인 필요" : ""}) · 비용과 순납부 차이 ${a(tax.expenseLessPaidWon)}. 이 차이는 정상화 조정액이 아닙니다.`);
    }
    const p = r?.priorTaxNote?.value;
    if (p?.usedForValuation === false && p.consolidatedOwnerAdjustmentVerified === false && p.receipt === r.recentReceipt && p.scopes?.CFS?.scope === "CFS" && p.scopes?.OFS?.scope === "OFS") {
      const c=p.scopes.CFS,o=p.scopes.OFS;
      lines.push(`전기 법인세 관련 당기 비용 영향: 연결 ${a(c.priorPeriodTaxExpenseEffectWon)}, 별도 ${a(o.priorPeriodTaxExpenseEffectWon)} (공시 천원 단위). 연결 주주 귀속 조정액은 미확인.`);
      lines.push(`별도 순이익 ${a(o.reportedAttributedNetWon)} → ${a(o.standaloneNetWithoutPriorPeriodTaxWon)}: 위 전기 세금 항목만 되돌린 값. 연결 정상화 이익이 아닙니다.`);
    }
    const finance = r?.profitBridge?.value, amount = finance?.financeDetails?.current?.netGroupsWon?.financialAssetValuation, pre = finance?.periods?.current?.pretaxWon;
    if (Number.isSafeInteger(amount) && amount !== 0 && Number.isSafeInteger(pre) && Number.isSafeInteger(pre-amount)) {
      lines.push(`금융자산 평가 순액 ${a(amount)} · 보고 세전이익 ${a(pre)}에서 해당 항목만 제외한 나머지 ${a(pre-amount)}. 항목별 세금·귀속·반복성은 별도 확인.`);
    }
    const f = r?.reportedSecuritiesCash?.value;
    if (f?.usedForValuation === false && [f.securitiesCashPurchasedWon,f.securitiesCashSoldWon,f.securitiesCashNetOutflowWon,f.securitiesNetMarkWon].every(Number.isSafeInteger)) {
      lines.push(`금융자산 장부 평가 순액 ${a(f.securitiesNetMarkWon)}과 증권 취득 ${a(f.securitiesCashPurchasedWon)}·매각 ${a(f.securitiesCashSoldWon)}에 따른 순유출 ${a(f.securitiesCashNetOutflowWon)}은 별개입니다. 증권 투자 현금은 위 운영 투자 후 현금 계산에 포함되지 않습니다.`);
    }
    return lines;
  }

  function earningsCashLines(record) {
    const q = record?.summary?.earningsCashQuality;
    if (!q || !["asFiledCumulativeKind","reportedDartRows"].includes(q.basis) || q.usedForValuation !== false || q.normalizedVerified !== false) return [];
    const a = accountingAmount, rows = [], d = q.changeWon, b = q.afterTax;
    if (["currentFilingComparative","directPriorApi"].includes(q.comparison) && [d?.operatingWon, d?.cfoWon, d?.salesWon].every(Number.isSafeInteger)) {
      rows.push(`전년 동기 대비 누적 증감(${q.comparison==="directPriorApi"?"전년 재무표 직접 대조":"당기 공시 비교열"}): 매출 ${a(d.salesWon)} · 영업이익 ${a(d.operatingWon)} · 영업현금 ${a(d.cfoWon)}.`);
      const wc=q.operatingCashDriversWon;
      if ([wc?.assetLiabilityEffectWon,wc?.remainingCashChangeWon].every(Number.isSafeInteger) && wc.assetLiabilityEffectWon+wc.remainingCashChangeWon===d.cfoWon) {
        rows.push(`영업현금 증감 원문 대조: 영업자산·부채 변동 영향 ${a(wc.assetLiabilityEffectWon)} + 나머지 영업현금 변화 ${a(wc.remainingCashChangeWon)} = ${a(d.cfoWon)}. 나머지도 정상 현금으로 확정하지 않습니다.`);
      }
    } else if (q.comparison === "reconcilePrior") rows.push("전년 비교 금액이 일치하지 않아 증감 계산을 보류합니다.");
    if (Number.isSafeInteger(q.cfoLessOperatingWon)) rows.push(`영업현금 ${a(q.cfoWon)} · 영업이익과 차이 ${a(q.cfoLessOperatingWon)}. 세금·운전자본·비현금 손익 등이 섞인 차이로 정상화 조정액은 아닙니다.`);
    if (!b || ![b.operatingWon,b.nonOperatingNetWon,b.pretaxWon,b.taxExpenseWon,b.discontinuedWon,b.wholeNetWon,b.minorityWon,b.ownerWon].every(Number.isSafeInteger)
        || b.operatingWon+b.nonOperatingNetWon!==b.pretaxWon || b.pretaxWon-b.taxExpenseWon+b.discontinuedWon!==b.wholeNetWon
        || b.wholeNetWon-b.minorityWon!==b.ownerWon || b.ownerWon!==record.summary.reported?.recent?.ownerWon) return rows;
    const group=record.scope==="CFS", label=group?"연결": "별도";
    rows.push(`${q.basis==="reportedDartRows"?"공시 원문":"KIND"} 누적 손익 대조: 영업이익 ${a(b.operatingWon)} · 영업외 순액 ${a(b.nonOperatingNetWon)} → 세전이익 ${a(b.pretaxWon)} · 법인세비용 ${a(b.taxExpenseWon)}${b.discontinuedWon ? " · 중단영업 세후 "+a(b.discontinuedWon) : ""} → ${label} 순이익 ${a(b.wholeNetWon)}${group ? " · 비지배 귀속 차이 "+a(b.minorityWon)+" → 지배주주 "+a(b.ownerWon) : ""}.`);
    const imp=q.ownerChangeDriversWon;
    if (imp && Number.isSafeInteger(q.ownerChangeWon) && ["operatingWon","nonOperatingNetWon","taxExpenseWon","discontinuedWon","minorityWon"].every(k=>Number.isSafeInteger(imp[k])) && Object.values(imp).reduce((a,v)=>a+v,0)===q.ownerChangeWon) {
      rows.push(`전년 동기 대비 ${group?"지배주주":"별도"} 순이익 증감 ${a(q.ownerChangeWon)}의 구성: 영업 ${a(imp.operatingWon)} · 영업외 ${a(imp.nonOperatingNetWon)} · 세금 효과 ${a(imp.taxExpenseWon)}${imp.discontinuedWon?" · 중단영업 "+a(imp.discontinuedWon):""}${group?" · 귀속 효과 "+a(imp.minorityWon):""}. 각 항목은 순이익 증감에 미친 방향으로 표시합니다.`);
    }
    const percent=x=>(x/100).toLocaleString("ko-KR",{maximumFractionDigits:2})+"%";
    const basis={originalAndApi:"원문·재무표 대조",original:"원문 기준",apiOnly:"재무표, 원문 대조 전"};
    if (b.wholeNetWon>0 && Number.isSafeInteger(q.operatingCashToNetBps)) {
      const post=Number.isSafeInteger(q.postCashToNetBps) && basis[q.postCashBasis] ? ` · 투자 후 현금 / ${label} 순이익 ${percent(q.postCashToNetBps)} (${basis[q.postCashBasis]})` : " · 투자 후 현금 비율은 지출 확인 전까지 보류";
      rows.push(`영업현금 / ${label} 순이익 ${percent(q.operatingCashToNetBps)}${post}. 같은 범위의 보고 수치이며 주주 배당 가능액이 아닙니다.`);
    }
    return rows;
  }

  // Screen-only sensitivity. Never supply reported profit to the approved price model.
  function originalAttribution(r,c) {
    const p=r?.originalAttribution;
    if (!p || !c || p.schema!==1 || p.usedForValuation!==false || p.executionEnabled!==false ||
        !["matched","comparisonConflict"].includes(p.state) || p.code!==c.code || p.code!==r.code ||
        !["CFS","OFS"].includes(p.scope) || r.scope!==p.scope || c.scope!==r.scope || p.periodEnd!==r.periodEnd ||
        p.receipts?.recent!==r.recentReceipt || c.recentReceipt!==r.recentReceipt ||
        p.receipts?.annual!==c.annualReceipt || p.receipts?.prior!==r.summary?.cash?.prior?.receipt ||
        c.annualReceipt!==r.summary?.annualReceipt || !p.differences ||
        (Object.keys(p.differences).length===0)!==(p.state==="matched")) return null;
    const docs=p.documents, year=Number(r.periodEnd.slice(0,4)), ok=Number.isSafeInteger;
    const checks={recent:r.periodEnd,prior:(year-1)+r.periodEnd.slice(4),annual:(year-1)+"-12-31"};
    for(const [key,end] of Object.entries(checks)){
      const d=docs?.[key];
      if(!d || d.periodEnd!==end || d.receipt!==p.receipts[key] || !/^\d{14}$/.test(d.receipt) ||
         !/^[a-f0-9]{64}$/.test(d.sha256) || d.source!=="https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+d.receipt)return null;
    }
    const {quarter:q,current:y,comparative:vs}=docs.recent.periods || {};
    const before=docs.prior.periods?.current, annual=docs.annual.periods?.annual;
    const fits=(x,v)=>["salesWon","operatingWon"].every(k=>ok(x?.[k]) && x[k]===v?.[k]);
    const allocated=x=>positive(x?.salesWon) && ok(x.operatingWon) && ok(x.ownerWon) && ok(x.totalWon) &&
      (x.minorityWon===null || ok(x.minorityWon)) && x.ownerWon+(x.minorityWon??0)===x.totalWon;
    if (![q,y,annual].every(allocated) || !ok(q.pretaxWon) || !fits(y,r.summary.reported?.recent) ||
        y.ownerWon!==r.summary.reported.recent.ownerWon ||
        !fits(annual,r.kindReview?.value?.periods?.annual ?? r.reportedApi?.value?.periods?.annual) ||
        !fits(vs,before) || ["salesWon","operatingWon","ownerWon"].some(k=>
            (r.summary.reported?.priorDirect?.[k]!=null && before?.[k]!==r.summary.reported.priorDirect[k]) ||
            (r.summary.reported?.priorAsFiled?.[k]!=null && vs?.[k]!==r.summary.reported.priorAsFiled[k])) ||
        (p.scope==="OFS" && [q,y,annual,before,vs].some(d=>d?.minorityWon!==null || d?.ownerWon!==d?.totalWon)) ||
        (p.state==="matched" && (!allocated(vs) || !allocated(before) ||
         vs.ownerWon!==before.ownerWon || vs.totalWon!==before.totalWon)) ||
        (r.reportedStatementSnapshot?.value?.singleQuarter &&
          ["salesWon","operatingWon","ownerWon"].some(k=>r.reportedStatementSnapshot.value.singleQuarter[k]!==q[k])))return null;
    return {q,y,annual,before,vs,docs,state:p.state};
  }

  function attributionLines(r,c) {
    const p=r?.originalAttribution;
    if (!p) return [];
    const proof=originalAttribution(r,c);
    if(!proof) return [p.state==="sourceUnavailable"?"DART 원문 조회 실패 · 다음 실행 재시도":"DART 원문 대조 보류 · 정정 여부, 공시 기간, 합계 또는 자료 차이를 확인하세요."];
    const {q,y,vs,before,docs}=proof, a=accountingAmount;
    const lines=[`DART 연결 원문 · ${r.periodEnd} 종료 3개월 매출 ${a(q.salesWon)}, 지배주주 귀속 ${a(q.ownerWon)}, 순이익률 ${(100*q.ownerWon/q.salesWon).toFixed(2)}%.`,
      `분기 전체 순손익 ${a(q.totalWon)} · 지배주주 ${a(q.ownerWon)} · 비지배주주 ${q.minorityWon===null?"공란(전체와 지배주주 동일)":a(q.minorityWon)}. 누적 지배주주 손익 ${a(y.ownerWon)}과 구분했습니다.`];
    if (r.scope==="OFS") return [`DART 별도 원문 · ${r.periodEnd} 종료 3개월 매출 ${a(q.salesWon)}, 순이익 ${a(q.totalWon)}. 별도 누적 순이익 ${a(y.totalWon)}. 연결 손익과 합산하지 않습니다.`];
    if (proof.state==="comparisonConflict") {
      const won=v=>Number.isSafeInteger(v)?v.toLocaleString("ko-KR")+"원":"공란";
      lines.push(`전년 동기 누적 · 당기 비교열 / 전년 원문: 연결 순손익 ${won(vs.totalWon)} / ${won(before.totalWon)} · 지배주주 귀속 ${won(vs.ownerWon)} / ${won(before.ownerWon)} · 비지배지분 ${won(vs.minorityWon)} / ${won(before.minorityWon)}. 전년 비교와 12개월 역산 보류.`);
      if (Number.isSafeInteger(before.minorityWon) && before.totalWon!==before.ownerWon+before.minorityWon)
        lines.push(`전년 원문에서 연결 순손익과 두 귀속액 합계의 차이는 ${won(before.totalWon-before.ownerWon-before.minorityWon)}입니다. 이를 반올림으로 단정하지 않았습니다.`);
      const note=p.noteReconciliation, f=note?.finance, eps=note?.ownerEpsBasisWon;
      const valid=Number.isSafeInteger;
      const changed=before.totalWon-vs.totalWon;
      const periods=["recent","prior","annual"];
      if (note?.state==="classificationSupported" && note.schema===1 && note.statementClearance===false &&
          note.usedForValuation===false && note.executionEnabled===false && f &&
          periods.every(k=>note.receipts?.[k]===docs[k].receipt && note.documents?.[k]?.income?.sha256===docs[k].sha256 &&
            /^[a-f0-9]{64}$/.test(note.documents[k].notes?.sha256)) &&
          ["prior","recent"].every(k=>/^[a-f0-9]{64}$/.test(note.documents[k].equity?.sha256)) &&
          Object.values(f).every(valid) && valid(f.expenseYtdWon) && valid(f.comparativeOtherWon) &&
          changed===f.expenseYtdWon && changed===before.minorityWon && changed===f.cashAddbackWon &&
          changed===before.pretaxWon-vs.pretaxWon && f.cashNetWon===vs.totalWon &&
          eps?.prior?.[1]===before.ownerWon && eps.recent?.[1]===vs.ownerWon &&
          f.comparativeIssueWon+f.comparativeOtherWon===f.comparativeEndWon &&
          note.equity?.prior?.end?.minorityWon===f.comparativeEndWon) {
        lines.push(`표시 차이의 주된 근거: 전년 사업보고서 연결 주석에서 비지배지분을 금융부채로 분류한 사실을 확인했습니다. 전년 동기 누적 연결 순이익 감소액 ${won(changed)}은 전년 비지배주주 귀속분, 당기 비교열 금융부채평가손실 및 현금흐름 조정액과 같습니다. 현금 지출로 다시 차감하지 않습니다.`);
        lines.push(`연결 자본변동표의 전년 동기 말 비지배지분 ${won(f.comparativeEndWon)}은 당기 비교 주석의 비지배지분부채 기말액과 일치합니다. 주석상 전년 말 부채 ${a(f.openingLiabilityWon)} → 당분기 말 ${a(f.endLiabilityWon)}.`);
        if (f.expenseYtdWon!==f.comparativeOtherWon)
          lines.push(`미해소: 부채 변동표의 기타증감 ${won(f.comparativeOtherWon)}과 금융비용 주석 평가손실 ${won(f.expenseYtdWon)}의 차이 ${won(f.expenseYtdWon-f.comparativeOtherWon)}. 두 항목의 정의가 같다고 가정하지 않았습니다.`);
        const comp=docs.recent.periods.priorQuarter;
        lines.push("근거 위치: 각 보고서 III. 재무에 관한 사항 → 연결재무제표 주석(영업외손익·주당손익·금융상품 공정가치), 연결 자본변동표 및 기타 재무에 관한 사항.");
        if (valid(eps.recent[0]) && valid(comp?.ownerWon) && eps.recent[0]!==comp.ownerWon)
          lines.push(`단독 분기 전년 비교열: 손익계산서 귀속액 ${won(comp.ownerWon)} / 주당이익 주석의 귀속액 ${won(eps.recent[0])}. 차이 ${won(comp.ownerWon-eps.recent[0])}.`);
        if (periods.every(k=>note.documents[k].mentionsDiscontinuedBusiness && !note.documents[k].attributionExplanationPending))
          lines.push("대조한 세 보고서에서 별도 본문 정정본을 찾지 못했습니다. 재작성 사유란의 중단영업 설명은 이 귀속 차이에 대한 명시적 해명이 아닙니다.");
        lines.push("부분 해소 · 분류 변경을 뒷받침하는 근거이며 회사가 차액을 모두 해명한 것은 아닙니다. 정정본이나 귀속·부채 변동 대조표를 확인할 때까지 보류합니다.");
      } else if (note) {
        lines.push("연결 주석·자본변동표 확인 대기 · 자료 누락이나 표 구조 차이는 자동 해소하지 않습니다.");
      }
    } else {
      lines.push("당기 누적·전년 동기·전년 연간 손익 대조 완료. 분기 귀속 손익의 확인은 미래 이익의 승인이 아닙니다.");
      if (docs.prior.equity) lines.push("전년 동기 보고서에 순이익 귀속 행이 없어 연결 자본변동표의 누적 순이익을 대조했습니다. 총포괄손익은 사용하지 않았습니다.");
    }
    return lines;
  }

  function salesHurdle(r, c) {
    const s = r?.summary, k = r?.kindReview?.value, api = r?.reportedApi?.value;
    const wait = reason => ({reason, usedForValuation:false, executionEnabled:false});
    if (!c || !s || (!k && !api) || r.usedForValuation !== false || s.usedForValuation !== false ||
        (k && k.usedForValuation !== false) || c.code !== r.code || c.scope !== r.scope ||
        !["CFS","OFS"].includes(c.scope) || c.recentReceipt !== r.recentReceipt ||
        (s.annualReceipt!=null && c.annualReceipt !== s.annualReceipt) || (k && c.annualReceipt !== k.annualReceipt) ||
        ![c.annualReceipt,c.recentReceipt].every(x=>typeof x==="string" && /^\d{14}$/.test(x)) || c.annualReceipt >= c.recentReceipt)
      return wait("동일 범위의 연간·최근 공시 대조 필요");
    const at = typeof c.priceTime==="string" ? c.priceTime.slice(0,10) : "";
    if ((k && !r.periodEnd?.endsWith?.("09-30")) || !/^\d{4}-(?:06-30|09-30)$/.test(r.periodEnd) || c.annualReceipt.slice(0,4)!==r.periodEnd.slice(0,4) ||
        c.recentReceipt.slice(0,4)!==r.periodEnd.slice(0,4) || !/^\d{4}-\d{2}-\d{2}T.*\+09:00$/.test(c.priceTime) ||
        !Number.isFinite(Date.parse(c.priceTime)) || c.recentReceipt.slice(0,8) >= at.replaceAll("-","") ||
        c.annualReceipt.slice(0,8)>=r.periodEnd.replaceAll("-","") || c.recentReceipt.slice(0,8)<=r.periodEnd.replaceAll("-","") ||
        !Number.isSafeInteger(c.marketCap) || c.marketCap<=0 || !positive(c.price))
      return wait("누적 실적과 공시 이후 시가총액 확인 필요");
    if (api && (api.usedForValuation!==false || api.scope!==r.scope || api.periodEnd!==r.periodEnd ||
        api.receipts?.recent!==r.recentReceipt || api.receipts?.annual!==c.annualReceipt))
      return wait("재무표의 기간·공시번호 재확인 필요");
    const reported=s.reported, filed=k?.periods;
    const proof=originalAttribution(r,c);
    if (r.originalAttribution && !proof) return wait("연결 공시 원문과 대조 전 · 성장률 계산 보류");
    if (proof?.state==="comparisonConflict") return wait("전년 보고서와 당기 비교열의 순손익 귀속 기준이 다릅니다.");
    const snap=r.reportedStatementSnapshot?.value;
    if (snap?.annual && (snap.receipt!==r.recentReceipt || snap.scope!==r.scope || snap.periodEnd!==r.periodEnd ||
        snap.usedForValuation!==false || snap.originalVerified!==false || snap.annual.receipt!==c.annualReceipt ||
        snap.annual.periodEnd!==String(Number(r.periodEnd.slice(0,4))-1)+"-12-31" ||
        snap.ownerWon!==reported?.recent?.ownerWon || snap.priorAsFiledOwnerWon!==reported?.priorAsFiled?.ownerWon))
      return wait("보관 재무표와 귀속 이익의 연간·누적 기간 재확인 필요");
    const fields=["salesWon","operatingWon","ownerWon"];
    const annual={}, prior={}, recent={}, trailing={};
    let direct=true;
    for (const field of fields) {
      const a=api?.periods?.annual?.[field] ?? filed?.annual?.[field] ?? snap?.annual?.[field] ?? proof?.annual?.[field];
      const n=reported?.recent?.[field], p=reported?.priorDirect?.[field] ?? proof?.before?.[field] ?? filed?.priorFiled?.[field] ??
        (field==="ownerWon" && snap?.annual ? snap.priorAsFiledOwnerWon : undefined);
      if (field==="ownerWon" && validPriorGap(api)) return wait("전년 동기 귀속 순이익이 당기 비교열과 전년 공시에서 달라 재대조 필요");
      if (![a,n,p].every(Number.isSafeInteger))
        return wait(field==="ownerWon" ? "연간·당기·전년 동기 주주 귀속 이익 확인 필요" : "동일 기간 매출·영업이익 확인 필요");
      if ([[filed?.annual?.[field],a],[filed?.recent?.[field],n],[filed?.priorFiled?.[field],p],
           [api?.periods?.recent?.[field],n],[snap?.annual?.[field],a]].some(([v,expected])=>v!=null && v!==expected))
        return wait("원문과 재무표 간 금액 차이 재확인 필요");
      if (proof && (proof.annual[field]!==a || proof.before[field]!==p || proof.y[field]!==n))
        return wait("공시 원문과 재무표가 불일치합니다.");
      direct &&= !!proof || (Number.isSafeInteger(reported.priorDirect?.[field]) && !snap?.annual);
      annual[field]=a; recent[field]=n; prior[field]=p;
      trailing[field]=a+n-p;
      if (!Number.isSafeInteger(a+n) || !Number.isSafeInteger(trailing[field])) return wait("보고 금액 단위 확인 필요");
    }
    if (![annual,prior,recent,trailing].every(x=>x.salesWon>0) || annual.salesWon<prior.salesWon ||
        annual.ownerWon<=0 || trailing.ownerWon<=0 || trailing.operatingWon<=0)
      return wait("매출 기간 또는 양수 이익 기준 미충족");
    const salesGrowth=recent.salesWon/prior.salesWon-1;
    // The screen rounds to two decimal percentage points. Use it only to detect
    // mixed periods (for example, a single quarter in place of nine months).
    if ([[salesGrowth,c.recentGrowth],[recent.operatingWon/recent.salesWon,c.recentOperatingMargin],
         [annual.operatingWon/annual.salesWon,c.annualOperatingMargin]].some(([ratio,v])=>
           !Number.isFinite(v) || Math.abs(100*ratio-v)>0.00501))
      return wait("선별표와 누적 실적의 기간·금액 대조 필요");
    const margin=trailing.ownerWon/trailing.salesWon, annualMargin=annual.ownerWon/annual.salesWon;
    const operatingChange=trailing.operatingWon/trailing.salesWon-annual.operatingWon/annual.salesWon;
    const years=3, annualReturn=0.12, fee=0.0025;
    const exitValue=c.marketCap*(1+fee)/(1-fee)*(1+annualReturn)**years;
    const cases=[12,15].map(per=>{
      const profit=exitValue/per;
      const requiredSales=Math.ceil(profit/margin), priorMarginSales=Math.ceil(profit/annualMargin);
      const growth=sales=>Math.cbrt(sales/trailing.salesWon)-1;
      return {per,profit:Math.ceil(profit),requiredSales,priorMarginSales,rate:growth(requiredSales),priorRate:growth(priorMarginSales)};
    });
    if (cases.some(x=>![x.profit,x.requiredSales,x.priorMarginSales].every(positive))) return wait("계산 범위 초과");
    const cash=s.directCashComparison===true && s.cash?.annual?.receipt===c.annualReceipt &&
      s.cash?.recent?.receipt===c.recentReceipt && Number.isSafeInteger(s.matchedTrailingCashWon)
      ? s.matchedTrailingCashWon : null;
    return {at,direct,months:r.periodEnd.endsWith("09-30")?9:6,trailing,annual,recent,prior,margin,annualMargin,cases,years,annualReturn,fee,cash,
      salesGrowth,operatingChange,otherChange:margin-annualMargin-operatingChange,
      marginChange:recent.operatingWon/recent.salesWon-prior.operatingWon/prior.salesWon,
      usedForValuation:false,executionEnabled:false};
  }

  const salesPct = x => (100*x).toLocaleString("ko-KR",{maximumFractionDigits:1})+"%";

  function validPriorGap(api) {
    const x=api?.periods?.prior?.ownerWon, y=api?.periods?.directPrior?.ownerWon;
    return Number.isSafeInteger(x) && Number.isSafeInteger(y) && x!==y;
  }

  function marginDurability(r, candidate) {
    const h=salesHurdle(r,candidate);
    const hold = reason=>({label:"판단 보류",lines:[reason],usedForValuation:false,executionEnabled:false});
    if (h.reason) {
      const fallback=hold(h.reason);
      const confirmed=originalAttribution(r,candidate);
      if (confirmed?.state==="comparisonConflict") {
        fallback.label=r.originalAttribution.noteReconciliation?.state==="classificationSupported"
          ? "전년 차이 일부 설명 · 비교 보류" : "당기 원문 확인 · 전년 비교 보류";
        fallback.ownerRate=confirmed.q.ownerWon/confirmed.q.salesWon;
        fallback.lines=["당기 단독 손익은 확인했고 전년 비교 기준은 보류합니다."];
      }
      const k=r?.kindReview?.value, y=k?.periods?.recent, p=k?.periods?.priorFiled;
      const api=r?.reportedApi?.value, d=r?.quarterCheck?.value;
      if (!k || !candidate || r.usedForValuation!==false || r.summary?.usedForValuation!==false ||
          k.usedForValuation!==false || r.code!==candidate.code || r.scope!==candidate.scope ||
          r.recentReceipt!==candidate.recentReceipt || k.annualReceipt!==candidate.annualReceipt ||
          r.periodEnd?.slice?.(5)!=="09-30" || !positive(y?.salesWon) || !positive(p?.salesWon) ||
          ![y.operatingWon,p.operatingWon,y.cfoWon].every(Number.isSafeInteger)) return fallback;
      const lines=fallback.lines;
      const om=v=>(100*v.operatingWon/v.salesWon).toFixed(2)+"%";
      lines.push(`주주 귀속 이익과 별도로 확인한 9개월 영업이익률: 전년 동기 ${om(p)} → 당기 ${om(y)}, 영업현금 ${accountingAmount(y.cfoWon)}.`);
      if (d?.scope===r.scope && d.recentReceipt===r.recentReceipt && d.periodEnd===r.periodEnd &&
          d.usedForValuation===false && positive(d.current?.salesWon) && Number.isSafeInteger(d.current.operatingWon) &&
          d.cumulative?.current?.salesWon===y.salesWon && d.cumulative.current.operatingWon===y.operatingWon)
        lines.push(`3분기 단독 영업이익률 ${om(d.current)}. 영업이익을 주주 귀속 순이익으로 대체하지 않습니다.`);
      if (api?.scope===r.scope && api.receipts?.recent===r.recentReceipt && validPriorGap(api))
        lines.push(`전년 동기 귀속 순이익: 당기 비교열 ${api.periods.prior.ownerWon.toLocaleString("ko-KR")}원 / 전년 보고서 ${api.periods.directPrior.ownerWon.toLocaleString("ko-KR")}원. 차이를 임의로 반올림하지 않습니다.`);
      return fallback;
    }
    const {annual,recent,prior,margin,annualMargin}=h, a=accountingAmount, valid=Number.isSafeInteger;
    const pct=x=>(100*x).toFixed(2)+"%", op=x=>x.operatingWon/x.salesWon;
    const recovery=annualMargin>margin, target=Math.max(margin,annualMargin);
    const goal=recovery?"전년 순이익률 회복":"최근 순이익률 유지";
    const flip=(h.cases[0].rate>0)!==(h.cases[0].priorRate>0);
    const lines=[], checks=[];
    const quarter=h.months===9?"3분기":"2분기";
    const packet = key => {
      const v=r[key]?.value;
      return v?.usedForValuation===false && v.scope===r.scope && v.receipt===r.recentReceipt &&
        v.periodEnd===r.periodEnd && v.source && v.source===r.kindReview?.value?.kindSources?.quarter ? v : null;
    };
    const filed=packet("standaloneQuarter")?.amounts, comparative=packet("comparativeQuarter")?.periods;
    if ((r.standaloneQuarter && !filed) || (r.comparativeQuarter && !comparative))
      return hold("공시 범위·단독 분기 원문 출처 재확인 필요");
    const api=r.quarterCheck?.value;
    const keys=["salesWon","operatingWon"];
    const same=(x,y)=>keys.every(f=>valid(x?.[f]) && x[f]===y?.[f]);
    const direct=api && api.usedForValuation===false && api.scope===r.scope &&
      api.recentReceipt===r.recentReceipt && api.periodEnd===r.periodEnd &&
      /^\d{14}$/.test(api.priorReceipt) && api.priorReceipt<r.recentReceipt &&
      api.priorReceipt===r.quarterCumulative?.value?.priorReceipt &&
      (!r.reportedApi || api.priorReceipt===r.reportedApi.value?.receipts?.prior) &&
      same(api.cumulative?.current,r.quarterCumulative.value.current) &&
      same(api.cumulative?.prior,r.quarterCumulative.value.prior) &&
      same(api.cumulative?.current,recent) && same(api.cumulative?.prior,prior) ? api : null;
    const source=originalAttribution(r,candidate);
    const q=direct?.current || filed || comparative?.current || source?.q;
    const last=direct?.prior || comparative?.prior || source?.docs.recent.periods.priorQuarter;
    if (source && (!same(q,source.q) || !same(last,source.docs.recent.periods.priorQuarter) ||
        [filed,r.originalQuarterProfit?.value].some(v=>v && (v.ownerWon!==source.q.ownerWon || v.pretaxWon!==source.q.pretaxWon))))
      return hold("거래소 원문과 DART 단독 손익 대조 필요");
    if (api && (!direct || !direct.current || !direct.prior)) return hold("같은 접수번호의 단독 분기와 누적 재무표 대조 필요");
    if (q && (![q,filed,comparative?.current].filter(Boolean).every(x=>same(x,q)) ||
        !positive(q.salesWon) || q.salesWon>=recent.salesWon ||
        (last && (!valid(last.operatingWon) || !positive(last.salesWon) || last.salesWon>=prior.salesWon ||
         (comparative && !same(last,comparative.prior))))))
      return hold("분기 매출·영업손익의 원문과 누적 기준을 재확인하세요.");
    if (filed && (!["pretaxWon","taxExpenseWon","discontinuedWon","minorityWon","ownerWon"].every(k=>valid(filed[k])) ||
        filed.pretaxWon-filed.taxExpenseWon+filed.discontinuedWon-filed.minorityWon!==filed.ownerWon))
      return hold("단독 분기 세전·세금·귀속 합계 불일치");
    const bridge=r.profitBridge?.value, original=r.originalQuarterProfit?.value;
    const bridgeMatched=bridge?.periods?.current?.salesWon===recent.salesWon &&
      bridge.periods.current.operatingWon===recent.operatingWon && bridge.periods.current.attributableNetWon===recent.ownerWon;
    if (original && (!bridgeMatched || original.scope!==r.scope || original.receipt!==r.recentReceipt ||
        original.periodEnd!==r.periodEnd || original.usedForValuation!==false || !original.documentSha256 ||
        original.documentSha256!==bridge.documentSha256 || original.cumulativeOwnerWon!==recent.ownerWon ||
        !valid(original.ownerWon) || !valid(original.pretaxWon) || (q && original.operatingWon!==q.operatingWon) ||
        (filed && (filed.ownerWon!==original.ownerWon || filed.pretaxWon!==original.pretaxWon))))
      return hold("단독 분기 손익과 공시 원문이 달라 재확인 필요");
    const snap=r.reportedStatementSnapshot?.value, snapshotQuarter=snap?.singleQuarter;
    if (snapshotQuarter && (!direct || snap.usedForValuation!==false || snap.originalVerified!==false ||
        snap.scope!==r.scope || snap.receipt!==r.recentReceipt || snap.periodEnd!==r.periodEnd ||
        snap.reportCode!==(h.months===9?"11014":"11012") || snap.ownerWon!==recent.ownerWon ||
        snap.priorAsFiledOwnerWon!==prior.ownerWon || !same(snapshotQuarter,q) || !same(snap.priorComparableQuarter,last) ||
        !valid(snapshotQuarter.ownerWon) || !valid(snap.priorComparableQuarter.ownerWon) ||
        (filed && filed.ownerWon!==snapshotQuarter.ownerWon) || (original && original.ownerWon!==snapshotQuarter.ownerWon)))
      return hold("보관 재무표 단독 분기와 원문·누적 실적 재대조 필요");
    const single=filed || (q && original) || source?.q || snapshotQuarter;
    const fourthSales=annual.salesWon-prior.salesWon;
    const required=positive(fourthSales) ? target*(recent.salesWon+fourthSales)-recent.ownerWon : null;
    const neededRate=required===null ? null : required/fourthSales;
    const residual=recent.ownerWon/recent.salesWon-op(recent);
    const neededOp=target-residual;
    const cash=r.summary.cash?.recent;
    const cfo=cash?.receipt===r.recentReceipt ? (cash.matchedAmounts?.cfoWon ?? cash.originalReplayAmounts?.cfoWon ??
      cash.apiAmounts?.cfoWon ?? cash.kindCfoWon) : null;
    const ownerRate=single ? single.ownerWon/single.salesWon : null;
    const opFell=!!(q && last && op(q)<op(last));
    let label="확인 보류";
    if (single && ownerRate<target) {
      label=recovery?"회복 미확인":"최근 수준 미달";
      if (valid(cfo) && cfo<0) label="순이익률 미달 · 영업현금 적자";
      else if (recovery && opFell) label="회복 미확인 · 본업 이익률 하락";
      else if (!recovery && direct && !opFell && op(q)>=op(recent) && single.pretaxWon<q.operatingWon)
        label="영업이익률 지지 · 순이익률 미달";
      else if (!recovery && op(q)<op(recent)) label="최근 수준 미달 · 누적 대비 본업 둔화";
    } else if (single && !snapshotQuarter && recent.ownerWon>0 && direct && op(q)>=op(annual) && !opFell && valid(cfo) && cfo>=recent.ownerWon && h.direct &&
             !r.summary.taxPaymentConflict && single.pretaxWon<=single.operatingWon && single.ownerWon<=single.pretaxWon)
      label=recovery?"회복 근거 일부":"유지 근거 일부";
    else if (q) label=single?"추가 확인":"분기 귀속 이익 미확인";
    if (snapshotQuarter && !filed && !original && !source) label="잠정 · "+label;
    else if (!q) label="분기 귀속 이익 미확인";
    lines.push(`${goal} 기준 ${pct(target)} · ${h.direct?"전년 동기 직접 대조":"공시 비교열 포함"} · ${label}`);
    if (q) {
      const earlier=(recent.operatingWon-q.operatingWon)/(recent.salesWon-q.salesWon);
      lines.push(`영업이익률 ${h.months===9?'상반기':'1분기'} ${pct(earlier)} → ${quarter} 단독 ${pct(op(q))}${last?" (전년 "+quarter+" "+pct(op(last))+")":" (전년 단독 미확인)"}. ${direct?"직접 대조":"공시 원문 기준"}.`);
      if (opFell) checks.push("전년 동기보다 낮은 영업이익률이 다시 개선되는지");
    } else checks.push("단독 분기 매출과 영업이익");
    if (snapshotQuarter && !filed && !original && !source) {
      const prev=snap.priorComparableQuarter;
      lines.push(`보관 OpenDART 재무표 기준 ${quarter} 지배주주 귀속 순이익 ${a(single.ownerWon)} / 매출 ${a(q.salesWon)}, 순이익률 ${pct(ownerRate)} (전년 동기 비교열 ${pct(prev.ownerWon/prev.salesWon)}). 누적 금액과 분리한 단독 분기이며 원문 귀속 대조 전입니다.`);
      checks.push("원문 지배주주·비지배주주 손익 합계 대조");
    } else if (single) {
      const gap=single.pretaxWon-single.operatingWon;
      lines.push(`${quarter} 주주 귀속 순이익률 ${pct(ownerRate)} · 영업이익 ${a(q.operatingWon)} → 세전 ${a(single.pretaxWon)} (차이 ${a(gap)}) → 주주 귀속 ${a(single.ownerWon)}.`);
      if (gap<0) checks.push("영업이익에서 세전이익까지의 차이가 줄어드는지");
      if (single.ownerWon>single.pretaxWon) checks.push("세금 효과와 비지배주주 귀속이 반복되는지");
      const lastGap=ownerRate-op(q);
      lines.push(`최근 분기의 영업외손익·세금·귀속 효과가 매출 대비 그대로라면 필요한 영업이익률은 ${pct(target-lastGap)}입니다. 한 분기의 이례적 손익까지 반복하는 가정입니다.`);
    } else checks.push("최근 단독 분기 주주 귀속 손익");
    lines.push(`${h.months}개월 영업이익률 ${pct(op(recent))}. 영업이익과 귀속 순이익 간 차이가 매출 대비 같은 수준이면 목표 순이익률에 필요한 영업이익률은 ${pct(neededOp)}입니다.`);
    if (neededRate!==null) {
      const end=h.months===9?"4분기":"하반기";
      const previousEnd=(annual.ownerWon-prior.ownerWon)/fourthSales;
      lines.push(`${end} 매출이 전년 동기와 같은 ${a(fourthSales)}이라면 올해 연간 기준을 맞추기 위한 ${end} 귀속 순이익은 ${a(Math.ceil(required))} (필요 순이익률 ${pct(neededRate)}, 전년 동기 ${pct(previousEnd)}). 매출 가정이며 실적 전망은 아닙니다.`);
    }
    if (valid(cfo)) {
      lines.push(`${h.months}개월 영업현금 ${a(cfo)} / 귀속 이익 ${a(recent.ownerWon)}. 연결 현금과 지배주주 몫은 범위가 다를 수 있습니다.`);
      if (cfo<recent.ownerWon) checks.push("영업현금이 이익을 따라오는지");
    } else checks.push("영업현금 대조");
    const groups=bridge?.financeDetails?.current?.netGroupsWon;
    if (groups && bridgeMatched && bridge.comparisonState!=="directMismatch") {
      const items={reportedFairValueAssetSource:"공정가치 금융자산 관련",financialAssetValuation:"금융자산 평가",foreignExchange:"외환·환산",derivatives:"파생상품"};
      for (const [key,title] of Object.entries(items)) if (valid(groups[key]) && groups[key]!==0) {
        const quarter=bridge.financeDetails.quarter?.netGroupsWon?.[key];
        lines.push(`${title} 순손익: ${h.months}개월 ${a(groups[key])}${valid(quarter)?" (이 중 "+quarter+" "+a(quarter)+")":""}. 세전이며 헤지 대응과 세후 귀속이 미확인돼 이익에서 가감하지 않았습니다.`);
        checks.push(title+" 손익의 반복 여부");
      }
    }
    const drivers=r.cashDrivers?.value, notes=drivers?.currentAmounts?.namedOperatingCashEffectsWon;
    if (drivers?.scope===r.scope && drivers.receipt===r.recentReceipt && drivers.periodEnd===r.periodEnd &&
        valid(cfo) && drivers.currentAmounts?.cfoWon===cfo && valid(notes?.receivables) && valid(notes?.inventory)) {
      lines.push(`채권과 재고의 ${h.months}개월 현금 효과: ${a(notes.receivables)}, ${a(notes.inventory)}. 영업현금에 이미 포함됐습니다.`);
      if (notes.receivables<0 || notes.inventory<0) checks.push("채권 회수와 재고 판매");
    }
    const business=r.businessCashContext?.value, ctx=business?.review;
    if (business?.usedForValuation===false && business.sources?.receipt===r.recentReceipt &&
        business.sources?.current===r.kindReview?.value?.kindSources?.quarter && ctx) {
      if (Number.isFinite(ctx.epcShareOfGroupRevenueGrowthPct)) {
        lines.push(`EPC가 그룹 매출 증가액의 ${ctx.epcShareOfGroupRevenueGrowthPct}%를 설명합니다. 공사 진행률에 따른 이익과 반복 매출은 구분해야 합니다.`);
        checks.push("공사대금 회수와 후속 외부 수주");
      }
      const w=ctx.workingCapitalNoteRoundedWon;
      if (valid(w?.receivablesWon?.[0]) && valid(w?.inventoryWon?.[0])) {
        lines.push(`9개월 채권·재고의 현금 효과 ${a(w.receivablesWon[0])} / ${a(w.inventoryWon[0])}. 잔액이나 손실액이 아닙니다.`);
        checks.push("채권 회수와 재고 판매");
      }
      if (ctx.cashCollectedByRegionWon===null) checks.push("지역별 매출 증가분의 실제 수금");
    }
    if (r.summary.taxPaymentConflict && !taxOutflowConfirmed(r)) checks.push("현금 세금 부호 대조");
    lines.push("다음 공시: "+[...new Set([...checks,"같은 범위의 분기 이익률 재확인"])].join(" · "));
    lines.push("단기 실적과 현금 근거의 대조입니다. 계절성·영업외손익·세율이 바뀔 수 있어 3년 지속이나 회복을 확정하지 않습니다.");
    return {label,goal,target,flip,lines,neededRate,required,ownerRate,quarterOperating:q?op(q):null,neededOp,cfo,opFell,usedForValuation:false,executionEnabled:false};
  }
  function marginFollowup(r,c) {
    if (!r || !c || r.usedForValuation!==false || r.scope!==c.scope || r.code!==c.code ||
        c.recentReceipt!==r.recentReceipt || r.periodEnd?.slice?.(5)!=="09-30" ||
        r.summary?.annualReceipt!==c.annualReceipt || r.kindReview?.value?.annualReceipt!==c.annualReceipt ||
        r.kindReview.value.usedForValuation!==false || r.summary.usedForValuation!==false) return [];
    const src=r.kindReview.value.kindSources?.quarter, issue=r.quarterAttributionGap?.value;
    if (!issue || !src || issue.source!==src || issue.scope!==r.scope || issue.periodEnd!==r.periodEnd ||
        issue.receipt!==r.recentReceipt || issue.usedForValuation!==false) return [];
    const why={ownerMissing:"주주 귀속액을 따로 식별하지 못함",attributionMismatch:"전체 순손익과 지배·비지배주주 합계 불일치",
      netCaptionUnmatched:"순손익 행을 기존 추출기가 식별하지 못함"};
    const lines=originalAttribution(r,c) ? [] : ["기존 공시 검토에서 "+(why[issue.reason] || "손익표 대조 미완료")+". 연결 전체 순이익으로 대체하지 않았습니다."];
    const part=r.kindOperatingContext?.value;
    const d=part?.source===src ? part?.details : null;
    const y=r.kindReview.value.periods?.recent, p=r.kindReview.value.periods?.priorFiled, a=accountingAmount;
    if (!positive(y?.salesWon) || !positive(p?.salesWon) || !Number.isSafeInteger(y.operatingWon)) return lines;
    if (Number.isSafeInteger(d?.investmentOpWon) && Number.isSafeInteger(d?.coreReportedWon?.op?.[0]) &&
        d.coreReportedWon.op[0]+d.investmentOpWon===y.operatingWon && y.operatingWon>0)
      lines.push(`투자 부문이 영업이익의 ${(100*d.investmentOpWon/y.operatingWon).toFixed(2)}%. 그 외 보고 영업이익 ${a(d.coreReportedWon.op[0])}. 투자 평가·회수와 제조 이익의 반복성을 분리해야 합니다.`);
    if (positive(d?.upfrontAndMilestoneRevenueWon) && Number.isSafeInteger(d.reportedRoyaltyRevenueWon) &&
        d.reportedRoyaltyRevenueWon>=0 && d.upfrontAndMilestoneRevenueWon+d.reportedRoyaltyRevenueWon<=y.salesWon) {
      const left=y.salesWon-d.upfrontAndMilestoneRevenueWon;
      lines.push(`선급·마일스톤 ${a(d.upfrontAndMilestoneRevenueWon)}을 빼면 9개월 매출은 ${a(left)}입니다. 이 중 보고 로열티는 ${a(d.reportedRoyaltyRevenueWon)}. 나머지 전부를 반복 매출로 간주하지 않습니다.`);
    }
    if (Number.isSafeInteger(y.cfoWon) && y.operatingWon>0 && y.cfoWon<0)
      lines.push(`9개월 영업이익 ${a(y.operatingWon)}에도 영업현금은 ${a(y.cfoWon)}입니다. 매출 회수와 재고·매입대금 흐름을 확인하기 전까지 이익의 현금 전환을 인정하지 않습니다.`);
    const core=d?.coreReportedWon, added=d?.newReportedSegmentsWon;
    if (positive(core?.sales?.[0]) && positive(core.sales[1]) && positive(added?.sales?.[0]) &&
        core.sales[0]+added.sales[0]===y.salesWon && core.sales[1]+added.sales[1]===p.salesWon &&
        core.op?.[0]+added.op?.[0]===y.operatingWon && core.op?.[1]+added.op?.[1]===p.operatingWon)
      lines.push(`신규 보고 부문 매출 ${a(added.sales[0])} · 영업이익 ${a(added.op[0])}. 기존 보고 부문 매출 ${a(core.sales[1])} → ${a(core.sales[0])}. 기존 부문 기준 성장도 연결 범위 변화 여부를 확인해야 합니다.`);
    const k=r.kindInterpretation?.value;
    if (k?.source===src && k.officialFinding) lines.push("기존 원문 검토 메모: "+k.officialFinding);
    if (k?.source===src && k.decisionChangeCondition) lines.push("다음 확인: "+k.decisionChangeCondition);
    return lines;
  }

  function hurdleLines(h, candidate) {
    if (h.reason) return ["가격이 요구하는 성장률 계산 보류: "+h.reason];
    const a=accountingAmount, t=h.trailing;
    const lines=[
      `선별 시세 ${h.at} · ${price(candidate.price)} · 시가총액 ${a(candidate.marketCap)}. 최근 12개월은 전년 연간 + 당기 ${h.months}개월 - 전년 동기 (${h.direct?"전년 동기 직접 대조":"당기 공시 비교열 포함 · 잠정"}).`,
      `최근 12개월 매출 ${a(t.salesWon)} · 영업이익 ${a(t.operatingWon)} · ${candidate.scope==="CFS"?"지배주주":"별도"} 순이익 ${a(t.ownerWon)}. ${h.months}개월 매출은 전년 동기 대비 ${salesPct(h.salesGrowth)}, 영업이익률은 ${(100*h.marginChange).toFixed(2)}%p 변화.`,
      `전년 연간 대비 최근 12개월 순이익률 변화 ${((h.margin-h.annualMargin)*100).toFixed(2)}%p = 영업이익률 변화 ${(100*h.operatingChange).toFixed(2)}%p + 영업외·세금·귀속 등 나머지 영향 ${(100*h.otherChange).toFixed(2)}%p (반올림).`,
      `${h.years}년간 연 ${salesPct(h.annualReturn)} 수익을 가정했을 때 필요한 실적입니다. 매수·매도 비용 각 ${h.fee*100}%, 주식 수 고정, 배당 제외. 종료 PER은 비교 가정이며 적정 배수가 아닙니다.`
    ];
    for (const x of h.cases) lines.push(`종료 PER ${x.per}배: ${h.years}년 뒤 순이익 ${a(x.profit)} 필요. 최근 12개월 순이익률 ${salesPct(h.margin)} 유지 시 매출 ${a(x.requiredSales)} (연 ${salesPct(x.rate)}), 전년 연간 순이익률 ${salesPct(h.annualMargin)} 적용 시 ${a(x.priorMarginSales)} (연 ${salesPct(x.priorRate)}).`);
    if ((h.cases[0].rate>0) !== (h.cases[0].priorRate>0))
      lines.push("종료 PER 12배에서 이익률 가정에 따라 매출 증가 필요 여부가 바뀝니다. " +
        (h.margin>h.annualMargin ? "최근 이익률 상승이 본업에서 반복될 수 있는지 확인하세요." : "전년 수준으로 이익률이 회복되지 않아도 필요한 매출을 확보할 수 있는지 확인하세요."));

    if (h.cash!=null) lines.push(`같은 12개월 투자 후 현금 ${a(h.cash)}. 주주에게 배분 가능한 현금은 아닙니다.`);
    lines.push("보고 이익 기준이라 일회성 손익과 세금 효과가 포함됩니다. 음수 성장률은 가정상 매출 감소 여지를 뜻하며, 저평가나 미래 성장의 증거가 아닙니다. 희석과 이익의 반복성을 검증하기 전이므로 매수 가격에 반영하지 않습니다.");
    return lines;
  }

  function taxOutflowConfirmed(row) {
    const e=row?.screenRecheck, refs=e?.receipts, docs=e?.documents;
    if(e?.taxSign!=="paymentConfirmedApiUsesFlowSign" || e.executionEnabled!==false || e.usedForValuation!==false ||
       e.code!==row.code || e.scope!==row.scope || e.periodEnd!==row.periodEnd || !refs || !docs ||
       refs.recent!==row.recentReceipt || refs.prior!==row.summary?.cash?.prior?.receipt || refs.annual!==row.summary?.annualReceipt) return false;
    const now=docs.recent?.values, prior=docs.prior?.values, comp=docs.recent?.comparison;
    return [now,prior,comp].every(a=>Array.isArray(a?.taxBridgeWon) && a.taxBridgeWon.length===4 &&
      a.taxBridgeWon.every(Number.isSafeInteger) && a.taxFlowWon<0 && a.taxBridgeWon[3]===a.taxFlowWon &&
      a.taxBridgeWon.reduce((x,y)=>x+y,0)===a.cfoWon) && comp.taxFlowWon===prior.taxFlowWon &&
      ["recent","prior"].every(p=>docs[p].receipt===refs[p] && docs[p].values.taxFlowWon===row.summary.cash[p]?.apiAmounts?.cashTaxPaidWon &&
        docs[p].values.cfoWon===row.summary.cash[p]?.apiAmounts?.cfoWon);
  }

  function recheckEvidence(r,c) {
    const e=r?.screenRecheck, prior=r?.summary?.cash?.prior?.receipt;
    if (!e || !c || e.schema!==1 || e.executionEnabled!==false || e.usedForValuation!==false ||
        e.code!==r.code || r.code!==c.code || e.scope!==r.scope || c.scope!==r.scope ||
        e.periodEnd!==r.periodEnd || e.receipts?.recent!==c.recentReceipt || r.recentReceipt!==c.recentReceipt ||
        e.receipts?.annual!==c.annualReceipt || e.receipts?.prior!==prior || !e.documents || !Number.isFinite(Date.parse(e.screenAt)) ||
        !["verified","missing","conflicts"].every(k=>Array.isArray(e[k]))) return null;
    for (const k of ["recent","prior"]) {
      const d=e.documents[k], end=k==="recent"?r.periodEnd:(Number(r.periodEnd.slice(0,4))-1)+r.periodEnd.slice(4);
      if (!d || d.periodEnd!==end || d.receipt!==e.receipts[k] || !/^\d{14}$/.test(d.receipt) ||
          !d.values || !Number.isSafeInteger(d.values.cfoWon) || (k==="recent" && !Number.isSafeInteger(d.comparison?.cfoWon)) ||
          d.source!=="https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+d.receipt || !/^[a-f0-9]{64}$/.test(d.sha256) ||
          ![1,1000,1000000].includes(d.unitWon) || !Array.isArray(d.versions) || d.versions[0]!==d.receipt ||
          d.versions.some(n=>!/^\d{14}$/.test(n) || n>d.receipt) || d.corrected!==(d.versions.length>1)) return null;
    }
    const {recent,prior:p}=e.documents;
    if (!e.verified.every(k=>Number.isSafeInteger(recent.values?.[k]) && Number.isSafeInteger(p.values?.[k]) &&
        recent.comparison?.[k]===p.values[k] && !e.conflicts.includes(k) && !e.missing.includes(k))) return null;
    return e;
  }

  function recheckLines(r,c) {
    const e=recheckEvidence(r,c);
    if(!e) return r?.screenRecheck ? [r.screenRecheck.issue==="correctionCheck" ?
      "정정 여부 보류 · 최신 정정 보고서 접수번호가 선별표와 일치하는지 확인 후 다시 대조합니다." :
      "원문 대조 보류 · 접수번호, 기간, 표 구조와 정정본 수집 상태 재확인"] : [];
    const {recent,prior}=e.documents, lines=[], a=accountingAmount;
    const fields=ks=>ks.map(k=>k==="taxFlowWon"?"법인세 현금":accountingFields[k]).filter(Boolean).join(", ");
    if (e.incomeState==="matched" && originalAttribution(r,c)?.state==="matched") lines.push("손익 원문 일치 · 당기와 전년 동기, 직전 연간 대조");
    else if(e.incomeState==="sourceUnavailable") lines.push("손익 원문 수집 실패 · 다음 실행 재조회");
    else if (["priorQuarterConflict","priorPeriodConflict"].includes(e.incomeIssue)) {
      const now=e.pendingIncome?.recent, prev=e.pendingIncome?.prior;
      const units={1:"원",1000:"천원",1000000:"백만원"};
      const x=now?.periods?.comparative?.salesWon, y=prev?.periods?.current?.salesWon;
      lines.push("손익 보류 · 전년 원문과 당기 비교열 차이. 원 단위 명세와 정정 내역 확인 필요.");
      if (Number.isSafeInteger(x) && Number.isSafeInteger(y) && x!==y && units[now.unitWon] && units[prev.unitWon])
        lines.push(`전년 누적 매출: 비교열(${units[now.unitWon]})과 전년 보고서(${units[prev.unitWon]}) 차이 ${(x-y).toLocaleString("ko-KR")}원. 반올림으로 단정하지 않습니다.`);
    } else if (e.incomeIssue==="unreadableAmount") lines.push("손익 보류 · 손익 귀속 행과 정정 여부, 자본변동표·주당이익 주석 재확인 필요.");
    else lines.push("손익 보류 · 접수번호, 정정본, 회계 범위와 금액 재대조 필요.");
    const check=e.allocationSupport;
    if (check?.statementClearance===false && check.equityOwnerWon===check.epsBasisWon && check.minorityRowWon===check.epsBasisWon &&
        Number.isSafeInteger(check.epsBasisWon) && ["equity","notes","income"].every(k=>/^[a-f0-9]{64}$/.test(check[k]?.sha256)))
      lines.push("부분 확인 · 전년 누적 "+a(check.epsBasisWon)+"은 자본변동표의 지배주주 손익, 기본주당이익 주석 및 당기 비교열과 같습니다. 전년 손익표는 비지배지분에 표시해 정정 전까지 귀속 판단 보류.");
    const corrected=[recent,prior,r.originalAttribution?.documents?.annual].filter(d=>d?.corrected && d.versions?.length>1);
    if (corrected.length) lines.push("정정본 대조: "+corrected.map(d=>d.versions.at(-1)+" → "+d.receipt).join(" · "));
    if(e.verified.length) lines.push("현금흐름표 당기·전년 비교열과 전년 원문 대조: "+fields(e.verified)+".");
    if(Object.keys(recent.values).some(k=>k.endsWith("OutflowChecked"))) lines.push("양수로 표시된 지출은 지출 명세 합계가 음수 유출 소계와 정확히 일치할 때만 차감했습니다.");
    if(e.conflicts.includes("cfoWon") && Number.isSafeInteger(recent.comparison.cfoWon) && Number.isSafeInteger(prior.values.cfoWon) &&
        recent.comparison.cfoWon!==prior.values.cfoWon) lines.push("전년 영업현금 차이 "+(recent.comparison.cfoWon-prior.values.cfoWon).toLocaleString("ko-KR")+"원 · 당기 비교열에서 전년 원문을 뺀 값입니다.");
    const net=v=>v.cfoWon-v.tangibleSpendWon-v.intangibleSpendWon-v.leaseSpendWon;
    if (["cfoWon","tangibleSpendWon","intangibleSpendWon","leaseSpendWon"].every(k=>e.verified.includes(k)) &&
        Number.isSafeInteger(e.afterSpendWon) && Number.isSafeInteger(e.priorAfterSpendWon) &&
        net(recent.values)===e.afterSpendWon && net(prior.values)===e.priorAfterSpendWon)
      lines.push("영업현금에서 유형·무형 취득과 리스 지급을 차감한 누적 잔액: 전년 "+a(e.priorAfterSpendWon)+" → 당기 "+a(e.afterSpendWon)+". 정상화 현금 확정과는 별개입니다.");
    if (e.taxSign && [recent.values,recent.comparison,prior.values].every(v=>Array.isArray(v.taxBridgeWon) &&
        v.taxBridgeWon.length===4 && v.taxBridgeWon.every(Number.isSafeInteger) && v.taxBridgeWon[3]===v.taxFlowWon &&
        v.taxBridgeWon.reduce((x,y)=>x+y,0)===v.cfoWon))
      lines.push("법인세 "+(recent.values.taxFlowWon<0?"납부 ":"환급 ")+a(Math.abs(recent.values.taxFlowWon))+" · 영업현금 소계 검산 일치. "+(e.taxSign==="paymentConfirmedApiUsesFlowSign"?"재무표 부호와 원문 지급 방향을 구분했습니다. 기존 수치 변경 없이 검토합니다.":"영업현금에서 다시 차감하지 않습니다."));
    if(e.conflicts.length) lines.push("수치·부호 대조 보류: "+fields(e.conflicts)+" · 원 단위 차이, 재분류와 정정 내역 확인 필요.");
    if(e.missing.length) lines.push("세부 명세 필요: "+fields(e.missing)+" · 취득 내역·유출 소계와 리스 주석 대조 전에는 0원으로 보지 않습니다.");
    if(e.issue) lines.push("일부 주석 또는 원문 미확인 · 다음 실행에서 재시도");
    return lines;
  }

  function reviewStage(feed,c) {
    if (!feed) return "일일 검토 자료 미확인";
    const v=feed.companies[c.code] || supplementalEntries(feed)?.find(([code])=>code===c.code)?.[1];
    if (!v) return "선별만 · 일일 정밀 검토 밖";
    if (v.status!=="held" && v.status!=="calculated") return "일일 검토 상태 확인 필요";
    return v.status==="held" ? "검토 가격 보류 · "+reason(reviewWithCash(feed,accountingBook,c.code,v)) : "검토 가격 산출 · 매수 승인 아님";
  }

  function renderAccountingLines(target, r, candidate) {
    const status = accountingStatus(r, candidate);
    const s = r?.summary;
    target.append(el("p", `영업이익 / 주주 귀속 이익: ${status.profit}`), el("p", `정상화 검토 이익: ${status.normalized}`), el("p", `투자 후 현금: ${status.cash} · 전년 동기: ${status.comparison}`));
    if (!s) return;
    if (r.screenRecheck) {
      const group=el("details",null,"detail-group"), e=recheckEvidence(r,candidate);
      group.append(el("summary","원문 대조와 남은 보류 항목"));
      for(const line of recheckLines(r,candidate)) group.append(el("p",line));
      if(e) {
        for (const doc of Object.values(e.documents)) {
          const link=sourceLink(doc.source,doc.periodEnd+" "+(r.scope==="OFS"?"별도":"연결")+" 현금흐름표 · "+doc.receipt);
          if(link) group.append(link,el("span"," "));
        }
        if(e.documents.recent && e.documents.prior) group.append(el("p","선별 자료 "+e.screenAt.slice(0,10)+" · 일일 정밀 검토 "+(current?.asOf || "미수집"),"data-caption"));
        group.append(el("p",reviewStage(current,candidate),"data-caption"));
      }
      target.append(group);
    }
    const hurdle = salesHurdle(r,candidate);
    const proof = marginDurability(r,candidate);
    const evidence = el("details",null,"detail-group");
    const gaps=marginFollowup(r,candidate);
    evidence.open = proof.flip===true || gaps.length>0 || !!r.originalAttribution;
    evidence.append(el("summary", "순이익률 유지·회복 근거 · "+proof.label));
    for (const line of [...attributionLines(r,candidate),...proof.lines,...gaps]) evidence.append(el("p",line));
    const matched=originalAttribution(r,candidate);
    if (matched) {
      const links=el("p");
      for (const [key,label] of Object.entries({recent:r.scope==="OFS"?"당기 별도 손익":"당기 연결 손익",prior:"전년 동기",annual:"전년 연간"})) {
        const doc=matched.docs[key];
        const link=sourceLink(doc.source,label+" "+doc.receipt);
        if(link) links.append(link,el("span"," "));
      }
      evidence.append(links);
    }
    target.append(evidence);
    const scenario = el("details", null, "detail-group");
    scenario.append(el("summary", "선별 시세가 요구하는 3년 매출 성장률"));
    for (const line of hurdleLines(hurdle,candidate)) scenario.append(el("p",line));
    target.append(scenario);
    const a = s.reported?.recent || {}, c = s.cash?.recent || {};
    const basisNames={reportedApi:"기존 DART 재무표",reportedGrowth:"직접 전년 대조",profitBridge:"공시 손익계산서",quarterCumulative:"분기·누적 재무표 대조",kindReview:"KRX 공시 원문",reportedStatementSnapshot:matched?"보관 OpenDART 재무표와 DART 원문 대조":"보관 OpenDART 재무표 (원문 대조 전)"};
    const f=s.reported?.recentFieldSources || {};
    target.append(el("p",`영업이익 근거: ${basisNames[f.operatingWon] || "미확인"} · 주주 귀속 근거: ${basisNames[f.ownerWon] || "미확인"}`));
    if (Number.isSafeInteger(a.ownerWon) && Number.isSafeInteger(a.operatingWon)) target.append(el("p", `주주 귀속 이익과 영업이익 차이 ${accountingAmount(a.ownerWon-a.operatingWon)} (세금·금융·기타·귀속 영향 포함, 일회성 조정액 아님)`));
    const cashItems = Object.entries(accountingFields).map(([key,label]) => `${label} ${Number.isSafeInteger(c.matchedAmounts?.[key]) ? accountingAmount(c.matchedAmounts[key])+" (대조)" : Number.isSafeInteger(c.originalReplayAmounts?.[key]) ? accountingAmount(c.originalReplayAmounts[key])+" (보관 원문)" : Number.isSafeInteger(c.apiAmounts?.[key]) ? accountingAmount(c.apiAmounts[key])+" (재무표)" : key === "cfoWon" && Number.isSafeInteger(c.reportedOriginalCfoWon) ? accountingAmount(c.reportedOriginalCfoWon)+" (원문)" : key === "cfoWon" && Number.isSafeInteger(c.kindCfoWon) ? accountingAmount(c.kindCfoWon)+" (KIND 원문)" : key === "tangibleSpendWon" && Number.isSafeInteger(c.kindTangibleSpendWon) ? accountingAmount(c.kindTangibleSpendWon)+" (KIND 원문)" : "미확인"}`);
    target.append(el("p", cashItems.map((line,i) => s.taxPaymentConflict && Object.keys(accountingFields)[i]==="cashTaxPaidWon" ? "납부세금 부호 불일치" : line).join(" · ")));
    if (c.cfoStatementReconciled === true) target.append(el("p","영업현금은 같은 원문 현금흐름표의 세부 합계와 당기·전년 비교열을 다시 계산해 당기 재무표와 일치했습니다. 다른 미대조 항목이나 승인 상태는 별개입니다."));
    for (const line of earningsCashLines(r)) target.append(el("p",line));
    const p = s.reported?.priorDirect || {}, filed = s.reported?.priorAsFiled || {};
    if (Number.isSafeInteger(p.operatingWon ?? filed.operatingWon)) target.append(el("p", `전년 동기 영업이익 ${accountingAmount(p.operatingWon ?? filed.operatingWon)}${p.operatingWon == null ? " (당기 원문 비교열)" : " (직접 대조)"} · 주주 귀속 ${accountingAmount(p.ownerWon ?? filed.ownerWon)}${p.ownerWon == null && filed.ownerWon != null ? " (당기 원문 비교열)" : ""}`));
    if (s.annualReceipt === candidate.annualReceipt && Number.isSafeInteger(s.matchedTrailingCashWon)) target.append(el("p", `최근 12개월 보고 현금 ${accountingAmount(s.matchedTrailingCashWon)} (연간 + 당기 누적 - 전년 동기, 정상화 현금 아님)`));
    const n = s.historicalAdjustment;
    if (n?.currentApproval === false && n.annualReceipt === candidate.annualReceipt) target.append(el("p", `검토된 과거 조정액 ${accountingAmount(n.periods.recent.ownerReductionWon)} · 세금 스트레스(${n.cashTaxStressBps/100}%) 후 현금 ${accountingAmount(n.periods.prior.stressedCashWon)} → ${accountingAmount(n.periods.recent.stressedCashWon)}. 현재 승인 아님.`));
    const b = r.profitBridge?.value?.periods?.current;
    if (b) target.append(el("p", `손익 구성: 세전 ${accountingAmount(b.pretaxWon)} · 순금융손익 ${accountingAmount(b.netFinanceWon)} · 기타 ${accountingAmount(b.otherNetWon)} · 세금 ${accountingAmount(b.taxExpenseWon)}`));
    for (const group of Object.values(r.earningsNotes?.value?.groups || {})) {
      const parts = Object.values(group.entries || {}).filter(v => Number.isSafeInteger(v.reportedEffectWon)).map(v => `${v.caption} ${accountingAmount(v.reportedEffectWon)}`);
      if (parts.length) target.append(el("p", `${parts.join(" · ")} (세전 공시 항목, 세후 정상화 조정 미확정)`));
    }
    const driver = r.cashDrivers?.value?.currentAmounts;
    if (driver) {
      const cashLabels = {receivables:"채권", inventory:"재고", payables:"채무", customerAdvance:"고객 선수금"};
      const parts = Object.entries(driver.namedOperatingCashEffectsWon || {}).map(([k,v]) => `${cashLabels[k] || k} ${accountingAmount(v)}`);
      const finance = Object.entries(driver.financialCashEffectsWon || {}).map(([k,v]) => `${k} ${accountingAmount(v)}`);
      if (parts.length || finance.length) target.append(el("p", `영업현금 구성: ${[...parts,...finance].join(" · ")}`));
    }
    for (const line of accountingInterpretationLines(r)) target.append(el("p",line));
    for (const line of normalizationLines(r)) target.append(el("p",line));
    const notes = [...new Set([...status.checks, ...(r.reviewNotes?.value?.nextChecks || []).slice(0, 2)])];
    const changes = r.cashGaps?.value?.prior || [];
    for (const gap of changes.filter(v => v.state === "amountMismatch")) notes.push(`전년 비교 불일치: ${accountingFields[gap.field] || gap.field} ${accountingAmount(gap.comparativeWon)} / ${accountingAmount(gap.directWon)}`);
    const list = el("ul");
    for (const note of notes) list.append(el("li", note));
    target.append(list);
    const dates = [...new Set(Object.values(r).map(v => v?.source?.observedOn).filter(Boolean))].sort();
    target.append(el("p", `공시 기간 ${r.periodEnd} · 기존 자료 확인일 ${dates.join(" / ")} · 가격 및 주문 승인과 무관`, "review-time"));
    for (const receipt of [...new Set([candidate.recentReceipt,candidate.annualReceipt,s.cash?.prior?.receipt])]) {
      if (!/^\d{14}$/.test(receipt || "")) continue;
      const link = sourceLink(`https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receipt}`, `공시 ${receipt}`);
      if (link) { const p = el("p"); p.append(link); target.append(p); }
    }
    for (const url of Object.values(r.kindReview?.value?.kindSources || {})) {
      const link = sourceLink(url,"KRX 보고서 원문 (이전 검토)");
      if (link) { const p = el("p"); p.append(link); target.append(p); }
    }
  }

  function renderAccountingCandidates(candidates = accountingCandidates) {
    accountingCandidates = candidates;
    const target = document.getElementById("growthAccountingCandidates");
    if (!target) return;
    target.replaceChildren();
    if (!accountingBook) { target.append(el("p", "기존 회계 검증 자료를 불러오지 못했거나 불러오는 중입니다.")); return; }
    const records = candidates.map(c => accountingRecord(accountingBook,c));
    const metrics = records.map(r=>r?.summary?.earningsCashQuality).filter(q=>q?.usedForValuation===false && q.normalizedVerified===false);
    const compared = metrics.filter(q=>["currentFilingComparative","directPriorApi"].includes(q.comparison));
    const hurdles = records.map((r,i)=>salesHurdle(r,candidates[i]));
    const observed = hurdles.filter(h=>!h.reason);
    const docs=records.map((r,i)=>originalAttribution(r,candidates[i])).filter(Boolean);
    const reviewed=records.map((r,i)=>recheckEvidence(r,candidates[i])).filter(Boolean);
    if (reviewed.length) target.append(el("p",`현금 원문 대조 ${reviewed.length}개 · 투자·리스 차감액 비교 가능 ${reviewed.filter(x=>Number.isSafeInteger(x.afterSpendWon)).length}개. 원문 확인과 검토 가격 보류는 별도입니다.`,"data-caption"));
    if (docs.length) target.append(el("p",`귀속 손익 원문 확인 ${docs.length}개 · 전년 누적·연간 일치 ${docs.filter(p=>p.state==="matched").length}개 · 전년 비교 차이 ${docs.filter(p=>p.state==="comparisonConflict").length}개. 분기와 누적을 구분하며 매수 승인에 사용하지 않습니다.`, "data-caption"));
    if (hurdles.length) target.append(el("p",`3년 매출 성장률 역산: 전년 동기 직접 대조 ${observed.filter(h=>h.direct).length}개 · 공시 비교열 포함 ${observed.filter(h=>!h.direct).length}개 · 보류 ${candidates.length-observed.length}개. 선별표 시가총액 기준으로 연 12% 수익과 3년 뒤 PER 12배를 가정한 비교입니다. 예상 성장률이 아닙니다.`, "data-caption"));
    if (metrics.length) target.append(el("p",`영업이익은 늘고 영업현금은 줄어든 종목 ${compared.filter(q=>q.operatingUpCashDown===true).length}/${compared.length}개 · 세후 귀속 손익 대조 ${metrics.filter(q=>q.afterTax).length}개. 전년 동기 대비 누적 기준이며 정상화 이익 확정과는 별개입니다.`, "data-caption"));
    target.append(el("p", `최신 시장 선별 ${candidates.length}종목 · 동일 공시 근거 ${records.filter(Boolean).length}종목. 보고 이익·보고 현금과 과거 조정 이익을 구분하며, 가격 승인으로 사용하지 않습니다.`, "data-caption"));
    const wrap = el("div", null, "history-table"), table = el("table"), head = el("thead"), header = el("tr");
    for (const h of ["종목 · 근거", "영업이익 / 주주 귀속 이익", "과거 조정 이익", "투자 후 현금", "직접 비교", "핵심 확인 사항"]) header.append(el("th",h));
    head.append(header); table.append(head);
    const body = el("tbody");
    candidates.forEach((candidate,i) => {
      const r = records[i], status = accountingStatus(r,candidate), tr = el("tr"), name = el("td");
      const button = el("button",`${candidate.name} · ${candidate.code}`,"review-detail-toggle"); button.type="button"; button.setAttribute("aria-expanded","false"); name.append(button); tr.append(name);
      const h=hurdles[i], base=h.cases?.[0];
      if (r?.screenRecheck) {
        name.append(el("p",reviewStage(current,candidate).split(" · ")[0],"data-caption"));
        if (r.screenRecheck.incomeState!=="matched") name.append(el("p","손익 원문 보류","data-caption"));
      }
      if (!base && r) name.append(el("p",marginDurability(r,candidate).label+" · 영업 근거 별도 확인","data-caption"));
      if (base) {
        const proof=marginDurability(r,candidate);
        name.append(el("p",`${proof.flip?"가정에 따라 결론 변경 · ":""}${proof.goal || "순이익률"}: ${proof.label}`,"data-caption"));
      }
      name.append(el("p",base ? `${h.direct?"":"잠정 · "}필요 매출 성장률(연) · 최근 순이익률 유지 ${salesPct(base.rate)} / 전년 순이익률 적용 ${salesPct(base.priorRate)}` : "필요 성장률 보류","data-caption"));
      for (const v of [status.profit,status.normalized,status.cash,status.comparison,status.checks.slice(0,2).join(" · ")]) tr.append(el("td",v));
      const detail=el("tr"), cell=el("td"); cell.colSpan=6; detail.hidden=true;
      renderAccountingLines(cell,r,candidate); detail.append(cell);
      button.addEventListener("click",()=>{detail.hidden=!detail.hidden; button.setAttribute("aria-expanded",String(!detail.hidden));});
      body.append(tr,detail);
    });
    table.append(body); wrap.append(table); target.append(wrap);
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
    for (const url of preferRemote ? [`https://raw.githubusercontent.com/seungyeongKim/growth-stock-dashboard/main/${accountingPath}?t=${Math.floor(Date.now()/300000)}`, accountingPath] : [accountingPath]) {
      try {
        const response = await fetch(url,{cache:"no-store",signal:AbortSignal.timeout(8000)});
        if (!response.ok) continue;
        const book = await response.json();
        if (book.schema === 1 && book.usedForValuation === false && book.executionEnabled === false && book.records) { accountingBook = book; break; }
      } catch { /* Retain an explicit unavailable state. */ }
    }
    renderAccountingCandidates();
    renderList();
    renderCompany();
    observations = await loadObservations(preferRemote);
    if (observations) renderList();
  }

  if (typeof module === "object" && module.exports) module.exports = {
    salesHurdle, hurdleLines, marginDurability, marginFollowup, originalAttribution, attributionLines, recheckEvidence, recheckLines, reviewStage,
    profitNoteLines, missingFilingLinks, cashFollowup, reviewWithCash, verifiedCashNotes, comparisonBasis,
    validate, filingEvidenceLines, filingNoteWorkLines, cbEvidenceLines, supplementalEntries, noteContinuityLines, firstEntryLines, regularCloseDiagnosticLines,
    validateObservations, entryTimingLines, reviewEvidenceHealthLines, persistenceView, derivativeEvidenceLine, cashEvidenceLines, earningsCapitalEvidenceLines, momentumEvidenceLine, scenarioEvidenceLines, ownMultipleHistoryLine, issuerSectorEvidenceLines, normalizedHistoryLines, fundamentalHistoryLines, watchedEntries, watchSummary, businessGrowthLines, businessFilingLines, shareholderGrowthLines, operatingCashDriverLines, assetEfficiencyLines, customerExposureLines, segmentProfitLines, researchInvestmentLines, acquisitionEvidenceLines, scopeRosterLines, profitBridgeLines, accountingRecord, accountingStatus, accountingInterpretationLines, normalizationLines, earningsCashLines,
  };
  else window.growthReview = { init, renderCompany, renderAccountingCandidates };
})();
