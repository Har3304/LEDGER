import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { type Any, api, blob, money } from "./api";
import { useApp } from "./store";
import { Btn, Card, Chip, Empty, Eyebrow, Kpis, Num, PageHead } from "./ui";

const RULE: Record<string, string> = { exact_reference: "Exact reference", reference_within_tolerance: "Reference, within tolerance", partial_payment: "Partial payment",
  bounded_one_to_one: "Unique amount", bounded_one_to_many: "One payment, several invoices", bounded_many_to_one: "Several payments, one invoice",
  bounded_many_to_many: "Several payments, several invoices" };
export const ruleLabel = (r: string) => RULE[r.replace("_within_tolerance", "")] ? RULE[r.replace("_within_tolerance", "")] + (r.endsWith("_within_tolerance") && !r.startsWith("reference") ? ", within tolerance" : "") : RULE[r] ?? r;
export const EXC: Record<string, string> = { unmatched_bank: "No match found", ambiguous_match: "More than one possible match", competing_payments: "Two payments claim one invoice",
  possible_double_payment: "Possible double payment", references_quarantined_invoice: "Refers to a quarantined duplicate", missing_dated_rate: "No exchange rate for the posting date",
  payment_predates_invoice: "Paid before the invoice date", reference_amount_mismatch: "Amount differs from the referenced invoice", duplicate_invoice: "Duplicate invoice, quarantined",
  unquarantined_duplicate: "Duplicate invoice", pending_receipt: "Goods not fully received", over_received: "More received than ordered", receipt_without_po: "Receipt without an order", non_payment_line: "Not a payment" };

type Path = { key: string; d: string; bank: string; invoice: string; amount: number; ccy: string };

