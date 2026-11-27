// node tests/test_logic.js   (no dependencies)
const assert = require("assert");
const W = require("../static/js/logic.js");

let n = 0;
const t = (name, fn) => { fn(); n++; console.log("ok", name); };

t("destination/bearing round trip", () => {
  const [lat, lon] = W.destination(39.76, -121.62, 45, 10);
  assert(Math.abs(W.bearing(39.76, -121.62, lat, lon) - 45) < 0.1);
});
t("frp bands match original thresholds", () => {
  assert.strictEqual(W.frpBand(140).label, "Over 100 MW");
  assert.strictEqual(W.frpBand(100).label, "50 to 100 MW");
  assert.strictEqual(W.frpBand(20).label, "15 to 50 MW");
  assert.strictEqual(W.frpBand(null).label, "Under 15 MW");
});
t("ring ticks", () => {
  const ticks = W.ringTicks(0, 0, 30);
  assert.strictEqual(ticks.length, 36);
  assert.deepStrictEqual(ticks.filter((x) => x.label).map((x) => x.label).slice(0, 4), ["N", "030", "060", "E"]);
});
t("compass and downwind", () => {
  assert.strictEqual(W.compass(45), "NE");
  assert.strictEqual(W.compass(-10), "N");
  assert.strictEqual(W.downwind(45), 225);
  assert.strictEqual(W.downwind(null), null);
});
t("fmt and age", () => {
  assert.strictEqual(W.fmt(null, " MW"), "n/a");
  assert.strictEqual(W.fmt(48.333, " MW"), "48.3 MW");
  assert.strictEqual(W.ageText(0.5), "under an hour old");
  assert.strictEqual(W.ageText(72), "3 days old");
});
t("escapeHtml", () => assert.strictEqual(W.escapeHtml('<a href="x">&'), "&lt;a href=&quot;x&quot;&gt;&amp;"));
t("levelIndex", () => {
  assert.strictEqual(W.levelIndex("high"), 3);
  assert.strictEqual(W.levelIndex("weird"), 0);
});
t("brief markdown", () => {
  const md = W.briefMarkdown({
    demo: true, location: { name: "X", lat: 1, lon: 2 }, radius_km: 30, summary: { count: 3, max_frp: 9 },
    results: { risk: { level: "HIGH" }, command: { sections: { priority: "HIGH - go", actions: ["a", "b"], public: "Call 911" } }, plan: { sections: {} } },
    disclaimer: "Not an emergency warning system.",
  });
  assert(md.includes("DEMO DATA"));
  assert(md.includes("- a"));
  assert(md.includes("Risk: HIGH"));
  assert(md.trim().endsWith("Not an emergency warning system."));
});
console.log(`\n${n} passed`);
