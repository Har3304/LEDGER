import { useState } from "react";
import { api } from "./api";
import { AskPanel } from "./Ask";
import { Approval, Exceptions, History, Imports, Runs, Settings } from "./pages";
import { PAGES, useApp } from "./store";
import { StudioDrawer } from "./Studio";
import { PRESETS, type PresetId } from "./theme";
import { Btn, Chip, Empty, Toasts } from "./ui";
import { Workbench } from "./Workbench";

function Logo() {
  return <span className="logo"><svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true"><rect x="6" y="6" width="20" height="20" rx="4" fill="none" stroke="currentColor" strokeWidth="2.4" transform="rotate(12 16 16)" />
    <rect x="11" y="11" width="10" height="10" rx="2" fill="none" stroke="currentColor" strokeWidth="2" transform="rotate(12 16 16)" /><circle cx="16" cy="16" r="2.2" fill="currentColor" /></svg><b>LEDGER</b></span>;
}

function Entry() {
  const { signIn, fail } = useApp();
  const [mode, setMode] = useState<"login" | "create">("login");
  const [f, setF] = useState({ email: "", password: "", name: "", workspace_name: "" });
  const [busy, setBusy] = useState("");
  const demo = async (dataset: string, presenter = false) => { setBusy(dataset + presenter); try { await signIn((await api("/demo/session", { body: { persona: presenter ? "viewer" : "preparer", dataset, presenter } })).token); } catch (e) { fail(e); } finally { setBusy(""); } };
  const submit = async () => {
    setBusy("form");
    try { await signIn((await api(mode === "login" ? "/auth/login" : "/auth/register-workspace", { body: mode === "login" ? { email: f.email, password: f.password } : f })).token); } catch (e) { fail(e); } finally { setBusy(""); }
  };
  return (
    <main className="entry">
      <div className="entry-main">
        <Logo />
        <h1>Rehearse the close before you post it.</h1>
        <p className="lede">Compare two tolerance policies on the same ledger, see every discrepancy the looser one would accept, and undo a whole simulated batch without losing its history.</p>
        <div className="actions">
          <Btn kind="primary" onClick={() => void demo("acceptance")} busy={busy === "acceptancefalse"}>Open the demo</Btn>
          <Btn onClick={() => void demo("month_end")} busy={busy === "month_endfalse"}>Demo with a month-end sample</Btn>
          <Btn kind="ghost" onClick={() => void demo("acceptance", true)} busy={busy === "acceptancetrue"}>Presenter view</Btn>
        </div>
        <p className="hint"><Chip kind="info">Synthetic data</Chip> The demo is an isolated workspace with invented records. It runs the same import, matching and approval code as a real workspace. Nothing is ever posted to a bank.</p>
      </div>
      <form className="card entry-form" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <div className="seg" role="group" aria-label="Account"><button type="button" className={mode === "login" ? "on" : ""} aria-pressed={mode === "login"} onClick={() => setMode("login")}>Sign in</button>
          <button type="button" className={mode === "create" ? "on" : ""} aria-pressed={mode === "create"} onClick={() => setMode("create")}>New workspace</button></div>
        <div className="form">
          {mode === "create" && <><label>Workspace name<input required value={f.workspace_name} onChange={(e) => setF({ ...f, workspace_name: e.target.value })} /></label>
            <label>Your name<input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label></>}
          <label>Email<input type="email" required autoComplete="username" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          <label>Password{mode === "create" && " (10 characters or more)"}<input type="password" required minLength={mode === "create" ? 10 : 1} autoComplete={mode === "create" ? "new-password" : "current-password"} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
          <Btn kind="primary" type="submit" busy={busy === "form"}>{mode === "login" ? "Sign in" : "Create an empty workspace"}</Btn>
          {mode === "create" && <p className="hint">A new workspace starts empty. Sample records are never added to it.</p>}
        </div>
      </form>
    </main>
  );
}

