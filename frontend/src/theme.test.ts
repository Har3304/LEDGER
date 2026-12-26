import { describe, expect, it } from "vitest";
import { type Appearance, contrast, DEFAULT, PRESETS, resolve, validate } from "./theme";

const variants: Appearance[] = [];
for (const p of PRESETS) for (const c of ["normal", "high"] as const) variants.push({ ...DEFAULT, preset: p.id, contrast: c });
const TEXT_PAIRS: [string, string][] = [["--text", "--canvas"], ["--text", "--surface"], ["--text", "--surface-2"], ["--text-muted", "--canvas"], ["--text-muted", "--surface"],
  ["--text-muted", "--surface-2"], ["--accent", "--surface"], ["--accent", "--canvas"], ["--accent", "--accent-soft"], ["--ok", "--surface-2"], ["--warn", "--surface-2"], ["--danger", "--surface-2"], ["--on-accent", "--accent"], ["--ok", "--surface"], ["--warn", "--surface"],
  ["--danger", "--surface"], ["--info", "--surface"], ["--text", "--accent-soft"], ["--text", "--code-bg"]];

describe("token contrast across every preset, scheme and contrast setting", () => {
  for (const a of variants) for (const scheme of ["light", "dark"] as const) {
    it(`${a.preset} / ${scheme} / ${a.contrast}`, () => {
      const v = resolve(a, scheme).vars;
      for (const [fg, bg] of TEXT_PAIRS) expect(contrast(v[fg], v[bg]), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
      for (const k of ["--chart-1", "--chart-2", "--chart-3", "--chart-4", "--chart-5", "--border-strong"]) expect(contrast(v[k], v["--surface"]), k).toBeGreaterThanOrEqual(3);
      if (a.contrast === "high") {
        expect(contrast(v["--text"], v["--surface"])).toBeGreaterThanOrEqual(15);
        for (const [fg, bg] of [["--accent", "--surface"], ["--accent", "--accent-soft"], ["--text-muted", "--surface"], ["--ok", "--surface"], ["--danger", "--surface"]]) expect(contrast(v[fg], v[bg]), `${fg} on ${bg} (high)`).toBeGreaterThanOrEqual(7);
      }
    });
  }
});

describe("presets", () => {
  it("native variants use the specified swatches exactly", () => {
    for (const p of PRESETS) {
      const v = resolve({ ...DEFAULT, preset: p.id }, p.native).vars;
      expect([v["--canvas"], v["--surface"], v["--text"]]).toEqual([p.canvas, p.surface, p.text]);
      expect(contrast(v["--accent"], v["--surface"])).toBeGreaterThanOrEqual(4.5);
    }
  });
  it("derived variants differ from native and have the opposite polarity", () => {
    for (const p of PRESETS) {
      const other = resolve({ ...DEFAULT, preset: p.id }, p.native === "dark" ? "light" : "dark").vars;
      expect(contrast(other["--canvas"], p.canvas)).toBeGreaterThan(5);
    }
  });
});

describe("custom accent", () => {
  it("keeps a passing accent and adjusts a failing one, reporting the adjustment", () => {
    const good = resolve({ ...DEFAULT, preset: "porcelain", accent: "#7A1FA2" }, "light");
    expect(good.accentAdjusted).toBe(false); expect(good.vars["--accent"]).toBe("#7A1FA2");
    const bad = resolve({ ...DEFAULT, preset: "porcelain", accent: "#FFF200" }, "light");
    expect(bad.accentAdjusted).toBe(true); expect(contrast(bad.vars["--accent"], bad.vars["--surface"])).toBeGreaterThanOrEqual(4.5);
  });
});

describe("strict JSON validation", () => {
  it("accepts a valid document", () => expect(validate({ version: 1, preset: "orchid", mode: "dark", accent: "#E4B6FF" })).toMatchObject({ ok: true }));
  it.each([[{ version: 2, preset: "orchid" }], [{ version: 1, preset: "nope" }], [{ version: 1, tokens: { "--text": "red" } }], [{ version: 1, accent: "url(javascript:1)" }],
    [{ version: 1, font_scale: 9 }], [{ version: 1, font_scale: "1" }], [[1]], ["x"], [null]])("rejects %j", (doc) => expect(validate(doc).ok).toBe(false));
});