export function Workbench() {
  const { ledger, run, shown, events, runBusy, startRun, advance, cancelRun, sel, setSel, view, setView, tol, setTol, filter, setFilter, me, go, setBatchId, fail, toast, setAskOpen, refresh } = useApp();
  const ccy = me.workspace.base_currency;
  const plan = shown?.result?.policies?.[view];
  const diff = shown?.result?.diff;
  const stale = !runBusy && shown?.result && ledger && shown.result.input_hash !== ledger.input_hash;
  const bench = useRef<HTMLDivElement>(null);
  const [paths, setPaths] = useState<Path[]>([]);
  const [busy, setBusy] = useState(false);
  const first = useRef(true);

  // First visit: run a rehearsal so the main task is on screen. It is a real run; its steps stream in below.
  useEffect(() => { if (first.current && !run && ledger?.bank_lines.length && me.permissions.includes("run")) { first.current = false; void startRun({ quiet: true }); } }, [run, ledger, me, startRun]);
  // The slider previews: each change starts a new non-posting rehearsal after a short pause in typing.
  const timer = useRef<number>();
  const changeTol = (next: { amount: number; days: number }) => {
    setTol(next);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => { if (me.permissions.includes("run")) void api("/runs", { body: { policy_b: { amount_abs_minor: next.amount, date_window_days: next.days } } }).then((r) => openRef.current(r.id)).catch(fail); }, 350);
  };
  const { openRun } = useApp();
  const openRef = useRef(openRun);
  openRef.current = openRun;

  const banks = useMemo(() => (ledger?.bank_lines ?? []).filter((b: Any) => (filter.state === "all" || (filter.state === "open") === (b.state === "open" && !plan?.groups.some((g: Any) => g.bank_ids.includes(b.id))))
    && (!filter.q || (b.line_ref + b.counterparty + b.reference).toLowerCase().includes(filter.q.toLowerCase()))), [ledger, filter, plan]);
  const groups: Any[] = useMemo(() => plan?.groups ?? [], [plan]);
  const newly = new Set((diff?.newly_accepted ?? []).map((g: Any) => g.key));
  const excByBank = new Map<string, Any>((plan?.exceptions ?? []).filter((e: Any) => e.subject_type === "bank_line").map((e: Any) => [e.subject_id, e]));
  const invById = new Map<string, Any>((ledger?.invoices ?? []).map((i: Any) => [i.id, i]));
  const bankById = new Map<string, Any>((ledger?.bank_lines ?? []).map((b: Any) => [b.id, b]));

  const measure = useCallback(() => {
    const root = bench.current;
    if (!root || window.innerWidth < 1100) { setPaths((p) => (p.length ? [] : p)); return; }
    const box = root.getBoundingClientRect();
    const rect = (q: string) => { const el = root.querySelector<HTMLElement>(q); if (!el) return null; const r = el.getBoundingClientRect(); const pane = el.closest(".pane-scroll")?.getBoundingClientRect();
      if (pane && (r.bottom < pane.top + 4 || r.top > pane.bottom - 4)) return null; return { l: r.left - box.left, r: r.right - box.left, y: r.top - box.top + r.height / 2 }; };
    const out: Path[] = [];
    for (const g of groups) for (const a of g.allocations) {
      const b = rect(`[data-bank="${a.bank_id}"]`), c = rect(`[data-alloc="${g.key}:${a.bank_id}:${a.invoice_id}"]`), i = rect(`[data-inv="${a.invoice_id}"]`);
      if (!b || !c || !i) continue;
      const curve = (x1: number, y1: number, x2: number, y2: number) => `M${x1},${y1} C${x1 + (x2 - x1) / 2},${y1} ${x1 + (x2 - x1) / 2},${y2} ${x2},${y2}`;
      out.push({ key: `${g.key}:${a.bank_id}:${a.invoice_id}`, d: curve(b.r, b.y, c.l, c.y) + " " + curve(c.r, c.y, i.l, i.y), bank: a.bank_id, invoice: a.invoice_id, amount: a.amount_minor, ccy: g.currency });
    }
    setPaths((prev) => (prev.length === out.length && prev.every((p, i) => p.key === out[i].key && p.d === out[i].d) ? prev : out));
  }, [groups]);
  useLayoutEffect(() => { measure(); }, [measure, banks.length, sel, ledger]);
  useEffect(() => {
    let raf = 0;
    const on = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(measure); };
    window.addEventListener("resize", on);
    const root = bench.current;
    root?.addEventListener("scroll", on, true);
    const ro = new ResizeObserver(on);
    if (root) ro.observe(root);
    return () => { window.removeEventListener("resize", on); root?.removeEventListener("scroll", on, true); ro.disconnect(); cancelAnimationFrame(raf); };
  }, [measure]);

  const isSel = (bank?: string, invoice?: string) => !!sel && ((sel.type === "bank_line" && sel.id === bank) || (sel.type === "invoice" && sel.id === invoice) || (sel.type === "alloc" && sel.bank === bank && sel.invoice === invoice));
  const draft = async (key: "a" | "b") => {
    setBusy(true);
    try { const b = await api("/batches", { body: { run_id: shown.id, policy_key: key }, idem: `draft-${shown.id}-${key}` }); setBatchId(b.id); toast("ok", "Draft batch created. Nothing has been posted."); go("approval"); }
    catch (e) { fail(e); } finally { setBusy(false); }
  };
  const selInv = sel && (sel.type === "invoice" ? invById.get(sel.id) : sel.type === "alloc" ? invById.get(sel.invoice!) : null);
  const steps: string[] = run?.steps ?? [];
  const done = new Set(events.filter((e) => e.type === "step.completed").map((e) => e.step));
  const lastStep = [...events].reverse().find((e) => e.type === "step.completed");

  if (!ledger?.bank_lines.length && !ledger?.invoices.length) {
    return (<><PageHead title="Payment matching" /><Empty title="This workspace has no records yet" action={<Btn kind="primary" onClick={() => go("imports")}>Import bank lines and invoices</Btn>}>
      Import a bank CSV, invoice PDFs, purchase-order lines and receipts. Nothing is matched or posted until you run a rehearsal.</Empty></>);
  }
  return (
    <>
      <PageHead title="Payment matching">
        <Btn kind="ghost" onClick={() => setAskOpen(true)}>Ask LEDGER</Btn>
      </PageHead>
      <Kpis summary={plan?.summary?.[ccy] ?? ledger.balances[ccy]} ccy={ccy} source={plan ? `Rehearsal · ${plan.policy.label}` : "Posted position"} />

      <Card className="rehearse" label="Close rehearsal controls">
        <div className="rehearse-row">
          <div className="seg" role="group" aria-label="Policy shown in the workbench">
            {(["a", "b"] as const).map((k) => <button key={k} className={view === k ? "on" : ""} aria-pressed={view === k} onClick={() => setView(k)}>{k === "a" ? "Policy A · exact" : "Policy B · tolerant"}</button>)}
          </div>
          <label className="slider">
            <span>Policy B amount tolerance <b className="num">{money(tol.amount, ccy)}</b></span>
            <input type="range" min={0} max={5000} step={50} value={tol.amount} onChange={(e) => changeTol({ ...tol, amount: Number(e.target.value) })} aria-valuetext={money(tol.amount, ccy)} disabled={!me.permissions.includes("run")} />
          </label>
          <label className="slider slider-s">
            <span>Days a payment may precede the invoice <b className="num">{tol.days}</b></span>
            <input type="range" min={0} max={10} step={1} value={tol.days} onChange={(e) => changeTol({ ...tol, days: Number(e.target.value) })} disabled={!me.permissions.includes("run")} />
          </label>
          <div className="rehearse-actions">
            <Btn onClick={() => void startRun()} busy={runBusy && !run?.step_mode} disabled={!me.permissions.includes("run")}>Run rehearsal</Btn>
            <Btn kind="ghost" onClick={() => void startRun({ step: true })} disabled={!me.permissions.includes("run")}>Step through</Btn>
          </div>
        </div>
        <p className="hint"><Chip kind="info">Preview only</Chip> Moving a slider recalculates Policy B on the same ledger. Nothing is posted and no balance changes.</p>
        {run && (
          <div className="steps" aria-label="Rehearsal progress" aria-live="polite">
            {steps.map((s) => <span key={s} className={"step" + (done.has(s) ? " step-done" : run.next_step === s && run.status !== "succeeded" ? " step-next" : "")}>
              <span aria-hidden="true">{done.has(s) ? "✓" : "○"}</span> {s.replace("_", " ")}<span className="sr"> {done.has(s) ? "completed" : "pending"}</span></span>)}
            <span className="steps-meta">
              {run.status === "failed" ? <Chip kind="danger">Failed: {run.error}</Chip> : run.status === "cancelled" ? <Chip kind="warn">Cancelled</Chip> : run.status === "succeeded" ? <Chip kind="ok">Completed</Chip>
                : run.status === "paused" || run.status === "queued" ? <><Btn kind="primary" onClick={() => void advance()}>Next step: {run.next_step?.replace("_", " ")}</Btn><Btn kind="ghost" onClick={() => void cancelRun()}>Cancel</Btn></> : <Chip kind="info">Running</Chip>}
              {lastStep && <span className="num muted">last step {lastStep.duration_ms} ms</span>}
            </span>
          </div>
        )}
        {stale && <p className="banner banner-warn" role="alert"><b>Stale.</b> Ledger data changed after this rehearsal. <Btn onClick={() => void startRun()}>Run again</Btn></p>}
        {diff && shown.status === "succeeded" && (
          <div className="diff">
            <h3>What Policy B accepts that Policy A does not <span className="count">{diff.newly_accepted.length}</span></h3>
            {diff.newly_accepted.length === 0 ? <p className="muted">No additional matches at this tolerance. Both policies give the same result on this ledger.</p> : (
              <div className="tbl-wrap"><table className="tbl"><thead><tr><th scope="col">Payment</th><th scope="col">Invoice(s)</th><th scope="col" className="r">Residual accepted</th><th scope="col" className="r">Days early</th><th scope="col">Rule</th></tr></thead>
                <tbody>{diff.newly_accepted.map((g: Any) => (
                  <tr key={g.key}><td>{g.bank_ids.map((b: string) => bankById.get(b)?.line_ref).join(", ")}</td><td>{g.invoice_ids.map((i: string) => invById.get(i)?.number).join(", ")}</td>
                    <td className="r"><Num minor={g.residual_minor} ccy={g.currency} /></td><td className="r num">{g.days_early}</td><td>{ruleLabel(g.rule)}</td></tr>))}</tbody></table></div>)}
            <div className="diff-actions">
              <span className="muted">Draft a simulated batch from:</span>
              <Btn kind="primary" onClick={() => void draft("a")} busy={busy} disabled={!me.permissions.includes("prepare") || stale || runBusy || !shown.result.policies.a.groups.length} title={me.permissions.includes("prepare") ? undefined : "Your role cannot prepare batches"}>Policy A</Btn>
              <Btn onClick={() => void draft("b")} busy={busy} disabled={!me.permissions.includes("prepare") || stale || runBusy || !shown.result.policies.b.groups.length}>Policy B</Btn>
              <Btn kind="ghost" onClick={() => void refresh()}>Refresh data</Btn>
            </div>
          </div>
        )}
      </Card>

      <div className="bench" ref={bench}>
        <svg className="links" aria-label="Allocation links" role="group">
          {paths.map((p) => {
            const on = isSel(p.bank, p.invoice);
            return <path key={p.key} d={p.d} className={"link" + (on ? " link-on" : "")} tabIndex={0} role="button" aria-pressed={on}
              aria-label={`Allocation of ${money(p.amount, p.ccy)} from ${bankById.get(p.bank)?.line_ref} to invoice ${invById.get(p.invoice)?.number}`}
              onClick={() => setSel({ type: "alloc", id: p.key, bank: p.bank, invoice: p.invoice })} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSel({ type: "alloc", id: p.key, bank: p.bank, invoice: p.invoice }); } }} />;
          })}
        </svg>
        <Card title="Bank lines" className="pane" aside={<span className="count">{banks.length}</span>}>
          <div className="pane-tools">
            <input aria-label="Filter bank lines" placeholder="Filter by reference or party" value={filter.q} onChange={(e) => setFilter({ ...filter, q: e.target.value })} />
            <select aria-label="Show" value={filter.state} onChange={(e) => setFilter({ ...filter, state: e.target.value })}><option value="all">All</option><option value="open">Unmatched only</option><option value="matched">Matched only</option></select>
          </div>
          <ul className="pane-scroll rows">
            {banks.length === 0 && <li><Empty title="No bank lines match this filter" /></li>}
            {banks.map((b: Any) => {
              const ex = excByBank.get(b.id);
              const matched = groups.some((g) => g.bank_ids.includes(b.id));
              return (
                <li key={b.id}><button className={"row" + (isSel(b.id) ? " row-on" : "")} data-bank={b.id} aria-pressed={isSel(b.id)} onClick={() => setSel({ type: "bank_line", id: b.id })}>
                  <span className="row-main"><Num minor={b.amount_minor} ccy={b.currency} className="row-amt" /><span className="row-sub">{b.line_ref} · {b.posting_date ?? "undated"}</span></span>
                  <span className="row-sub">{b.counterparty || "Unknown party"} · {b.reference}</span>
                  {b.state === "allocated" ? <Chip kind="ok">Posted (simulated)</Chip> : matched ? <Chip kind="ok">Matched</Chip> : ex ? <Chip kind="warn">{EXC[ex.type] ?? ex.type}</Chip> : <Chip kind="muted">Open</Chip>}
                </button></li>);
            })}
          </ul>
        </Card>
        <Card title="Matched groups" className="pane" aside={<span className="count">{groups.length}</span>}>
          <ul className="pane-scroll rows">
            {!run && <li><Empty title="No rehearsal yet">Run a rehearsal to see proposed matches.</Empty></li>}
            {run && run.status !== "succeeded" && !groups.length && <li><Empty title={run.status === "failed" ? "The rehearsal failed" : "Rehearsal in progress"}>{run.status === "failed" ? run.error : "Matches appear when the matching step completes."}</Empty></li>}
            {run?.status === "succeeded" && !groups.length && <li><Empty title="This policy accepts no matches">See Exception review for the reasons.</Empty></li>}
            {groups.map((g) => (
              <li key={g.key} className={"group" + (newly.has(g.key) && view === "b" ? " group-new" : "")}>
                <div className="group-h"><b>{ruleLabel(g.rule)}</b>{g.evidence === "amount_only" && <Chip kind="warn" title="No invoice number in the bank reference; matched on supplier and amount alone">Amount only · check</Chip>}{newly.has(g.key) && view === "b" && <Chip kind="warn">Newly accepted by B</Chip>}</div>
                {g.allocations.map((a: Any) => {
                  const on = isSel(a.bank_id, a.invoice_id);
                  return <button key={a.bank_id + a.invoice_id} className={"alloc" + (on ? " row-on" : "")} data-alloc={`${g.key}:${a.bank_id}:${a.invoice_id}`} aria-pressed={on}
                    onClick={() => setSel({ type: "alloc", id: `${g.key}:${a.bank_id}:${a.invoice_id}`, bank: a.bank_id, invoice: a.invoice_id })}>
                    <span>{bankById.get(a.bank_id)?.line_ref} <span aria-hidden="true">→</span><span className="sr">to</span> Invoice {invById.get(a.invoice_id)?.number}</span><Num minor={a.amount_minor} ccy={g.currency} /></button>;
                })}
                <div className="group-f"><span>Residual</span><Num minor={g.residual_minor} ccy={g.currency} className={g.residual_minor ? "warn-t" : ""} />{g.days_early > 0 && <span className="muted">paid {g.days_early} d early</span>}</div>
              </li>))}
          </ul>
        </Card>
        <Card title="Invoices" className="pane" aside={<span className="count">{ledger.invoices.length}</span>}>
          <ul className="pane-scroll rows">
            {ledger.invoices.length === 0 && <li><Empty title="No invoices imported" /></li>}
            {ledger.invoices.map((i: Any) => (
              <li key={i.id}><button className={"row" + (isSel(undefined, i.id) ? " row-on" : "")} data-inv={i.id} aria-pressed={isSel(undefined, i.id)} onClick={() => setSel({ type: "invoice", id: i.id })}>
                <span className="row-main"><span className="row-amt">Invoice {i.number}{i.status === "quarantined" ? " (copy)" : ""}</span><Num minor={i.total_minor} ccy={i.currency} /></span>
                <span className="row-sub">{i.supplier} · {i.issue_date ?? "undated"}</span>
                {i.status === "quarantined" ? <Chip kind="danger">Quarantined duplicate</Chip> : i.state === "settled" ? <Chip kind="ok">Settled (simulated)</Chip> : groups.some((g) => g.invoice_ids.includes(i.id)) ? <Chip kind="ok">Matched</Chip> : <Chip kind="muted">Open</Chip>}
              </button></li>))}
          </ul>
          {selInv && <InvoicePreview inv={selInv} />}
        </Card>
      </div>
      <p className="evidence" aria-live="polite"><Eyebrow>Selected evidence</Eyebrow>
        {sel?.type === "alloc" ? <b>{bankById.get(sel.bank!)?.line_ref} → Invoice {invById.get(sel.invoice!)?.number} · Match</b>
          : sel?.type === "bank_line" ? <b>Bank line {bankById.get(sel.id)?.line_ref}</b> : sel?.type === "invoice" ? <b>Invoice {invById.get(sel.id)?.number} · {invById.get(sel.id)?.status === "quarantined" ? "Quarantine" : "Open or matched"}</b> : <span className="muted">Select a bank line, an allocation or an invoice.</span>}
      </p>
    </>
  );
}

