/** Appearance system: six presets, each derived into light and dark through semantic tokens, with contrast guarantees. */

export type Appearance = {
  version: 1;
  preset: PresetId;
  mode: "light" | "dark" | "system";
  contrast: "normal" | "high";
  density: "compact" | "comfortable" | "spacious";
  motion: "full" | "reduced" | "off";
  font_scale: number;
  accent: string | null;
};
export type PresetId = "neural-nexus" | "porcelain" | "blueprint" | "copper-atelier" | "orchid" | "field-notes";
export type Preset = { id: PresetId; name: string; native: "light" | "dark"; canvas: string; surface: string; text: string; accent: string; radius: number; head: string; note: string };

const SANS = 'ui-sans-serif, "Inter", "Segoe UI", system-ui, sans-serif';
const SERIF = 'Georgia, "Iowan Old Style", "Times New Roman", serif';
export const PRESETS: Preset[] = [
  { id: "neural-nexus", name: "Neural Nexus", native: "dark", canvas: "#0B1120", surface: "#151F35", text: "#EEF4FF", accent: "#81E6D9", radius: 10, head: SANS, note: "Ink navy, luminous paths" },
  { id: "porcelain", name: "Porcelain", native: "light", canvas: "#F4F5F8", surface: "#FFFFFF", text: "#19273A", accent: "#2949B5", radius: 14, head: SERIF, note: "White planes, cobalt rules" },
  { id: "blueprint", name: "Blueprint", native: "dark", canvas: "#062B46", surface: "#103B59", text: "#F2FAFF", accent: "#80DEFF", radius: 0, head: SANS, note: "Technical grid, square corners" },
  { id: "copper-atelier", name: "Copper Atelier", native: "light", canvas: "#F8F0E5", surface: "#FFFBF5", text: "#36241B", accent: "#993D18", radius: 4, head: SERIF, note: "Warm paper, copper annotations" },
  { id: "orchid", name: "Orchid", native: "dark", canvas: "#211633", surface: "#32244A", text: "#FCF6FF", accent: "#E4B6FF", radius: 18, head: SANS, note: "Plum surfaces, violet halos" },
  { id: "field-notes", name: "Field Notes", native: "light", canvas: "#EAF2EB", surface: "#FAFFFA", text: "#16392E", accent: "#086149", radius: 6, head: SANS, note: "Sage canvas, forest ink" },
];
export const DEFAULT: Appearance = { version: 1, preset: "porcelain", mode: "system", contrast: "normal", density: "comfortable", motion: "full", font_scale: 1, accent: null };

