import { useEffect, useState } from "react";
import { type Any, api } from "./api";
import { ActionDialog } from "./pages";
import { useApp } from "./store";
import { Btn, Chip, Empty, Eyebrow, recLabel } from "./ui";

const SRC: Record<string, [string, "muted" | "info" | "warn"]> = { deterministic: ["Rule planner · no model", "muted"], model_live: ["Model answer", "info"], model_mock: ["Model test double", "warn"], replay: ["Recorded replay", "warn"] };
const TOOL: Record<string, string> = { position: "Position", po_pending: "Order lines", receipt_history: "Receipt history", allocations: "Allocations", duplicates: "Duplicates", exceptions: "Exceptions", record: "Selected record" };

/** Context-aware Ask panel. Answers are claims tied to evidence; any change is offered as a preview first. */
export function AskPanel() {
  const { askOpen, setAskOpen, sel, ledger, me, setSel, go, fail, refresh, toast, startRun } = useApp();
  const [q, setQ] = useState("");
  const [sugg, setSugg] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [ans, setAns] = useState<Any>(null);
  const [act, setAct] = useState<Any>(null);
  const selected = sel ? (sel.type === "alloc" ? { type: "invoice", id: sel.invoice } : { type: sel.type, id: sel.id }) : null;
  useEffect(() => {
    if (!askOpen) return;
    const qs = selected ? `?type=${selected.type}&id=${selected.id}` : "";
    api("/ask/suggestions" + qs).then((r) => setSugg(r.suggestions)).catch(() => setSugg([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [askOpen, sel, ledger?.input_hash]);
  if (!askOpen) return null;
  const ask = async (question: string) => {
    if (question.trim().length < 3) return;
    setBusy(true); setQ(question);
    try { setAns(await api("/ask", { body: { question, selected } })); } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const openRef = (ref: string) => { const [t, id] = ref.split(":"); if (t === "invoice" || t === "bank_line") { setSel({ type: t, id }); go("workbench"); } };
  return (
    <aside className="ask" aria-label="Ask LEDGER">
      <header className="card-h"><h2>Ask LEDGER</h2><Btn kind="ghost" onClick={() => setAskOpen(false)}>Close</Btn></header>
      <p className="hint">{me.workspace.mode === "offline" ? "Offline mode: answers are computed by rules from your records. No model is called." : me.capabilities.modes.assisted.detail}
        {selected && <> Context: <b>{recLabel(ledger, `${selected.type}:${selected.id}`)}</b>.</>}</p>
      <form className="ask-form" onSubmit={(e) => { e.preventDefault(); void ask(q); }}>
        <label className="sr" htmlFor="ask-q">Your question</label>
        <input id="ask-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about a balance, a hold or a duplicate" maxLength={500} />
        <Btn kind="primary" type="submit" busy={busy}>Ask</Btn>
      </form>
      <div className="sugg">{sugg.map((s) => <button key={s} className="sugg-b" onClick={() => void ask(s)}>{s}</button>)}</div>
      {busy && <div className="skeleton" role="status">Gathering evidence…</div>}
      {!ans && !busy && <Empty title="No answer yet">Pick a suggested question or type your own.</Empty>}
      {ans && !busy && (
        <div className="answer" aria-live="polite">
          <p><Chip kind={SRC[ans.answer_source][1]}>{SRC[ans.answer_source][0]}</Chip></p>
          {ans.notes.map((n: string) => <p key={n} className="banner banner-warn">{n}</p>)}
          <ol className="claims">{ans.claims.map((c: Any, i: number) => <li key={i}>{c.text}<span className="refs">{Object.keys(c.refs).map((r) => <code key={r} title="Evidence key this sentence was checked against">{r}</code>)}</span></li>)}</ol>
          <Eyebrow>Verifier</Eyebrow>
          <p>{ans.verifier.supported} of {ans.verifier.checked} statements match the evidence.</p>
          {ans.verifier.challenges.map((c: Any, i: number) => <p key={i} className="banner banner-danger" role="note"><b>{c.kind === "question_premise" ? "Your question assumes something the records do not show." : c.kind === "unsupported_claim" ? "A statement was challenged and removed." : "Control check failed."}</b> {c.reason}{c.claim ? ` (“${c.claim}”)` : ""}</p>)}
          <Eyebrow>Evidence requested</Eyebrow>
          <p className="path">{ans.tools.map((t: string, i: number) => <span key={i} className={"path-i" + (ans.tools_previous && !ans.tools_previous.includes(t) ? " path-new" : "")}>{TOOL[t] ?? t}</span>)}</p>
          {ans.tools_previous && <p className="hint">Last time this was asked: {ans.tools_previous.map((t: string) => TOOL[t] ?? t).join(" → ")}.{ans.tools.some((t: string) => !ans.tools_previous.includes(t)) && " New evidence changed which records were read (outlined above)."}</p>}
          <div className="refs">{ans.evidence_records.slice(0, 12).map((r: string) => <button key={r} className="linkish" onClick={() => openRef(r)}>{recLabel(ledger, r)}</button>)}</div>
          {ans.proposals.length > 0 && <><Eyebrow>Possible next step</Eyebrow>
            {ans.proposals.map((p: Any, i: number) => <p key={i}><Btn onClick={() => setAct({ action: p.action, params: p.params, title: p.label })}>Preview: {p.label}</Btn></p>)}
            <p className="hint">Nothing changes until you confirm the preview. This is your decision, recorded under your name.</p></>}
          <p className="hint mono">run {ans.run_id.slice(0, 8)} · {ans.usage.model_calls} model call(s) · {ans.usage.tokens} tokens · cost {String(ans.usage.cost)}</p>
        </div>)}
      {act && <ActionDialog act={act} onClose={() => setAct(null)} fail={fail} onDone={async () => { setAct(null); setAns(null); await refresh(); toast("ok", "Recorded. Ask again to see the updated explanation."); void startRun({ quiet: true }); }} />}
    </aside>
  );
}
