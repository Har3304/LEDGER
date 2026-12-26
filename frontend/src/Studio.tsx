import { useRef, useState } from "react";
import { useApp } from "./store";
import { type Appearance, isHex, PRESETS, resolve, validate } from "./theme";
import { Btn, Chip, Dialog } from "./ui";

/** Live appearance studio. Changes preview immediately; Keep saves, Undo returns to the saved look, Reset returns to the workspace default. */
export function StudioPanel({ compact }: { compact?: boolean }) {
  const { appearance: a, preview, keep, undo, resetAppearance, previewing, toast } = useApp();
  const [errors, setErrors] = useState<string[]>([]);
  const file = useRef<HTMLInputElement>(null);
  const set = (patch: Partial<Appearance>) => preview({ ...a, ...patch });
  const adjusted = isHex(a.accent) && (resolve(a, "light").accentAdjusted || resolve(a, "dark").accentAdjusted);
  const exportJson = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(a, null, 2)], { type: "application/json" }));
    const el = document.createElement("a"); el.href = url; el.download = "ledger-appearance.json"; el.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const importJson = async (f: File | undefined) => {
    if (!f) return;
    if (f.size > 4096) { setErrors(["file is larger than 4 KB"]); return; }
    try { const v = validate(JSON.parse(await f.text())); if (v.ok) { setErrors([]); preview(v.value); toast("info", "Imported appearance is being previewed. Keep it to save."); } else setErrors(v.errors); }
    catch { setErrors(["not valid JSON"]); }
  };
  return (
    <div className="studio">
      <h3 className="studio-name">{PRESETS.find((p) => p.id === a.preset)?.name}</h3>
      <div className="swatches" role="radiogroup" aria-label="Preset">
        {PRESETS.map((p) => (
          <button key={p.id} role="radio" aria-checked={a.preset === p.id} className={"swatch" + (a.preset === p.id ? " swatch-on" : "")} onClick={() => set({ preset: p.id })} title={p.note}>
            <span className="swatch-bar" aria-hidden="true">{[p.canvas, p.surface, p.text, p.accent].map((c) => <i key={c} style={{ background: c }} />)}</span>
            <span>{p.name}</span>
          </button>))}
      </div>
      {!compact && (
        <div className="form studio-form">
          <label>Light or dark<select value={a.mode} onChange={(e) => set({ mode: e.target.value as Appearance["mode"] })}><option value="system">Follow system</option><option value="light">Light</option><option value="dark">Dark</option></select></label>
          <label>Contrast<select value={a.contrast} onChange={(e) => set({ contrast: e.target.value as Appearance["contrast"] })}><option value="normal">Standard</option><option value="high">High contrast</option></select></label>
          <label>Density<select value={a.density} onChange={(e) => set({ density: e.target.value as Appearance["density"] })}><option value="compact">Compact</option><option value="comfortable">Comfortable</option><option value="spacious">Spacious</option></select></label>
          <label>Motion<select value={a.motion} onChange={(e) => set({ motion: e.target.value as Appearance["motion"] })}><option value="full">Full</option><option value="reduced">Reduced</option><option value="off">Off</option></select></label>
          <label>Type size <span className="num">{Math.round(a.font_scale * 100)}%</span><input type="range" min={0.85} max={1.4} step={0.05} value={a.font_scale} onChange={(e) => set({ font_scale: Number(e.target.value) })} /></label>
          <label>Custom accent<span className="accent-row"><input type="color" value={isHex(a.accent) ? a.accent : "#2949b5"} onChange={(e) => set({ accent: e.target.value.toUpperCase() })} aria-label="Custom accent colour" />
            <Btn kind="ghost" onClick={() => set({ accent: null })} disabled={!a.accent}>Use preset accent</Btn></span></label>
          {adjusted && <p className="hint"><Chip kind="warn">Adjusted</Chip> That accent does not reach 4.5:1 on every surface, so a nearby shade that does is used.</p>}
        </div>)}
      {compact && (
        <div className="form studio-form">
          <label>Light or dark<select value={a.mode} onChange={(e) => set({ mode: e.target.value as Appearance["mode"] })}><option value="system">Follow system</option><option value="light">Light</option><option value="dark">Dark</option></select></label>
        </div>)}
      <div className="actions">
        <Btn kind="primary" onClick={() => void keep()} disabled={!previewing}>Keep</Btn>
        <Btn onClick={undo} disabled={!previewing}>Undo</Btn>
        <Btn kind="ghost" onClick={() => void resetAppearance()}>Reset to workspace default</Btn>
        {!compact && <><Btn kind="ghost" onClick={exportJson}>Export JSON</Btn><Btn kind="ghost" onClick={() => file.current?.click()}>Import JSON</Btn>
          <input ref={file} type="file" accept="application/json,.json" hidden onChange={(e) => { void importJson(e.target.files?.[0]); e.target.value = ""; }} /></>}
      </div>
      {previewing && <p className="hint" role="status"><Chip kind="info">Previewing</Chip> Not saved yet.</p>}
      {errors.length > 0 && <div className="banner banner-danger" role="alert"><b>That file was not imported.</b><ul>{errors.map((e) => <li key={e}>{e}</li>)}</ul></div>}
      {!compact && <pre className="code" aria-label="Current appearance as JSON"><code>{JSON.stringify(a, null, 2)}</code></pre>}
    </div>
  );
}

export function StudioDrawer() {
  const { studioOpen, setStudioOpen } = useApp();
  if (!studioOpen) return null;
  return <Dialog title="Appearance studio" onClose={() => setStudioOpen(false)}><StudioPanel /></Dialog>;
}
