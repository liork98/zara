// node --test tests/budget.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "docs", "index.html"), "utf8");
const source = html.match(/<script id="budget">([\s\S]*?)<\/script>/)[1];
const Budget = new Function(`${source}; return Budget;`)();

const check = (goods, changes = {}, rate = 1.0704, recent = 0) =>
  Budget.evaluate({ settings: { ...Budget.DEFAULTS, ...changes }, rate, goods, recent });

test("75 dollars before VAT, in euros with VAT", () => {
  const result = check(0);
  assert.deepEqual([result.exempt, result.safe, result.limit], [8688, 8602, 8400]);
});

test("each boundary, to the cent", () => {
  assert.equal(check(8400).status, "ok");
  assert.equal(check(8401).status, "cap");
  assert.equal(check(8602).status, "cap");
  assert.equal(check(8603).status, "margin");
  assert.equal(check(8688).status, "margin");
  assert.equal(check(8689).status, "over");
});

test("without a personal cap the safe limit applies", () => {
  assert.equal(check(8602, { cap: null }).status, "ok");
  assert.equal(check(8603, { cap: null }).status, "margin");
});

test("a stronger euro lowers the limit below the cap", () => {
  assert.equal(check(0, {}, 1.18).limit, 7803);
  assert.equal(check(8400, {}, 1.18).status, "over");
});

test("no amount that passes is ever above 75 dollars", () => {
  for (let rate = 0.9; rate < 1.4; rate += 0.0007) {
    const { limit } = check(0, { cap: null, margin: 0 }, rate);
    assert.ok((limit / 100 / 1.24) * rate <= 75 + 1e-9, String(rate));
  }
});

test("without VAT removal", () => {
  assert.equal(check(0, { vat: 0, margin: 0, cap: null }).limit, 7006);
});

test("an exact limit is allowed", () => {
  assert.equal(check(7500, { vat: 0, margin: 0, cap: null }, 1).status, "ok");
});

test("recent orders count", () => {
  assert.equal(check(5000, {}, 1.0704, 4000).status, "over");
});

test("no rate never passes", () => {
  for (const rate of [null, 0, undefined]) assert.equal(check(100, {}, rate === undefined ? NaN : rate).status, "unknown");
});

test("prices are read exactly, or rejected", () => {
  for (const [text, cents] of [["29.95", 2995], ["29,95", 2995], ["€29.95", 2995], ["29", 2900], ["19.99 €", 1999]]) {
    assert.equal(Budget.cents(text), cents, text);
  }
  for (const text of ["", "abc", "1,299.00", "-5", "29.955", "1e3"]) assert.equal(Budget.cents(text), null, text);
});

test("suggests the cheapest piece that is enough", () => {
  const lines = [{ price: 5995 }, { price: 1295 }, { price: 2595 }];
  assert.equal(Budget.toRemove(lines, 1300).price, 2595);
  assert.equal(Budget.toRemove(lines, 9000), null);
});
