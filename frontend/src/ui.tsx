import { type ReactNode, useEffect, useId, useRef } from "react";
import { money } from "./api";
import { useApp } from "./store";

export function Num({ minor, ccy, trim, className = "" }: { minor: number | null | undefined; ccy?: string | null; trim?: boolean; className?: string }) {
  return <span className={"num " + className}>{money(minor, ccy, trim)}</span>;
}

const ICON: Record<string, string> = { ok: "✓", warn: "!", danger: "✕", info: "i", muted: "·" };
/** Status is always carried by an icon and a word, never by colour alone. */
export function Chip({ kind = "muted", children, title }: { kind?: "ok" | "warn" | "danger" | "info" | "muted"; children: ReactNode; title?: string }) {
  return <span className={"chip chip-" + kind} title={title}><span aria-hidden="true" className="chip-i">{ICON[kind]}</span>{children}</span>;
}

export function Btn({ children, onClick, kind = "default", disabled, title, busy, type = "button", ...rest }: { children: ReactNode; onClick?: () => void; kind?: "default" | "primary" | "ghost" | "danger";
  disabled?: boolean; title?: string; busy?: boolean; type?: "button" | "submit"; [k: string]: unknown }) {
  return <button type={type} className={"btn btn-" + kind} onClick={onClick} disabled={disabled || busy} title={title} aria-busy={busy || undefined} {...rest}>{children}</button>;
}

export function Card({ title, aside, children, className = "", label }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; label?: string }) {
  return (
    <section className={"card " + className} aria-label={label}>
      {(title || aside) && <header className="card-h">{title && <h2>{title}</h2>}{aside && <div className="card-aside">{aside}</div>}</header>}
      {children}
    </section>
  );
}

export function Eyebrow({ children }: { children: ReactNode }) { return <p className="eyebrow">{children}</p>; }

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty" role="status"><strong>{title}</strong>{children && <p>{children}</p>}{action}</div>;
}

export function Dialog({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab" && ref.current) {
        const f = Array.from(ref.current.querySelectorAll<HTMLElement>("button:not([disabled]), [href], input:not([hidden]):not([disabled]), select, textarea, [tabindex]:not([tabindex='-1'])")).filter((el) => el.offsetParent !== null);
        if (!f.length) return;
        if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("keydown", onKey); prev?.focus(); };
  }, [onClose]);
  return (
    <div className="scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={"dialog" + (wide ? " dialog-wide" : "")} role="dialog" aria-modal="true" aria-labelledby={id} ref={ref}>
        <header className="card-h"><h2 id={id}>{title}</h2><Btn kind="ghost" onClick={onClose} aria-label="Close dialog">Close</Btn></header>
        <div className="dialog-b">{children}</div>
        {footer && <footer className="dialog-f">{footer}</footer>}
      </div>
    </div>
  );
}

export function Toasts() {
  const { toasts } = useApp();
  return <div className="toasts" role="status" aria-live="polite">{toasts.map((t) => <div key={t.id} className={"toast toast-" + t.kind}><span aria-hidden="true">{ICON[t.kind]}</span> {t.text}</div>)}</div>;
}

export function PageHead({ title, children }: { title: string; children?: ReactNode }) {
  const { me, stale } = useApp();
  const ws = me?.workspace;
  return (
    <div className="page-head">
      <div>
        <Eyebrow>Financial reconciliation <span aria-hidden="true">/</span> {ws?.kind === "demo" ? `Demo · ${ws.dataset === "month_end" ? "month-end sample" : "acceptance case"}` : ws?.name}</Eyebrow>
        <h1>{title}</h1>
      </div>
      <div className="page-head-r">
        {stale && <Chip kind="info">Refreshing</Chip>}
        {me?.presenter && <Chip kind="warn">Presenter view · details hidden</Chip>}
        <Chip kind={ws?.kind === "demo" ? "info" : "muted"}>{ws?.kind === "demo" ? "Synthetic workspace" : "Workspace data"}</Chip>
        {children}
      </div>
    </div>
  );
}

/** Headline figures. Every value is computed by the engine for the data on screen. */
export function Kpis({ summary, ccy, source }: { summary: Record<string, number> | undefined; ccy: string; source: string }) {
  const s = summary ?? {};
  const items: [string, number | undefined, string][] = [["Payment", s.payments_minor, "Total of bank payment lines in scope"], ["Unallocated", s.unallocated_minor, "Payments minus allocations"],
    ["Pending receipt", s.pending_receipt_minor, "Ordered but not yet received, at unit price"]];
  return (
    <section className="kpis card" aria-label={`Headline figures, ${source}`}>
      {items.map(([label, v, hint]) => (
        <div className="kpi" key={label} title={hint}><Num minor={v ?? 0} ccy={ccy} trim className="kpi-v" /><span className="kpi-l">{label}</span></div>
      ))}
      <div className="kpi kpi-meta"><span className="kpi-l">{source}</span>{s.quarantined_count ? <Chip kind="warn">{s.quarantined_count} duplicate quarantined</Chip> : <Chip kind="ok">No duplicates held</Chip>}</div>
    </section>
  );
}

export const recLabel = (ledger: { bank_lines: { id: string; line_ref: string }[]; invoices: { id: string; number: string }[] } | null, ref: string) => {
  const [t, id] = ref.split(":");
  if (t === "invoice") return "Invoice " + (ledger?.invoices.find((i) => i.id === id)?.number ?? id.slice(0, 6));
  if (t === "bank_line") return "Bank line " + (ledger?.bank_lines.find((b) => b.id === id)?.line_ref ?? id.slice(0, 6));
  if (t === "po_line") return "Order line";
  if (t === "receipt") return "Receipt";
  return ref;
};