// ---- colour maths (sRGB, WCAG 2.x relative luminance)
type RGB = [number, number, number];
export const hexToRgb = (h: string): RGB => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as RGB;
export const rgbToHex = (c: RGB) => "#" + c.map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, "0")).join("").toUpperCase();
const lin = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
export const luminance = (h: string) => { const [r, g, b] = hexToRgb(h); return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b); };
export const contrast = (a: string, b: string) => { const x = luminance(a), y = luminance(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
export const mix = (a: string, b: string, t: number) => { const x = hexToRgb(a), y = hexToRgb(b); return rgbToHex([0, 1, 2].map((i) => x[i] + (y[i] - x[i]) * t) as RGB); };
function toHsl(h: string): [number, number, number] {
  const [r, g, b] = hexToRgb(h).map((v) => v / 255); const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, d = mx - mn;
  if (!d) return [0, 0, l];
  const s = d / (1 - Math.abs(2 * l - 1)); const hh = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [(hh * 60 + 360) % 360, s, l];
}
function hsl(h: number, s: number, l: number): string {
  const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs(((h / 60) % 2) - 1)), m = l - c / 2;
  const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
  return rgbToHex([(r + m) * 255, (g + m) * 255, (b + m) * 255]);
}
/** Move a colour's lightness away from the background until it reaches the wanted contrast on every background. */
export function ensure(color: string, bgs: string[], target: number): string {
  const [h, s, l0] = toHsl(color); const dark = luminance(bgs[0]) < 0.4;
  let l = l0;
  for (let i = 0; i < 120; i++) {
    const c = hsl(h, s, l);
    if (bgs.every((b) => contrast(c, b) >= target)) return c;
    l = dark ? Math.min(1, l + 0.01) : Math.max(0, l - 0.01);
  }
  return dark ? "#FFFFFF" : "#000000";
}
export const isHex = (v: unknown): v is string => typeof v === "string" && /^#[0-9a-fA-F]{6}$/.test(v);

export type Resolved = { scheme: "light" | "dark"; vars: Record<string, string>; accentAdjusted: boolean };

export function resolve(a: Appearance, scheme: "light" | "dark"): Resolved {
  const p = PRESETS.find((x) => x.id === a.preset) ?? PRESETS[1];
  const hc = a.contrast === "high";
  let canvas: string, surface: string, text: string;
  if (scheme === p.native) { canvas = p.canvas; surface = p.surface; text = p.text; }
  else {
    const [hue, sat] = toHsl(p.native === "dark" ? p.canvas : p.text);
    const s = Math.min(sat, 0.45);
    if (scheme === "light") { canvas = hsl(hue, s * 0.55, 0.955); surface = hsl(hue, s * 0.5, 0.995); text = hsl(hue, Math.max(s, 0.3), 0.14); }
    else { canvas = hsl(hue, Math.max(s, 0.28), 0.085); surface = hsl(hue, Math.max(s, 0.24), 0.14); text = hsl(hue, 0.3, 0.95); }
  }
  if (hc) { text = scheme === "dark" ? "#FFFFFF" : "#000000"; canvas = scheme === "dark" ? mix(canvas, "#000000", 0.6) : mix(canvas, "#FFFFFF", 0.7); surface = scheme === "dark" ? mix(surface, "#000000", 0.55) : "#FFFFFF"; }
  const surface2 = mix(surface, text, scheme === "dark" ? 0.08 : 0.045);
  const bgs = [surface, canvas, surface2];
  const wanted = isHex(a.accent) ? a.accent.toUpperCase() : p.accent;
  const softOf = (c: string) => mix(surface, c, scheme === "dark" ? 0.2 : 0.12);
  let accent = ensure(wanted, bgs, hc ? 7 : 4.5);
  // accent text also sits on its own soft tint (chips, active tabs); the tint follows the accent, so settle the pair together
  for (let i = 0; i < 8 && contrast(accent, softOf(accent)) < (hc ? 7 : 4.5); i++) accent = ensure(accent, [...bgs, softOf(accent)], (hc ? 7 : 4.5) + 0.1 * (i + 1));
  const onAccent = contrast("#FFFFFF", accent) >= contrast("#0A0A0A", accent) ? "#FFFFFF" : "#0A0A0A";
  const muted = ensure(mix(text, surface, hc ? 0.12 : 0.34), bgs, hc ? 7 : 4.5);
  const border = hc ? text : mix(surface, text, 0.16);
  const borderStrong = ensure(mix(surface, text, 0.42), [surface, canvas], 3);
  const status = (hex: string) => ensure(hex, bgs, hc ? 7 : 4.5);
  const chart = ["#3B6FE0", "#D9730D", "#1F9D76", "#B4439B", "#8A6D1B"].map((c) => ensure(c, [surface], 3));
  const sp = a.density === "compact" ? 0.78 : a.density === "spacious" ? 1.25 : 1;
  const vars: Record<string, string> = {
    "--canvas": canvas, "--surface": surface, "--surface-2": surface2, "--text": text, "--text-muted": muted, "--border": border,
    "--border-strong": borderStrong, "--accent": accent, "--on-accent": onAccent, "--accent-soft": softOf(accent),
    "--focus": accent, "--ok": status("#1E8E5A"), "--warn": status("#B26A00"), "--danger": status("#C4362F"), "--info": status("#2F6FD0"),
    "--chart-1": chart[0], "--chart-2": chart[1], "--chart-3": chart[2], "--chart-4": chart[3], "--chart-5": chart[4],
    "--radius": p.radius + "px", "--radius-sm": Math.min(p.radius, 8) + "px", "--font-head": p.head, "--sp": String(sp),
    "--font-scale": String(Math.min(1.4, Math.max(0.85, a.font_scale))), "--code-bg": mix(surface, text, 0.07),
    "--shadow": scheme === "dark" ? "0 1px 0 rgba(255,255,255,.04), 0 8px 24px rgba(0,0,0,.35)" : "0 1px 2px rgba(20,30,50,.06), 0 8px 24px rgba(20,30,50,.06)",
  };
  return { scheme, vars, accentAdjusted: accent !== wanted };
}

/** Strict validation for imported appearance JSON. Unknown keys and out-of-range values are rejected, never coerced. */
export function validate(input: unknown): { ok: true; value: Appearance } | { ok: false; errors: string[] } {
  const errors: string[] = [];
  if (!input || typeof input !== "object" || Array.isArray(input)) return { ok: false, errors: ["not a JSON object"] };
  const o = input as Record<string, unknown>;
  const allowed = Object.keys(DEFAULT);
  for (const k of Object.keys(o)) if (!allowed.includes(k)) errors.push(`unknown key "${k}"`);
  if (o.version !== 1) errors.push("version must be 1");
  const oneOf = (k: keyof Appearance, vals: string[]) => { if (o[k] !== undefined && !vals.includes(o[k] as string)) errors.push(`${k} must be one of ${vals.join(", ")}`); };
  oneOf("preset", PRESETS.map((p) => p.id)); oneOf("mode", ["light", "dark", "system"]); oneOf("contrast", ["normal", "high"]);
  oneOf("density", ["compact", "comfortable", "spacious"]); oneOf("motion", ["full", "reduced", "off"]);
  if (o.font_scale !== undefined && (typeof o.font_scale !== "number" || !(o.font_scale >= 0.85 && o.font_scale <= 1.4))) errors.push("font_scale must be a number from 0.85 to 1.4");
  if (o.accent !== undefined && o.accent !== null && !isHex(o.accent)) errors.push("accent must be null or a #RRGGBB colour");
  if (errors.length) return { ok: false, errors };
  return { ok: true, value: { ...DEFAULT, ...(o as Partial<Appearance>) } };
}

export function apply(a: Appearance): Resolved {
  const sysDark = typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const sysReduce = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const light = resolve(a, "light"), dark = resolve(a, "dark");
  const cur = a.mode === "system" ? (sysDark ? dark : light) : a.mode === "dark" ? dark : light;
  const attrs = { "data-preset": a.preset, "data-density": a.density, "data-contrast": a.contrast, "data-motion": a.motion === "full" && sysReduce ? "reduced" : a.motion };
  const root = document.documentElement;
  for (const [k, v] of Object.entries(cur.vars)) root.style.setProperty(k, v);
  for (const [k, v] of Object.entries(attrs)) root.setAttribute(k, v);
  root.setAttribute("data-scheme", cur.scheme);
  root.style.colorScheme = cur.scheme;
  try { localStorage.setItem("ledger.boot", JSON.stringify({ mode: a.mode, light, dark, attrs })); } catch { /* private mode */ }
  return cur;
}
