import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { type Any, api, ApiError, getToken, setToken, streamRun } from "./api";
import { type Appearance, apply, DEFAULT, validate } from "./theme";

export type Sel = { type: "bank_line" | "invoice" | "po_line" | "alloc"; id: string; bank?: string; invoice?: string } | null;
export type Load = "idle" | "loading" | "ready" | "offline" | "denied" | "error";
export type Toast = { id: number; kind: "ok" | "warn" | "danger" | "info"; text: string };
export type Page = "workbench" | "exceptions" | "approval" | "imports" | "runs" | "history" | "settings";
export const PAGES: [Page, string][] = [["workbench", "Payment matching"], ["exceptions", "Exception review"], ["approval", "Batch approval"],
  ["imports", "Import"], ["runs", "Runs & evidence"], ["history", "Review history"], ["settings", "Settings"]];

type Ctx = {
  me: Any; ledger: Any; load: Load; stale: boolean; error: string; page: Page; go: (p: Page) => void;
  refresh: () => Promise<void>; signIn: (t: string) => Promise<void>; signOut: () => void;
  run: Any; shown: Any; events: Any[]; runBusy: boolean; startRun: (o?: { step?: boolean; quiet?: boolean }) => Promise<void>; advance: () => Promise<void>; cancelRun: () => Promise<void>; openRun: (id: string) => Promise<void>;
  sel: Sel; setSel: (s: Sel) => void; view: "a" | "b"; setView: (v: "a" | "b") => void;
  tol: { amount: number; days: number }; setTol: (t: { amount: number; days: number }) => void;
  filter: { q: string; state: string }; setFilter: (f: { q: string; state: string }) => void;
  toasts: Toast[]; toast: (kind: Toast["kind"], text: string) => void; fail: (e: unknown) => void;
  appearance: Appearance; saved: Appearance; preview: (a: Appearance) => void; commit: (a: Appearance) => Promise<void>; keep: () => Promise<void>; undo: () => void; resetAppearance: () => Promise<void>; previewing: boolean;
  askOpen: boolean; setAskOpen: (b: boolean) => void; studioOpen: boolean; setStudioOpen: (b: boolean) => void;
  batchId: string | null; setBatchId: (id: string | null) => void;
};
const C = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(C);

function initialAppearance(): Appearance {
  try { const v = validate(JSON.parse(localStorage.getItem("ledger.appearance") ?? "null")); if (v.ok) return v.value; } catch { /* ignore */ }
  return DEFAULT;
}
const pageFromHash = (): Page => (PAGES.find(([p]) => "#/" + p === location.hash)?.[0] ?? "workbench");

