const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { validate } = require("./dashboard-growth-review.js");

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

test("dashboard registers overview and per-company entry points", () => {
  const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
  assert.match(html, /data-view="reviewView"/);
  assert.match(html, /scripts\/dashboard-growth-review\.js/);
  assert.match(html, /id="companyGrowthReview"/);
});
