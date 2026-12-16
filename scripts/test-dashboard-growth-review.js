const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { validate, filingEvidenceLines } = require("./dashboard-growth-review.js");

const root = path.join(__dirname, "..");
const load = () => JSON.parse(fs.readFileSync(path.join(root, "data/daily-valuation-review.json"), "utf8"));

test("public feed preserves holds and cannot represent execution", () => {
  const feed = load();
  assert.equal(validate(feed), true);
  const [code, held] = Object.entries(feed.companies).find(([, row]) => row.status === "held");
  assert.equal(validate({ ...feed, executionEnabled: true }), false);
  assert.equal(validate({ ...feed, companies: { ...feed.companies, [code]: { ...held, reviewCeilingWon: 1 } } }), false);
  assert.equal(validate({ ...feed, companies: { ...feed.companies, [code]: { ...held, nextChecks: [] } } }), false);
});

test("optional discovery details only accept structured evidence", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies)[0];
  const discovery = { track: "verified", topics: ["earnings"], originalReceipts: ["20261113001234"],
    missingOriginalReceipts: [], statementStatus: "reconciled" };
  const make = (d) => ({ ...feed, companies: { ...feed.companies, [code]: { ...row, discovery: d } } });
  assert.equal(validate(make(discovery)), true);
  assert.equal(validate(make({ ...discovery, topics: null })), false);
});

test("a delayed collection retains the earlier market date and records the actual collection time", () => {
  const feed = { ...load(), mode: "dailyCollection", asOf: "2026-12-11",
    observedAt: "2026-12-11T20:43:00+09:00", collectedAt: "2026-12-12T13:29:53+09:00" };
  assert.equal(validate(feed), true);
  assert.equal(validate({ ...feed, collectedAt: "2026-12-11T12:00:00+09:00" }), false);
  assert.equal(validate({ ...feed, asOf: "2026-12-12" }), false);
});

test("growth thesis details cannot turn a held candidate into a price scenario", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const check = (thesisReview) => validate({ ...feed, companies: { ...feed.companies, [code]: { ...row, thesisReview } } });
  assert.equal(check({ evidenceStatus: "unverified" }), true);
  assert.equal(check({ evidenceStatus: "observed", receipt: "20261113000008" }), false);
  assert.equal(check({ evidenceStatus: "unverified", priceRequirement: {
    terminalEpsWon: 1000, annualGrowthBps: 500, years: 3, multiple: 8, returnBps: 1200 } }), false);
});

test("confirmed weaknesses in the feed require a source, period, and negative amount", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const check = (entry) => validate({ ...feed, companies: { ...feed.companies, [code]: { ...row,
    holdDiagnostics: { collectionFailure: [], interpretationNeeded: [], confirmedWeakness: [entry] } } } });
  const base = { code: "reportedPostInvestmentCashNegative", nextCheck: "Check cash.", periodEnd: "2026-09-30",
    source: "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261113000008", receipt: "20261113000008", valueWon: -100 };
  assert.equal(check(base), true);
  assert.equal(check({ ...base, valueWon: 1 }), false);
  assert.equal(check({ ...base, receipt: "" }), false);
});

test("dashboard registers overview and per-company entry points", () => {
  const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
  assert.match(html, /data-view="reviewView"/);
  assert.match(html, /scripts\/dashboard-growth-review\.js/);
  assert.match(html, /id="companyGrowthReview"/);
});

test("automatic recheck evidence cannot mislabel a held result as calculated", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const check = (recheck) => validate({ ...feed, companies: { ...feed.companies, [code]: { ...row, recheck } } });
  const base = { trigger: "newFiling", checkedOn: "2026-12-14", outcome: "stillHeld",
    nextCheckOn: "2026-12-28", newReceipts: ["20261211000001"], resolvedReasons: [], newReasons: [] };
  assert.equal(check(base), true);
  assert.equal(check({ ...base, outcome: "calculated" }), false);
  assert.equal(check({ ...base, newReceipts: ["invalid"] }), false);
  assert.equal(check({ ...base, nextCheckOn: null }), false);
});

test("optional evidence handles three stages and never renders a held record as priced", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const topics = { earnings: { state: "observed", nextCheck: "세후 귀속액 대조" },
    cash: { state: "reconciled", nextCheck: null }, dilution: { state: "notVerified", nextCheck: null } };
  const ledger = { schema: 1, executionEnabled: false, valuationStatus: "held", topics };
  assert.deepEqual(filingEvidenceLines({ ...row, filingEvidenceLedger: ledger }).map((line) => line.state),
    ["공시 표기 확인 · 대조 대기", "대조 완료 · 가격 미반영", "미확인"]);
  const malformed = { ...row, filingEvidenceLedger: { ...ledger, topics: { ...topics, dilution: { state: "usedByValuation" } } } };
  assert.deepEqual(filingEvidenceLines(malformed), []);
  assert.equal(validate({ ...feed, companies: { ...feed.companies, [code]: malformed } }), true);
});
