import { useCallback, useEffect, useMemo, useState } from "react";
import { type Any, api, download, money, when } from "./api";
import { useApp } from "./store";
import { StudioPanel } from "./Studio";
import { Btn, Card, Chip, Dialog, Empty, Eyebrow, Kpis, Num, PageHead } from "./ui";
import { EXC, ruleLabel } from "./Workbench";

/** Loads a resource with explicit loading / error / denied states and a retry. */
function useLoad<T = Any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error" | "denied" | "offline">("loading");
  const [msg, setMsg] = useState("");
  const reload = useCallback(async () => {
    if (!path) return;
    setState((s) => (s === "ready" ? s : "loading"));
    try { setData(await api<T>(path)); setState("ready"); }
    catch (e: Any) { setMsg(e.message); setState(e.code === "offline" ? "offline" : e.status === 403 ? "denied" : "error"); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => { void reload(); }, [reload]);
  return { data, state, msg, reload };
}
function LoadState({ s, msg, retry }: { s: string; msg: string; retry: () => void }) {
  if (s === "loading") return <div className="skeleton" role="status">Loading…</div>;
  if (s === "denied") return <Empty title="You do not have access to this">{msg}</Empty>;
  if (s === "offline") return <Empty title="You are offline" action={<Btn onClick={retry}>Retry</Btn>}>{msg}</Empty>;
  if (s === "error") return <Empty title="This could not be loaded" action={<Btn onClick={retry}>Retry</Btn>}>{msg}</Empty>;
  return null;
}

// ------------------------------------------------------------------ Exception review

export function Exceptions() {
  const { ledger, shown: shownRun, me, view, setSel, go, startRun, refresh, toast, fail, setAskOpen } = useApp();
  const ccy = me.workspace.base_currency;
  const plan = shownRun?.result?.policies?.[view];
  const [kind, setKind] = useState("all");
  const [act, setAct] = useState<Any>(null);
  const rows = useMemo(() => {
    if (!ledger) return [];
    const out: Any[] = [];
    const alloc = new Map<string, number>();
    for (const g of plan?.groups ?? []) for (const a of g.allocations) alloc.set(a.invoice_id, (alloc.get(a.invoice_id) ?? 0) + a.amount_minor);
    for (const i of ledger.invoices) {
      if (i.status === "quarantined") out.push({ k: "duplicate", id: i.id, type: "invoice", record: `Copy of ${i.number}`, expected: i.total_minor, verified: "Duplicate", decision: "Quarantine", tone: "danger", ccy: i.currency, inv: i });
      else if (alloc.has(i.id) || i.state === "settled") out.push({ k: "match", id: i.id, type: "invoice", record: `Invoice ${i.number}`, expected: i.total_minor, verified: alloc.get(i.id) ?? i.total_minor - i.open_minor, decision: i.state === "settled" ? "Settled (simulated)" : "Match", tone: "ok", ccy: i.currency });
      else out.push({ k: "open", id: i.id, type: "invoice", record: `Invoice ${i.number}`, expected: i.total_minor, verified: 0, decision: "Open", tone: "muted", ccy: i.currency });
    }
    for (const t of ledger.three_way) {
      if (!t.po_line_id) { out.push({ k: "hold", id: t.po_number, type: "po_line", record: `Receipt for unknown order ${t.po_number}`, expected: null, verified: `${t.received_qty} received`, decision: "Review", tone: "warn", ccy }); continue; }
      out.push({ k: t.pending_minor ? "hold" : "match", id: t.po_line_id, type: "po_line", record: `Order ${t.po_number}`, expected: t.ordered_minor, verified: t.received_minor,
        decision: t.pending_minor ? `Hold ${money(t.pending_minor, t.currency, true)}` : t.status === "over_received" ? "Over-received" : "Received in full", tone: t.pending_minor ? "warn" : "ok", ccy: t.currency, po: t });
    }
    for (const e of plan?.exceptions ?? []) if (e.subject_type === "bank_line") {
      const b = ledger.bank_lines.find((x: Any) => x.id === e.subject_id);
      out.push({ k: "review", id: e.subject_id, type: "bank_line", record: `Bank line ${b?.line_ref ?? ""}`, expected: e.amount_minor, verified: EXC[e.type] ?? e.type, decision: "Review", tone: "warn", ccy: e.currency });
    }
    return out;
  }, [ledger, plan, ccy]);
  const shown = rows.filter((r) => kind === "all" || r.k === kind);
  const dup = rows.filter((r) => r.k === "duplicate").length, holds = rows.filter((r) => r.k === "hold"), review = rows.filter((r) => r.k === "review").length;
  const note = [dup ? `${dup} duplicate isolated` : "No duplicates found", holds.length ? `${holds.length} receipt hold` : null, review ? `${review} payment to review` : null].filter(Boolean).join(" · ");
  return (
    <>
      <PageHead title="Exception review"><Btn kind="ghost" onClick={() => setAskOpen(true)}>Ask LEDGER</Btn></PageHead>
      <Kpis summary={plan?.summary?.[ccy] ?? ledger?.balances[ccy]} ccy={ccy} source={plan ? `Rehearsal · ${plan.policy.label}` : "Posted position"} />
      <div className="split">
        <Card title="Records" aside={<span className="count">{shown.length} records</span>}>
          <div className="pane-tools"><label>Show <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="all">Everything</option><option value="duplicate">Duplicates</option><option value="hold">Receipt holds</option><option value="review">Payments to review</option><option value="match">Matches</option><option value="open">Open invoices</option></select></label>
            {!plan && me.permissions.includes("run") && <Btn onClick={() => void startRun()}>Run rehearsal</Btn>}</div>
          {shown.length === 0 ? <Empty title="Nothing in this view">Change the filter, or import records.</Empty> : (
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th scope="col">Record</th><th scope="col" className="r">Expected</th><th scope="col" className="r">Verified</th><th scope="col">Decision</th><th scope="col"><span className="sr">Actions</span></th></tr></thead>
              <tbody>{shown.map((r) => (
                <tr key={r.k + r.id}>
                  <th scope="row"><button className="linkish" onClick={() => { if (r.type !== "po_line") { setSel({ type: r.type, id: r.id }); go("workbench"); } }}>{r.record}</button></th>
                  <td className="r"><Num minor={r.expected} ccy={r.ccy} /></td>
                  <td className="r">{typeof r.verified === "number" ? <Num minor={r.verified} ccy={r.ccy} /> : r.verified}</td>
                  <td><Chip kind={r.tone}>{r.decision}</Chip></td>
                  <td className="r">
                    {r.po?.pending_minor > 0 && me.permissions.includes("import") && <Btn kind="ghost" onClick={() => setAct({ action: "record_receipt", params: { po_number: r.po.po_number, line_no: r.po.line_no, qty: "1" }, title: `Record a receipt for order ${r.po.po_number}` })}>Record receipt</Btn>}
                    {r.inv && me.permissions.includes("decide") && <Btn kind="ghost" onClick={() => setAct({ action: "release_quarantine", params: { invoice_id: r.inv.id, note: "" }, title: `Release invoice ${r.inv.number} from quarantine` })}>Release…</Btn>}
                  </td>
                </tr>))}</tbody></table></div>)}
        </Card>
        <Card className="note">
          <Eyebrow>Decision note</Eyebrow>
          <h2 className="note-h">{note}</h2>
          <p className="muted">{plan ? `Under ${plan.policy.label}, ${plan.groups.length} group(s) match and ${money(plan.summary[ccy]?.unallocated_minor ?? 0, ccy)} of payments is unallocated.` : "Run a rehearsal to compute matches. The figures here come from imported records."}
            {holds.length > 0 && " A receipt hold is separate from the payment: it tracks goods ordered but not yet received."}</p>
          <ul className="note-list">{rows.filter((r) => r.k === "duplicate" || r.k === "hold" || r.k === "review").map((r) => <li key={r.k + r.id}><span>{r.record}</span><b className={"t-" + r.tone}>{r.decision}</b></li>)}</ul>
          <Btn onClick={() => setAskOpen(true)}>Ask why</Btn>
        </Card>
      </div>
      <Cashflow />
      {act && <ActionDialog act={act} onClose={() => setAct(null)} onDone={async () => { setAct(null); await refresh(); toast("ok", "Recorded. Earlier rehearsals and pending approvals for the old data are now stale."); void startRun({ quiet: true }); }} fail={fail} />}
    </>
  );
}

export function ActionDialog({ act, onClose, onDone, fail }: { act: Any; onClose: () => void; onDone: () => void; fail: (e: unknown) => void }) {
  const [params, setParams] = useState<Any>(act.params);
  const [pv, setPv] = useState<Any>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    setErr("");
    api("/actions/preview", { body: { action: act.action, params } }).then((r) => alive && setPv(r)).catch((e) => { if (alive) { setPv(null); setErr(e.message); } });
    return () => { alive = false; };
  }, [act.action, params]);
  const apply = async () => { setBusy(true); try { await api("/actions/apply", { body: { action: act.action, params }, idem: `act-${Date.now()}` }); onDone(); } catch (e) { fail(e); setBusy(false); } };
  const needNote = act.action !== "record_receipt" && (params.note ?? "").trim().length < 5;
  return (
    <Dialog title={act.title} onClose={onClose} footer={<><Btn kind="ghost" onClick={onClose}>Cancel</Btn><Btn kind="primary" onClick={() => void apply()} busy={busy} disabled={!pv || needNote}>Confirm change</Btn></>}>
      {act.action === "record_receipt" ? (
        <div className="form">
          <label>Quantity received<input inputMode="decimal" value={params.qty} onChange={(e) => setParams({ ...params, qty: e.target.value })} /></label>
          <label>Received on<input type="date" value={params.received_date ?? ""} onChange={(e) => setParams({ ...params, received_date: e.target.value })} /></label>
          <label>Goods-received note<input value={params.receipt_ref ?? ""} onChange={(e) => setParams({ ...params, receipt_ref: e.target.value })} placeholder="GRN reference" /></label>
        </div>
      ) : (<div className="form"><label>Reason (kept in review history)<textarea value={params.note} onChange={(e) => setParams({ ...params, note: e.target.value })} rows={2} /></label></div>)}
      <h3>Preview of the change</h3>
      {err && <p className="banner banner-danger" role="alert">{err}</p>}
      {pv && (<>
        <table className="tbl"><thead><tr><th scope="col">Field</th><th scope="col" className="r">Before</th><th scope="col" className="r">After</th></tr></thead>
          <tbody>{pv.changes.length === 0 && <tr><td colSpan={3} className="muted">No calculated figure changes.</td></tr>}
            {pv.changes.map((c: Any, i: number) => <tr key={i}><td>{c.po_number ? `Order ${c.po_number} · ${c.field === "pending_minor" ? "pending receipt" : c.field}` : `Invoice ${c.invoice} · ${c.field}`}</td>
              <td className="r">{typeof c.before === "number" ? <Num minor={c.before} ccy={c.currency} /> : String(c.before ?? "—")}</td><td className="r">{typeof c.after === "number" ? <Num minor={c.after} ccy={c.currency} /> : String(c.after ?? "—")}</td></tr>)}</tbody></table>
        <p className="hint"><Chip kind="info">Nothing written yet</Chip> {pv.would_invalidate_batches.length ? `${pv.would_invalidate_batches.length} pending batch approval(s) will become stale.` : "No pending approvals are affected."}</p>
      </>)}
    </Dialog>
  );
}