function InvoicePreview({ inv }: { inv: Any }) {
  const [url, setUrl] = useState<string | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "none" | "denied">("loading");
  useEffect(() => {
    let alive = true, made: string | null = null;
    setUrl(null);
    if (!inv.has_image) { setState(inv.document_id ? "denied" : "none"); return; }
    setState("loading");
    blob(`/documents/${inv.document_id}/page.png`).then((b) => { if (!alive) return; made = URL.createObjectURL(b); setUrl(made); setState("ready"); }).catch(() => alive && setState("denied"));
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [inv.id, inv.has_image, inv.document_id]);
  return (
    <div className="invoice-preview" aria-label={`Invoice ${inv.number} evidence`}>
      <div className="invoice-meta"><b>Invoice {inv.number}</b><span className="muted">{inv.supplier}</span>
        {inv.lines.map((l: Any) => <span key={l.line_id} className="row-sub">Line {l.line_id}: {l.description} · {l.qty} × <Num minor={l.unit_price_minor} ccy={inv.currency} /></span>)}
        <span>Tax <Num minor={inv.tax_minor} ccy={inv.currency} /> · Total <Num minor={inv.total_minor} ccy={inv.currency} /></span>
        {inv.dup_reason && <Chip kind="danger">{inv.dup_reason === "same_supplier_number_amount" ? "Same supplier, number and amount as an earlier invoice" : "Same supplier and number, different amount"}</Chip>}
      </div>
      {state === "ready" && url && <img src={url} alt={`Page image of invoice ${inv.number} from the imported PDF`} />}
      {state === "loading" && <div className="skeleton" role="status">Loading the page image…</div>}
      {state === "none" && <p className="muted">Imported from CSV, so there is no page image.</p>}
      {state === "denied" && <p className="muted">The page image is hidden in this view.</p>}
    </div>
  );
}