function Shell() {
  const { me, page, go, signIn, signOut, refresh, appearance, commit, setStudioOpen, setAskOpen, fail, toast, startRun } = useApp();
  const demo = me.workspace.kind === "demo";
  const persona = async (p: string, presenter = false) => { try { await signIn((await api("/demo/persona", { body: { persona: p, presenter } })).token); } catch (e) { fail(e); } };
  const reset = async (dataset: string) => { try { await api("/demo/reset", { body: { dataset } }); await signIn(localStorage.getItem("ledger.token")!); toast("ok", "Demo reset. Records were re-imported from the sample files."); void startRun({ quiet: true }); } catch (e) { fail(e); } };
  return (
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <header className="top">
        <Logo />
        <nav aria-label="Main"><ul>{PAGES.map(([p, label]) => <li key={p}><a href={"#/" + p} aria-current={page === p ? "page" : undefined} className={page === p ? "on" : ""}>{label}</a></li>)}</ul></nav>
        <div className="top-r">
          {me.workspaces.length > 1 && <label className="sr-label"><span className="sr">Workspace</span><select value={me.workspace.id} onChange={(e) => void api("/auth/switch", { body: { workspace_id: e.target.value } }).then((r) => signIn(r.token)).catch(fail)}>
            {me.workspaces.map((w: { id: string; name: string }) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></label>}
          <label className="sr-label"><span className="sr">Appearance preset</span>
            <select value={appearance.preset} onChange={(e) => void commit({ ...appearance, preset: e.target.value as PresetId })}>{PRESETS.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <Btn kind="ghost" onClick={() => setStudioOpen(true)} aria-label="Open appearance studio">Studio</Btn>
          <Btn kind="ghost" onClick={() => setAskOpen(true)}>Ask</Btn>
          <span className="who" title={me.user.email ?? ""}>{me.user.name} · {me.role}</span>
          <Btn kind="ghost" onClick={signOut}>Sign out</Btn>
        </div>
      </header>
      {demo && (
        <div className="demobar" role="region" aria-label="Demo controls">
          <Chip kind="info">Demo</Chip>
          <label>Acting as <select value={me.presenter ? "presenter" : me.role} onChange={(e) => void (e.target.value === "presenter" ? persona("viewer", true) : persona(e.target.value))}>
            <option value="preparer">Asha · preparer</option><option value="approver">Ravi · approver</option><option value="viewer">Meera · viewer</option><option value="admin">Dev · admin</option><option value="presenter">Presenter view</option></select></label>
          <label>Sample <select value={me.workspace.dataset ?? "acceptance"} onChange={(e) => void reset(e.target.value)} disabled={me.presenter || me.role === "viewer"}><option value="acceptance">Acceptance case</option><option value="month_end">Month-end sample</option></select></label>
          <Btn kind="ghost" onClick={() => void reset(me.workspace.dataset ?? "acceptance")} disabled={me.presenter || me.role === "viewer"}>Reset demo</Btn>
          <Btn kind="ghost" onClick={() => void refresh()}>Refresh</Btn>
        </div>)}
      <main id="main" tabIndex={-1}>
        {page === "workbench" && <Workbench />}{page === "exceptions" && <Exceptions />}{page === "approval" && <Approval />}{page === "imports" && <Imports />}
        {page === "runs" && <Runs />}{page === "history" && <History />}{page === "settings" && <Settings />}
      </main>
      <footer className="foot"><span>LEDGER · close rehearsal</span><span>{me.workspace.mode} mode · simulated batches only</span></footer>
      <nav className="tabbar" aria-label="Main, compact">{PAGES.slice(0, 4).map(([p, label]) => <a key={p} href={"#/" + p} className={page === p ? "on" : ""} aria-current={page === p ? "page" : undefined}>{label.split(" ")[0]}</a>)}
        <button onClick={() => go(page === "settings" ? "runs" : "settings")}>{page === "settings" ? "Runs" : "Settings"}</button></nav>
      <AskPanel /><StudioDrawer />
    </div>
  );
}

export default function App() {
  const { me, load, error, refresh, signOut } = useApp();
  return (
    <>
      {load === "idle" && <Entry />}
      {load === "loading" && !me && <main className="entry"><div className="skeleton" role="status">Loading your workspace…</div></main>}
      {load === "offline" && !me && <main className="entry"><Empty title="The server cannot be reached" action={<Btn onClick={() => void refresh()}>Retry</Btn>}>{error}</Empty></main>}
      {(load === "error" || load === "denied") && !me && <main className="entry"><Empty title={load === "denied" ? "Access denied" : "Something went wrong"} action={<><Btn onClick={() => void refresh()}>Retry</Btn><Btn kind="ghost" onClick={signOut}>Sign out</Btn></>}>{error}</Empty></main>}
      {me && <>{load === "offline" && <p className="banner banner-danger offline" role="alert"><b>Offline.</b> Showing the last data received. <Btn onClick={() => void refresh()}>Retry</Btn></p>}<Shell /></>}
      <Toasts />
    </>
  );
}