function Cashflow() {
  const { ledger, me } = useApp();
  const [table, setTable] = useState(false);
  const rows: Any[] = (ledger?.cashflow ?? []).filter((r: Any) => r.currency === me.workspace.base_currency);
  const max = Math.max(1, ...rows.map((r) => Math.max(r.due_minor, r.held_minor)));
  const label = (b: string) => (b === "held_pending_receipt" ? "Held: receipt pending" : b === "overdue" ? "Overdue" : b === "undated" ? "No due date" : "Week of " + b);
  return (
    <Card title="Cash-flow projection from open items" aside={<Btn kind="ghost" onClick={() => setTable(!table)} aria-pressed={table}>{table ? "Show chart" : "Show data table"}</Btn>}>
      {rows.length === 0 ? <Empty title="No open payables">Every imported invoice is matched, settled or quarantined.</Empty> : table ? (
        <table className="tbl"><caption className="sr">Projected outflow by due week</caption><thead><tr><th scope="col">Bucket</th><th scope="col" className="r">Items</th><th scope="col" className="r">Due</th><th scope="col" className="r">Held</th></tr></thead>
          <tbody>{rows.map((r) => <tr key={r.bucket}><th scope="row">{label(r.bucket)}</th><td className="r num">{r.count}</td><td className="r"><Num minor={r.due_minor} ccy={r.currency} /></td><td className="r"><Num minor={r.held_minor} ccy={r.currency} /></td></tr>)}</tbody></table>
      ) : (
        <svg className="chart" viewBox={`0 0 600 ${rows.length * 34 + 8}`} role="img" aria-label={`Bar chart of projected outflow. ${rows.map((r) => `${label(r.bucket)}: ${money(r.due_minor || r.held_minor, r.currency)}`).join("; ")}`}>
          <defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="var(--chart-2)" opacity=".25" /><line x1="0" y1="0" x2="0" y2="6" stroke="var(--chart-2)" strokeWidth="3" /></pattern></defs>
          {rows.map((r, i) => { const v = r.due_minor || r.held_minor; const w = Math.max(2, (v / max) * 330); return (
            <g key={r.bucket} transform={`translate(0 ${i * 34 + 6})`}><title>{`${label(r.bucket)} · ${r.count} item(s) · ${money(v, r.currency)}`}</title>
              <text x="0" y="16" className="chart-l">{label(r.bucket)}</text><rect x="170" y="2" width={w} height="20" rx="2" fill={r.held_minor ? "url(#hatch)" : "var(--chart-1)"} stroke={r.held_minor ? "var(--chart-2)" : "none"} />
              <text x={176 + w} y="16" className="chart-v">{money(v, r.currency)}</text></g>); })}
        </svg>)}
      <p className="hint">Solid bars are open invoices by due week. Hatched bars are amounts held because goods are not fully received. Currencies are never combined; this shows {me.workspace.base_currency} only.</p>
    </Card>
  );
}

