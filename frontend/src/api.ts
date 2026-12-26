/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = any;
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public extra: Any = {}) { super(message); }
}
let token: string | null = null;
try { token = localStorage.getItem("ledger.token"); } catch { /* storage unavailable */ }
export const getToken = () => token;
export function setToken(t: string | null) {
  token = t;
  try { t ? localStorage.setItem("ledger.token", t) : localStorage.removeItem("ledger.token"); } catch { /* ignore */ }
}

export async function api<T = Any>(path: string, opts: { method?: string; body?: unknown; form?: FormData; idem?: string } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (opts.idem) headers["Idempotency-Key"] = opts.idem;
  let res: Response;
  try {
    res = await fetch("/api" + path, { method: opts.method ?? (opts.body !== undefined || opts.form ? "POST" : "GET"), headers, body: opts.form ?? (opts.body !== undefined ? JSON.stringify(opts.body) : undefined) });
  } catch {
    throw new ApiError(0, "offline", "The server cannot be reached. Check the connection and retry.");
  }
  const text = await res.text();
  let data: Any = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!res.ok) {
    const e = data?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? `Request failed (${res.status})`, e);
  }
  return data as T;
}

export async function blob(path: string): Promise<Blob> {
  const res = await fetch("/api" + path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) throw new ApiError(res.status, "error", `Download failed (${res.status})`);
  return res.blob();
}

export async function download(path: string, filename: string) {
  const url = URL.createObjectURL(await blob(path));
  const a = document.createElement("a");
  a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** Follow a run's server-sent events. Reconnects from the last sequence seen and drops anything already delivered. */
export async function streamRun(runId: string, onEvent: (e: Any) => void, signal: AbortSignal): Promise<void> {
  let last = 0;
  for (let attempt = 0; attempt < 6 && !signal.aborted; attempt++) {
    try {
      const res = await fetch(`/api/runs/${runId}/events?after=${last}`, { headers: { Authorization: `Bearer ${token}` }, signal });
      if (!res.ok || !res.body) throw new Error("stream failed");
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i: number;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const block = buf.slice(0, i); buf = buf.slice(i + 2);
          const ev = /^event: (.+)$/m.exec(block)?.[1];
          const data = /^data: (.+)$/m.exec(block)?.[1];
          if (!ev || !data) continue;
          if (ev === "stream.end") return;
          const obj = JSON.parse(data);
          if (obj.seq > last) { last = obj.seq; onEvent(obj); }
        }
      }
    } catch {
      if (signal.aborted) return;
      await new Promise((r) => setTimeout(r, 400 * (attempt + 1)));
    }
  }
}

const EXP: Record<string, number> = { JPY: 0, KRW: 0, KWD: 3, BHD: 3, OMR: 3 };
export function money(minor: number | null | undefined, ccy: string | null | undefined, trim = false): string {
  if (minor === null || minor === undefined || !ccy) return "—";
  const e = EXP[ccy] ?? 2;
  const whole = trim && minor % 10 ** e === 0;
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: ccy, minimumFractionDigits: whole ? 0 : e, maximumFractionDigits: whole ? 0 : e }).format(minor / 10 ** e);
}
export const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—");