export function Provider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Any>(null);
  const [ledger, setLedger] = useState<Any>(null);
  const [load, setLoad] = useState<Load>(getToken() ? "loading" : "idle");
  const [stale, setStale] = useState(false);
  const [error, setError] = useState("");
  const [page, setPage] = useState<Page>(pageFromHash());
  const [run, setRun] = useState<Any>(null);
  const [events, setEvents] = useState<Any[]>([]);
  const [lastDone, setLastDone] = useState<Any>(null);
  const [runBusy, setRunBusy] = useState(false);
  const [sel, setSel] = useState<Sel>(null);
  const [view, setView] = useState<"a" | "b">("a");
  const [tol, setTol] = useState({ amount: 500, days: 3 });
  const [filter, setFilter] = useState({ q: "", state: "all" });
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [saved, setSaved] = useState<Appearance>(initialAppearance);
  const [appearance, setAppearance] = useState<Appearance>(saved);
  const [askOpen, setAskOpen] = useState(false);
  const [studioOpen, setStudioOpen] = useState(false);
  const [batchId, setBatchId] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const personal = useRef<boolean>((() => { try { return !!localStorage.getItem("ledger.appearance"); } catch { return false; } })());

  const toast = useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t.slice(-1), { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4500);
  }, []);
  const fail = useCallback((e: unknown) => toast("danger", e instanceof Error ? e.message : "Something went wrong"), [toast]);

  useEffect(() => { apply(appearance); }, [appearance]);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => apply(appearance);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [appearance]);
  useEffect(() => {
    const on = () => setPage(pageFromHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => { if (run?.result) setLastDone(run); }, [run]);
  // While a new non-step rehearsal is in flight, keep showing the last completed result instead of blanking the screen.
  const shown = run?.result ? run : run && !run.step_mode && ["queued", "running"].includes(run.status) && lastDone ? lastDone : run;
  const go = useCallback((p: Page) => { location.hash = "#/" + p; }, []);

  const refresh = useCallback(async () => {
    if (!getToken()) return;
    setStale(true);
    try {
      const [m, l] = await Promise.all([api("/me"), api("/ledger")]);
      setMe(m); setLedger(l); setLoad("ready"); setError("");
      // personal choice wins over the workspace default; the default applies only when nothing personal is stored
      const fromServer = m.prefs?.appearance ?? (personal.current ? null : m.workspace.theme?.preset ? m.workspace.theme : null);
      if (fromServer && !personal.current) { const v = validate(fromServer); if (v.ok) { setSaved(v.value); setAppearance(v.value); } }
      if (m.workspace.policies?.b) setTol((t) => (t.amount === 500 && t.days === 3 ? { amount: m.workspace.policies.b.amount_abs_minor, days: m.workspace.policies.b.date_window_days } : t));
    } catch (e) {
      const err = e as ApiError;
      if (err.status === 401) { setToken(null); setMe(null); setLedger(null); setLoad("idle"); }
      else { setLoad(err.code === "offline" ? "offline" : err.status === 403 ? "denied" : "error"); setError(err.message); }
    } finally { setStale(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  const signIn = useCallback(async (t: string) => { setToken(t); setRun(null); setLastDone(null); setEvents([]); setSel(null); setBatchId(null); setLoad("loading"); await refresh(); }, [refresh]);
  const signOut = useCallback(() => { void api("/auth/logout", { method: "POST" }).catch(() => undefined); setToken(null); setMe(null); setLedger(null); setRun(null); setLoad("idle"); }, []);

  const follow = useCallback((id: string) => {
    abort.current?.abort();
    const ac = new AbortController();
    abort.current = ac;
    setRunBusy(true);
    void streamRun(id, (e) => setEvents((x) => (x.some((y) => y.seq === e.seq) ? x : [...x, e])), ac.signal).then(async () => {
      if (ac.signal.aborted) return;
      try { setRun(await api(`/runs/${id}`)); } catch (e) { fail(e); }
      setRunBusy(false);
    });
  }, [fail]);

  const startRun = useCallback(async (o: { step?: boolean; quiet?: boolean } = {}) => {
    try {
      const r = await api("/runs", { body: { step_mode: !!o.step, policy_b: { amount_abs_minor: tol.amount, date_window_days: tol.days } } });
      setEvents([]); setRun(r);
      if (o.step) { follow(r.id); } else follow(r.id);
    } catch (e) { if (!o.quiet) fail(e); }
  }, [tol, follow, fail]);
  const advance = useCallback(async () => { if (!run) return; try { setRun(await api(`/runs/${run.id}/advance`, { method: "POST" })); follow(run.id); } catch (e) { fail(e); } }, [run, follow, fail]);
  const cancelRun = useCallback(async () => { if (!run) return; try { setRun(await api(`/runs/${run.id}/cancel`, { method: "POST" })); } catch (e) { fail(e); } }, [run, fail]);
  const openRun = useCallback(async (id: string) => {
    try { const r = await api(`/runs/${id}`); setRun(r); setEvents([]); follow(id); } catch (e) { fail(e); }
  }, [follow, fail]);

  const preview = useCallback((a: Appearance) => setAppearance(a), []);
  const commit = useCallback(async (a: Appearance) => {
    setAppearance(a); setSaved(a); personal.current = true;
    try { localStorage.setItem("ledger.appearance", JSON.stringify(a)); } catch { /* ignore */ }
    if (getToken()) { try { await api("/prefs", { method: "PUT", body: { appearance: a } }); } catch (e) { fail(e); } }
  }, [fail]);
  const keep = useCallback(() => commit(appearance), [appearance, commit]);
  const undo = useCallback(() => setAppearance(saved), [saved]);
  const resetAppearance = useCallback(async () => {
    personal.current = false;
    try { localStorage.removeItem("ledger.appearance"); } catch { /* ignore */ }
    const v = validate(me?.workspace?.theme?.preset ? me.workspace.theme : DEFAULT);
    const next = v.ok ? v.value : DEFAULT;
    setSaved(next); setAppearance(next);
    if (getToken()) { try { await api("/prefs", { method: "PUT", body: { appearance: null } }); } catch (e) { fail(e); } }
  }, [me, fail]);

  const value = useMemo<Ctx>(() => ({ me, ledger, load, stale, error, page, go, refresh, signIn, signOut, run, shown, events, runBusy, startRun, advance, cancelRun, openRun, sel, setSel, view, setView,
    tol, setTol, filter, setFilter, toasts, toast, fail, appearance, saved, preview, commit, keep, undo, resetAppearance, previewing: JSON.stringify(appearance) !== JSON.stringify(saved),
    askOpen, setAskOpen, studioOpen, setStudioOpen, batchId, setBatchId }),
  [me, ledger, load, stale, error, page, go, refresh, signIn, signOut, run, shown, events, runBusy, startRun, advance, cancelRun, openRun, sel, view, tol, filter, toasts, toast, fail, appearance, saved, preview, commit, keep, undo, resetAppearance, askOpen, studioOpen, batchId]);
  return <C.Provider value={value}>{children}</C.Provider>;
}