// ------------------------------------------------------------------ Batch approval

export function Approval() {
  const { me, ledger, batchId, setBatchId, refresh, fail, toast, setSel, go, setStudioOpen } = useApp();
  const who = me.user.id + me.presenter;
  const list = useLoad("/batches", [ledger?.input_hash, ledger?.balance_hash, who]);
  const id = batchId ?? list.data?.batches?.[0]?.id ?? null;
  const one = useLoad(id ? `/batches/${id}` : null, [id, ledger?.balance_hash, ledger?.input_hash, who]);
  const [busy, setBusy] = useState("");
  const b = one.data;
  const ccy = me.workspace.base_currency;
  const act = async (action: string) => {
    setBusy(action);
    try {
      const r = await api(`/batches/${id}/${action}`, { method: "POST", idem: `${action}-${id}-${b.history.length}` });
      if (action === "replay") setBatchId(r.id);
      toast("ok", { submit: "Submitted for approval.", approve: "Approved. The approval is bound to this exact data and expires.", post: "Posted to the simulated journal. No external system was written.",
        reverse: "Reversed. The original entries stay in history.", replay: "Replayed with identical balances.", reject: "Rejected." }[action] ?? "Done");
    } catch (e) { fail(e); }
    await Promise.all([one.reload(), list.reload(), refresh()]);
    setBusy("");
  };
  const inv = (x: string) => ledger?.invoices.find((i: Any) => i.id === x), bank = (x: string) => ledger?.bank_lines.find((i: Any) => i.id === x);
  const STATUS: Record<string, [string, "ok" | "warn" | "danger" | "info" | "muted"]> = { draft: ["Draft · internal", "info"], pending_approval: ["Waiting for a second reviewer", "warn"], approved: ["Approved · not yet posted", "ok"],
    posted: ["Posted · simulated", "ok"], reversed: ["Reversed · history kept", "warn"], rejected: ["Rejected", "danger"], stale: ["Stale · data changed", "danger"] };
  return (
    <>
      <PageHead title="Batch approval"><Btn kind="ghost" onClick={() => setStudioOpen(true)}>Appearance</Btn></PageHead>
      <Kpis summary={b?.summary?.[ccy] ?? ledger?.balances[ccy]} ccy={ccy} source={b ? `Batch · ${b.policy.label}` : "Posted position"} />
      <div className="split">
        <Card title="Batch" aside={b && <Chip kind={STATUS[b.status][1]}>{STATUS[b.status][0]}</Chip>}>
          {list.data?.batches?.length > 1 && <label className="pane-tools">Batch <select value={id ?? ""} onChange={(e) => setBatchId(e.target.value)}>
            {list.data.batches.map((x: Any) => <option key={x.id} value={x.id}>{when(x.created_at)} · {x.policy.label} · {x.status}{x.replay_of ? " (replay)" : ""}</option>)}</select></label>}
          {!id && list.state === "ready" && <Empty title="No batch yet" action={<Btn kind="primary" onClick={() => go("workbench")}>Go to payment matching</Btn>}>Run a rehearsal, then draft a batch from Policy A or B.</Empty>}
          <LoadState s={id ? one.state : list.state} msg={one.msg || list.msg} retry={() => { void one.reload(); void list.reload(); }} />
          {b && one.state === "ready" && (
            <div className="draft">
              <Eyebrow>Decision note</Eyebrow>
              <h2 className="note-h">{b.plan.groups.length} match group{b.plan.groups.length === 1 ? "" : "s"}, {b.plan.exceptions.filter((e: Any) => e.type === "duplicate_invoice").length} duplicate isolated</h2>
              <p className="muted">Prepared by {b.prepared_by.name} on {when(b.created_at)}. {b.simulated && "This is a simulated batch: LEDGER has no connection that can write to a bank or ERP."}</p>
              <ul className="note-list">
                {b.plan.groups.flatMap((g: Any) => g.allocations.map((a: Any) => (
                  <li key={g.key + a.bank_id + a.invoice_id}><button className="linkish" onClick={() => { setSel({ type: "alloc", id: "", bank: a.bank_id, invoice: a.invoice_id }); go("workbench"); }}>
                    {bank(a.bank_id)?.line_ref} → Invoice {inv(a.invoice_id)?.number}</button><span><Num minor={a.amount_minor} ccy={g.currency} /> <b className="t-ok">{ruleLabel(g.rule)}</b></span></li>)))}
                {b.plan.exceptions.filter((e: Any) => ["duplicate_invoice", "pending_receipt"].includes(e.type)).map((e: Any) => (
                  <li key={e.type + e.subject_id}><span>{e.type === "duplicate_invoice" ? `Copy of ${inv(e.subject_id)?.number ?? "invoice"}` : `Order ${e.detail.po_number}`}</span>
                    <b className="t-warn">{e.type === "duplicate_invoice" ? "Quarantine" : `Hold ${money(e.amount_minor, e.currency, true)}`}</b></li>))}
              </ul>
              {b.approval && <div className="approval"><Eyebrow>Approval</Eyebrow>
                <p><Chip kind={b.approval.status === "valid" ? "ok" : "danger"}>{b.approval.status}</Chip> by <b>{b.approval.reviewer.name}</b> for “{b.approval.action.replace(/_/g, " ")}”, expires {when(b.approval.expires_at)}.</p>
                <p className="muted mono">bound to input {b.approval.input_hash.slice(0, 16)}…</p>
                {b.approval.findings.map((f: Any, i: number) => <p key={i} className="hint"><Chip kind={f.severity === "blocker" ? "danger" : "warn"}>{f.code.replace(/_/g, " ")}</Chip> {f.message}</p>)}</div>}
              {b.status === "pending_approval" && b.can.approve_blocked_reason && <p className="banner banner-warn" role="note">{b.can.approve_blocked_reason}</p>}
              {b.status === "stale" && <p className="banner banner-danger" role="alert">Ledger data changed after this batch was prepared, so its approval no longer applies. Run a new rehearsal and draft again.</p>}
              <div className="actions">
                {b.status === "draft" && <Btn kind="primary" onClick={() => void act("submit")} disabled={!b.can.submit} busy={busy === "submit"}>Submit for approval</Btn>}
                {b.status === "pending_approval" && <><Btn kind="primary" onClick={() => void act("approve")} disabled={!b.can.approve} busy={busy === "approve"} title={b.can.approve_blocked_reason ?? undefined}>Approve</Btn>
                  <Btn kind="ghost" onClick={() => void act("reject")} disabled={!me.permissions.includes("approve")}>Reject</Btn></>}
                {b.status === "approved" && <Btn kind="primary" onClick={() => void act("post")} disabled={!b.can.post} busy={busy === "post"}>Post simulated batch</Btn>}
                {b.status === "posted" && <Btn kind="danger" onClick={() => void act("reverse")} disabled={!b.can.reverse} busy={busy === "reverse"}>Reverse whole batch</Btn>}
                {b.status === "reversed" && <Btn kind="primary" onClick={() => void act("replay")} disabled={!b.can.replay} busy={busy === "replay"}>Replay batch</Btn>}
              </div>
              <div className="exports"><Eyebrow>Take it to the meeting</Eyebrow>
                {(["html", "csv", "json"] as const).map((f) => <Btn key={f} kind="ghost" onClick={() => void download(`/exports/batch/${b.id}.${f}`, `ledger-batch-${b.id.slice(0, 8)}.${f}`).catch(fail)}>{f === "html" ? "Printable brief" : f.toUpperCase()}</Btn>)}
                <span className="muted">{me.presenter ? "Presenter view: supplier names and references are hidden in exports." : `Exported for the ${me.role} role.`}</span></div>
            </div>)}
        </Card>
        <div className="stack">
          <Card title="History" aside={b && <span className="muted mono" title="Hash of the simulated position after posting">{b.balance_hash ? "balance " + b.balance_hash.slice(0, 10) : ""}</span>}>
            {!b ? <p className="muted">No batch selected.</p> : <ol className="timeline">{b.history.map((h: Any, i: number) => <li key={i}><b>{h.type.replace(/_/g, " ")}</b><span className="muted"> · {h.actor} · {when(h.ts)}</span>
              {h.payload.balance_hash && <span className="mono muted"> · {h.payload.balance_hash.slice(0, 10)}</span>}</li>)}</ol>}
            {b && <p className="hint">{b.journal_rows} journal rows. Reversal adds compensating rows; it never deletes.</p>}
          </Card>
          <Card><Eyebrow>Appearance studio</Eyebrow><StudioPanel compact /></Card>
        </div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ Import

const KINDS: [string, string, string][] = [["bank_csv", "Bank statement (CSV)", ".csv"], ["invoice_pdf", "Invoice (PDF with text layer)", ".pdf"], ["invoice_csv", "Invoices (CSV)", ".csv"],
  ["po_csv", "Purchase-order lines (CSV)", ".csv"], ["receipt_csv", "Goods receipts (CSV)", ".csv"], ["fx_csv", "Exchange rates (CSV)", ".csv"]];

export function Imports() {
  const { me, refresh, fail, toast } = useApp();
  const list = useLoad("/imports");
  const [kind, setKind] = useState("bank_csv");
  const [cur, setCur] = useState<Any>(null);
  const [edit, setEdit] = useState<Any>(null);
  const [busy, setBusy] = useState(false);
  const can = me.permissions.includes("import");
  const upload = async (file: File | undefined) => {
    if (!file) return;
    const form = new FormData(); form.append("kind", kind); form.append("file", file);
    setBusy(true);
    try { setCur(await api("/imports", { form })); await list.reload(); } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const doAct = async (id: string, action: string) => {
    setBusy(true);
    try { const r = await api(`/imports/${id}/${action}`, { method: "POST" }); if (action === "reprocess") setCur(r); else { setCur(await api(`/imports/${id}`)); toast("ok", action === "commit" ? `Committed ${r.created} record(s). ${r.quarantined.length} duplicate(s) quarantined.` : `Reverted ${r.reverted} record(s). The original file is kept.`); }
      await Promise.all([list.reload(), refresh()]); } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const fields = cur?.rows?.[0] ? Object.keys(cur.rows.find((r: Any) => Object.keys(r.parsed).length)?.parsed ?? {}).filter((k) => !["lines", "field_confidence"].includes(k)) : [];
  return (
    <>
      <PageHead title="Import" />
      <div className="split">
        <Card title="Add a file">
          {!can ? <Empty title="Your role cannot import">Ask a preparer or an administrator.</Empty> : (
            <div className="form">
              <label>What is this file?<select value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
              <label className="file">Choose a file<input type="file" accept={KINDS.find((k) => k[0] === kind)?.[2]} onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} disabled={busy} /></label>
              <p className="hint">Files are previewed first. Nothing reaches the ledger until you commit. Limit {Math.round(me.capabilities.limits.max_upload_bytes / 1e6)} MB, {me.capabilities.limits.max_rows} rows, {me.capabilities.limits.max_pdf_pages} PDF pages.</p>
              <p className="hint"><Chip kind="muted">Not available</Chip> Direct bank or ERP connections. {me.capabilities.ocr.detail}</p>
            </div>)}
        </Card>
        <Card title="Imports" aside={<span className="count">{list.data?.imports?.length ?? 0}</span>}>
          <LoadState s={list.state} msg={list.msg} retry={() => void list.reload()} />
          {list.state === "ready" && list.data.imports.length === 0 && <Empty title="No imports yet" />}
          <ul className="rows">{(list.data?.imports ?? []).map((i: Any) => (
            <li key={i.id}><button className={"row" + (cur?.id === i.id ? " row-on" : "")} onClick={() => void api(`/imports/${i.id}`).then(setCur).catch(fail)}>
              <span className="row-main"><span className="row-amt">{i.document.filename}</span><Chip kind={i.status === "committed" ? "ok" : i.status === "reverted" ? "warn" : "info"}>{i.status}</Chip></span>
              <span className="row-sub">{KINDS.find((k) => k[0] === i.kind)?.[1]} · {i.stats.accepted} accepted · {i.stats.rejected} rejected · {when(i.created_at)}</span></button></li>))}</ul>
        </Card>
      </div>
      {cur && (
        <Card title={`Preview · ${cur.document.filename}`} aside={<><Chip kind={cur.status === "preview" ? "info" : cur.status === "committed" ? "ok" : "warn"}>{cur.status}</Chip>
          {cur.status === "preview" && can && <Btn kind="primary" onClick={() => void doAct(cur.id, "commit")} busy={busy} disabled={!cur.stats.accepted}>Commit {cur.stats.accepted} row(s)</Btn>}
          {cur.status === "committed" && can && <Btn kind="ghost" onClick={() => void doAct(cur.id, "revert")} busy={busy}>Revert import</Btn>}
          {cur.status !== "preview" && can && <Btn kind="ghost" onClick={() => void doAct(cur.id, "reprocess")} busy={busy}>Reprocess original</Btn>}</>}>
          <p className="hint mono">document fingerprint {cur.document.sha256.slice(0, 24)}… · parser {cur.parser_version} · {cur.stats.flagged} flagged · {cur.stats.corrected} corrected by a person</p>
          <div className="tbl-wrap"><table className="tbl"><thead><tr><th scope="col">Row</th><th scope="col">Status</th><th scope="col" className="r">Confidence</th>{fields.map((f) => <th scope="col" key={f}>{f.replace(/_/g, " ")}</th>)}<th scope="col">Flags or reason</th><th scope="col"><span className="sr">Edit</span></th></tr></thead>
            <tbody>{cur.rows.map((r: Any) => (
              <tr key={r.id}><td className="num">{r.row_no}</td><td><Chip kind={r.status === "accepted" ? "ok" : "danger"}>{r.status}</Chip></td><td className="r num">{r.status === "accepted" ? Math.round(r.confidence * 100) + "%" : "—"}</td>
                {fields.map((f) => <td key={f} className={f.endsWith("_minor") ? "r num" : ""}>{f.endsWith("_minor") ? money(r.parsed[f], r.parsed.currency) : String(r.parsed[f] ?? "—")}</td>)}
                <td>{r.reason ?? (r.flags.length ? r.flags.map((x: string) => x.replace(/_/g, " ")).join(", ") : "—")}{r.corrected && <Chip kind="info">Human correction</Chip>}</td>
                <td>{cur.status === "preview" && can && <Btn kind="ghost" onClick={() => setEdit({ row: r, fields: {} })}>Correct</Btn>}</td></tr>))}</tbody></table></div>
        </Card>)}
      {edit && <Dialog title={`Correct row ${edit.row.row_no}`} onClose={() => setEdit(null)} footer={<><Btn kind="ghost" onClick={() => setEdit(null)}>Cancel</Btn>
        <Btn kind="primary" onClick={() => void api(`/imports/${cur.id}/rows/${edit.row.id}`, { method: "PATCH", body: { fields: edit.fields } }).then((r) => { setCur(r); setEdit(null); }).catch(fail)}>Save correction</Btn></>}>
        <p className="hint">Enter only what needs changing. Amounts are decimals in the document currency. The original file is not modified.</p>
        <div className="form">{(cur.kind === "bank_csv" ? ["amount", "posting_date", "currency", "counterparty", "reference"] : cur.kind.startsWith("invoice") ? ["supplier", "number", "total", "tax", "issue_date", "due_date", "currency"]
          : cur.kind === "po_csv" ? ["po_number", "line_no", "qty", "unit_price", "currency"] : cur.kind === "receipt_csv" ? ["po_number", "line_no", "qty", "received_date"] : ["base", "quote", "rate", "rate_date"]).map((f) => (
          <label key={f}>{f.replace(/_/g, " ")}<input value={edit.fields[f] ?? ""} placeholder={String(edit.row.raw[f] ?? edit.row.parsed[f] ?? "")} onChange={(e) => setEdit({ ...edit, fields: { ...edit.fields, [f]: e.target.value } })} /></label>))}</div>
      </Dialog>}
    </>
  );
}

// ------------------------------------------------------------------ Runs & evidence, history

export function Runs() {
  const { openRun, go, fail, ledger } = useApp();
  const list = useLoad("/runs", [ledger?.as_of]);
  const [sel, setSel] = useState<string | null>(null);
  const trace = useLoad(sel ? `/runs/${sel}/trace` : null, [sel]);
  const SRC: Record<string, string> = { deterministic: "Rules, no model", model_live: "Model (live)", model_mock: "Model test double", replay: "Recorded replay" };
  return (
    <>
      <PageHead title="Runs & evidence" />
      <div className="split">
        <Card title="Saved runs" aside={<span className="count">{list.data?.runs?.length ?? 0}</span>}>
          <LoadState s={list.state} msg={list.msg} retry={() => void list.reload()} />
          {list.state === "ready" && list.data.runs.length === 0 && <Empty title="No runs yet">Rehearsals and investigations are saved here with their evidence.</Empty>}
          <ul className="rows">{(list.data?.runs ?? []).map((r: Any) => (
            <li key={r.id}><button className={"row" + (sel === r.id ? " row-on" : "")} onClick={() => setSel(r.id)}>
              <span className="row-main"><span className="row-amt">{r.kind === "rehearsal" ? "Rehearsal" : "Investigation"}</span><Chip kind={r.status === "succeeded" ? "ok" : r.status === "failed" ? "danger" : "info"}>{r.status}</Chip></span>
              <span className="row-sub">{when(r.created_at)} · {r.kind === "rehearsal" ? `${r.headline?.newly_accepted ?? 0} newly accepted by B` : r.params.question}</span></button></li>))}</ul>
        </Card>
        <Card title="Trace" aside={sel && <><Btn kind="ghost" onClick={() => void download(`/exports/run/${sel}.json`, `ledger-run-${sel.slice(0, 8)}.json`).catch(fail)}>Download JSON</Btn>
          {list.data?.runs.find((r: Any) => r.id === sel)?.kind === "rehearsal" && <Btn onClick={() => { void openRun(sel); go("workbench"); }}>Open in workbench</Btn>}</>}>
          {!sel ? <Empty title="Select a run">Each step shows the decision, the tool, sanitised parameters, duration, cost and where it came from.</Empty> : <LoadState s={trace.state} msg={trace.msg} retry={() => void trace.reload()} />}
          {sel && trace.state === "ready" && (trace.data.trace.length === 0 ? <Empty title="No trace steps recorded for this run" /> : (
            <div className="tbl-wrap"><table className="tbl"><thead><tr><th scope="col">#</th><th scope="col">Role</th><th scope="col">Decision</th><th scope="col">Tool</th><th scope="col">Parameters</th><th scope="col" className="r">Duration</th><th scope="col">Cost</th><th scope="col">Source</th></tr></thead>
              <tbody>{trace.data.trace.map((t: Any, i: number) => (
                <tr key={i}><td className="num">{t.step}</td><td>{t.role}</td><td>{t.decision}</td><td className="mono">{t.tool ?? "—"}</td><td><code>{JSON.stringify(t.params)}</code></td><td className="r num">{t.duration_ms} ms</td>
                  <td className="num">{t.cost.tokens ? `${t.cost.tokens} tokens · ${t.cost.amount === "unknown" ? "price unknown" : t.cost.amount}` : "none"}</td><td><Chip kind={t.source === "deterministic" ? "muted" : t.source === "model_live" ? "info" : "warn"}>{SRC[t.source]}</Chip></td></tr>))}</tbody></table></div>))}
        </Card>
      </div>
    </>
  );
}

export function History() {
  const { ledger } = useApp();
  const h = useLoad("/history", [ledger?.as_of]);
  return (
    <>
      <PageHead title="Review history" />
      <div className="split">
        <Card title="Activity" aside={<span className="count">{h.data?.events?.length ?? 0}</span>}>
          <LoadState s={h.state} msg={h.msg} retry={() => void h.reload()} />
          {h.state === "ready" && h.data.events.length === 0 && <Empty title="Nothing has happened in this workspace yet" />}
          <ol className="timeline">{(h.data?.events ?? []).map((e: Any) => <li key={e.id}><b>{e.action.replace(/[._]/g, " ")}</b><span className="muted"> · {e.actor} · {when(e.ts)}</span></li>)}</ol>
        </Card>
        <Card title="Human decisions" aside={<Chip kind="info">Kept apart from model suggestions</Chip>}>
          {h.state === "ready" && h.data.decisions.length === 0 && <Empty title="No recorded decisions">Releases from quarantine and confirmed duplicates appear here with their reason.</Empty>}
          <ul className="note-list">{(h.data?.decisions ?? []).map((d: Any, i: number) => <li key={i}><span><b>{d.action.replace(/_/g, " ")}</b> · {d.actor} · {when(d.ts)}<br /><span className="muted">{d.note}</span></span></li>)}</ul>
        </Card>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ Settings

export function Settings() {
  const { me, refresh, fail, toast, appearance } = useApp();
  const caps = me.capabilities;
  const admin = me.permissions.includes("settings");
  const put = async (body: Any, msg: string) => { try { const r = await api("/workspace/settings", { method: "PUT", body }); await refresh(); toast(r.invalidated_batches?.length ? "warn" : "ok", r.invalidated_batches?.length ? `${msg} ${r.invalidated_batches.length} pending batch(es) were rechecked and marked stale.` : msg); } catch (e) { fail(e); } };
  return (
    <>
      <PageHead title="Settings" />
      <div className="split">
        <div className="stack">
          <Card title="Working mode" aside={<Chip kind="info">{me.workspace.mode}</Chip>}>
            <div className="modes" role="radiogroup" aria-label="Working mode">
              {(["offline", "assisted", "bounded"] as const).map((k) => (
                <label key={k} className={"mode" + (me.workspace.mode === k ? " mode-on" : "")}>
                  <input type="radio" name="mode" checked={me.workspace.mode === k} disabled={!admin} onChange={() => void put({ mode: k }, `Mode set to ${k}. Validated work is kept.`)} />
                  <span><b>{k === "bounded" ? "Bounded automation" : k[0].toUpperCase() + k.slice(1)}</b><br /><span className="muted">{caps.modes[k].detail}</span>
                    {k === "bounded" && <><br /><span className="mono muted">allowlist: {caps.modes.bounded.allowlist.join(", ")}</span></>}</span></label>))}
            </div>
            <p className="hint"><Chip kind={caps.provider.configured ? "ok" : "muted"}>{caps.provider.configured ? `Provider: ${caps.provider.provider} · ${caps.provider.model}` : "No model provider"}</Chip> {caps.provider.unavailable_reason ?? `Pricing ${caps.provider.pricing}. Limits: ${caps.provider.limits.max_tokens_per_run} tokens and ${caps.provider.limits.max_cost_per_run} cost units per run.`}</p>
            <p className="hint"><Chip kind="muted">Not available</Chip> {caps.external_posting.detail}</p>
            {admin && <label className="check"><input type="checkbox" checked={me.workspace.llm_data_authorized} onChange={(e) => void put({ llm_data_authorized: e.target.checked }, "Model data authorisation updated.")} /> Allow this workspace's data to be sent to the configured model provider</label>}
            {!admin && <p className="hint">Only an administrator can change the mode.</p>}
          </Card>
          {admin && <Card title="Workspace default appearance"><p className="muted">People who have not chosen their own appearance see this default. Personal choices always win.</p>
            <Btn onClick={() => void put({ theme: appearance }, "Workspace default appearance saved.")}>Use my current appearance as the workspace default</Btn></Card>}
        </div>
        <Card title="Appearance studio"><StudioPanel /></Card>
      </div>
    </>
  );
}
