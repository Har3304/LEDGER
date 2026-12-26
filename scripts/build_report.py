#!/usr/bin/env python3
"""Writes COMPLETION_REPORT.md and docs/BENCHMARK.md from the artefacts of the last `scripts/verify.sh` run.

Every number in the report is read from a log, a junit file or a results file produced by that run. The prose around
the numbers is the author's assessment and says so where it is a judgement.
"""
import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V = ROOT / "docs" / "verification"
cov = json.loads((V / "coverage.json").read_text())
reqs = {r["id"]: r for r in json.loads((ROOT / "docs" / "requirements.json").read_text())}
with (V / "commands.tsv").open() as fh:
    steps = list(csv.DictReader(fh, delimiter="\t"))
step = {s["step"]: s for s in steps}
env = dict(line.split(": ", 1) for line in (V / "environment.txt").read_text().splitlines() if ": " in line)
bench = json.loads((ROOT / "docs" / "benchmarks" / "results.json").read_text())
trace = json.loads((V / "sample_trace.json").read_text()) if (V / "sample_trace.json").exists() else []


def suite(path: Path) -> dict:
    if not path.exists():
        return {"collected": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0, "present": False}
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    t = sum(int(s.get("tests", 0)) for s in suites if not list(s.iter("testsuite"))[1:])
    f = sum(int(s.get("failures", 0)) for s in suites if not list(s.iter("testsuite"))[1:])
    e = sum(int(s.get("errors", 0)) for s in suites if not list(s.iter("testsuite"))[1:])
    k = sum(int(s.get("skipped", 0)) for s in suites if not list(s.iter("testsuite"))[1:])
    return {"collected": t, "passed": t - f - e - k, "failed": f, "errors": e, "skipped": k, "present": True}


S = {"backend (pytest, not browser)": suite(V / "pytest.junit.xml"), "browser (pytest + Chrome)": suite(V / "pytest-browser.junit.xml"), "frontend tokens (vitest)": suite(V / "vitest.junit.xml")}
code = lambda name: step.get(name, {}).get("exit_code", "not run")  # noqa: E731
tail = lambda name, n=1: "\n".join((V / f"{name}.log").read_text(errors="replace").strip().splitlines()[-n:]) if (V / f"{name}.log").exists() else "not run"  # noqa: E731
ver = lambda rid: reqs[rid]["verified"]  # noqa: E731
A = cov["all"]
crit = cov["critical"]
offline_gate = ["LEDGER-01", "LEDGER-02", "LEDGER-04", "AC-05", "PC-01", "PC-03", "EN-13", "AG-08", "AG-16"]
gate_ok = all(ver(r) for r in offline_gate) and all(v["failed"] == 0 and v["errors"] == 0 for v in S.values() if v["present"]) and code("clean_install") == "0"
failed_crit = [r["id"] for r in reqs.values() if r["priority"] == "critical" and r["verification"] in ("fail", "blocked")]
verdict = ("**Demo-ready for the offline demonstration only.**" if gate_ok and not failed_crit else "**Prototype.**" if S["backend (pytest, not browser)"]["failed"] == 0 else "**Incomplete.**")
T = bench["totals"]
base, pa, pb = T["baseline_exact_reference"], T["ledger_policy_a"], T["ledger_policy_b"]
pct = lambda n, d: f"{n}/{d} = {n / d * 100:.2f}%" if d else "n/a"  # noqa: E731
inr = lambda m: f"₹{m / 100:,.2f}"  # noqa: E731


def rows_where(pred) -> str:
    out = [f"| {r['id']} | {r['priority']} | {r['requirement']} | {r['implementation']} | {r['verification']} | {r['limitation'] or '—'} | {r['next_action'] or '—'} |" for r in reqs.values() if pred(r)]
    return "\n".join(out) or "| none | | | | | | |"


# ---------------------------------------------------------------- BENCHMARK.md
bm = f"""# Benchmark: LEDGER matching against an exact-reference baseline

**Kind of evidence: synthetic.** Generated ledgers with known truth, produced by `backend/ledger/bench.py`. No customer data, no live model,
no other vendor's product. The generator and the matcher have the same author, so treat this as a regression harness, not as proof of benefit.

Reproduce: `cd backend && python -m ledger.bench --seeds {' '.join(map(str, bench['seeds']))} --payments {bench['payments_per_seed']} --out ../docs/benchmarks`
Raw results: `docs/benchmarks/results.json` (per seed and per method, with numerators and denominators). Run on {bench['generated_at']}, engine {bench['engine_version']}, Python {bench['python']}.

## Setup
- Seeds {bench['seeds']} ({bench['payments_per_seed']} payment scenarios each). These seeds were not used while writing the matcher. Sample size: {base['sample_size_bank_lines']} bank lines in total.
- Every method sees the identical ledgers.
- Scenario mix (probabilities): {json.dumps(bench['generator_mix'])}. Ten percent of invoices are re-sent as duplicates: exact, reformatted, or with a mistyped number.
- Baseline: exact invoice reference and exact amount only. Policy A: adds bounded amount matching, zero tolerance. Policy B: ±5.00 and 3 days. Full configuration is in the results file.

## Results

| Measure | Unit | Baseline: exact reference | LEDGER policy A | LEDGER policy B |
|---|---|---|---|---|
| False auto-match rate | wrong auto-matched bank lines / auto-matched bank lines | {pct(base['false_auto_match_rate']['numerator'], base['false_auto_match_rate']['denominator'])} | {pct(pa['false_auto_match_rate']['numerator'], pa['false_auto_match_rate']['denominator'])} | {pct(pb['false_auto_match_rate']['numerator'], pb['false_auto_match_rate']['denominator'])} |
| Amount left unexplained | unmatched payment value / total payment value | {inr(base['amount_left_unexplained']['numerator_minor'])} / {inr(base['amount_left_unexplained']['denominator_minor'])} = {base['amount_left_unexplained']['value'] * 100:.2f}% | {inr(pa['amount_left_unexplained']['numerator_minor'])} = {pa['amount_left_unexplained']['value'] * 100:.2f}% | {inr(pb['amount_left_unexplained']['numerator_minor'])} = {pb['amount_left_unexplained']['value'] * 100:.2f}% |
| Correct auto-matches | correct / bank lines that have a true match | {pct(base['match_recall']['numerator'], base['match_recall']['denominator'])} | {pct(pa['match_recall']['numerator'], pa['match_recall']['denominator'])} | {pct(pb['match_recall']['numerator'], pb['match_recall']['denominator'])} |
| Duplicate recall | injected duplicates quarantined / injected duplicates | {pct(base['duplicate_recall']['numerator'], base['duplicate_recall']['denominator'])} | same | same |
| False quarantines | invoices quarantined that were not duplicates | {base['duplicate_recall']['false_quarantines']} | same | same |
| Reviewer effort | bank lines left unmatched + tolerance-accepted groups to check | {base['reviewer_effort']['unmatched_bank_lines']} + {base['reviewer_effort']['tolerance_accepted_to_review']} = {base['reviewer_effort']['total_touches']} | {pa['reviewer_effort']['unmatched_bank_lines']} + {pa['reviewer_effort']['tolerance_accepted_to_review']} = {pa['reviewer_effort']['total_touches']} | {pb['reviewer_effort']['unmatched_bank_lines']} + {pb['reviewer_effort']['tolerance_accepted_to_review']} = {pb['reviewer_effort']['total_touches']} |
| Payments allocated to a quarantined invoice | count | {base['quarantined_absorbing_payment']} | {pa['quarantined_absorbing_payment']} | {pb['quarantined_absorbing_payment']} |

Duplicate quarantine happens at import and is the same code for every method, so the duplicate rows are one measurement, not a comparison.

## Regression: false auto-matches
The baseline made no wrong match. LEDGER's bounded matching did. Split by the evidence behind each match:

| Evidence tier | Policy A wrong / auto-matched | Policy B wrong / auto-matched |
|---|---|---|
| Identifier (invoice number in the bank reference) | {pct(pa['by_evidence']['identifier']['false'], pa['by_evidence']['identifier']['auto'])} | {pct(pb['by_evidence']['identifier']['false'], pb['by_evidence']['identifier']['auto'])} |
| Amount only (supplier and amount, no reference) | {pct(pa['by_evidence']['amount_only']['false'], pa['by_evidence']['amount_only']['auto'])} | {pct(pb['by_evidence']['amount_only']['false'], pb['by_evidence']['amount_only']['auto'])} |

Wrong matches by scenario: policy A {json.dumps(pa['false_by_kind'])}; policy B {json.dumps(pb['false_by_kind'])}.
Almost all come from the "coincidence" scenario: an unrelated payment whose amount equals the one open invoice of that supplier.

## What these results do and do not support
- Supported on this synthetic data: bounded matching explains more payment value and leaves fewer lines for a person; no payment ever reached a quarantined invoice.
- **Not supported: that bounded matching is safe to accept without review.** About one amount-only match in five was wrong here. The workbench marks these groups "Amount only · check", and the rehearsal posts nothing by itself, but the engine still counts them as matches.
- Duplicate recall is limited by mistyped numbers, which the supplier-plus-number rule cannot catch.
- Inconclusive: reviewer effort. It counts items, not minutes, and wrong amount-only matches would add rework that this count does not include.
- Nothing here is evidence about real ledgers, about time saved, or about any other product.

## Next step
Change amount-only groups from "matched" to "suggested, needs confirmation", then rerun this benchmark and report the new false auto-match rate and reviewer effort side by side with the figures above.
"""
(ROOT / "docs" / "BENCHMARK.md").write_text(bm)

# ---------------------------------------------------------------- COMPLETION_REPORT.md
cmd_rows = "\n".join(f"| `{s['step']}` | `{s['command'][:150].replace('|', '∣')}` | `{s['cwd']}` | {s['timestamp_utc']} | {'ok' if s['exit_code'] == '0' else 'FAILED'} | {s['exit_code']} | `{s['log']}` |" for s in steps)
suite_rows = "\n".join(f"| {k} | {v['collected']} | {v['passed']} | {v['failed']} | {v['errors']} | {v['skipped']} | 0 |" if v["present"] else f"| {k} | not run | | | | | |" for k, v in S.items())
cov_rows = "\n".join(f"| {k} | {c['N']} | {c['implemented_I']} | {c['partial']} | {c['missing']} | {c['verified_V']} | {c['failed']} | {c['blocked']} | {c['not_run']} | {c['implementation_coverage']} | {c['verified_coverage']} |" for k, c in cov.items() if k != "tests_seen")
theme_ok = all(S[k]["present"] and S[k]["failed"] == 0 and S[k]["errors"] == 0 and S[k]["skipped"] == 0 for k in ("browser (pytest + Chrome)", "frontend tokens (vitest)"))
theme_note = ("Both suites passed in this run, so every cell reads pass." if theme_ok else "**WARNING: the theme suites did not all pass or did not run in this run. Ignore the table above and read the logs.**")
t1 = trace[0] if trace else {"tools": [], "claims": [], "verifier": {"challenges": []}}
t2 = trace[1] if len(trace) > 1 else t1
mypy_last = tail("mypy")

report = f"""# LEDGER completion report

Generated by `scripts/build_report.py` on {env.get('date_utc', '?')} from the artefacts of `scripts/verify.sh`. Numbers come from logs in
`docs/verification/`. Judgements are marked as such. This report is self-audited (see section 1 and row HR-03).

Verification run: commit `{env.get('git_commit', '?')[:12]}` with {env.get('git_status_lines', '?')} uncommitted path(s) when the run started. The report, matrix and
logs produced by the run are committed afterwards, so they are one commit later. `docs/verification/MANIFEST.sha256` lists the hash of every tracked file at run time.
Environment: {env.get('os', '?')}, {env.get('uname', '?')}, {env.get('python', '?')}, Node {env.get('node', '?')}, {env.get('chrome', '?')}, {env.get('cpus', '?')} CPUs.
Provider credentials in the environment: {env.get('provider_credentials_in_env', '?')}. Docker daemon: {env.get('docker_daemon', '?')}. Windows: not available.

## 1. Executive verdict

{verdict}

This is a readiness judgement by the author. It is not a certification of security or reliability.

What works end to end, with evidence:
- The acceptance case through import, rehearsal, draft, approval by a second person, simulated posting, whole-batch reversal and replay, through the API, the browser UI and the exports (LEDGER-01, LEDGER-02, LEDGER-04).
- Two-policy rehearsal with a tolerance slider that previews and posts nothing.
- Workspace isolation and role permissions, including id guessing across tenants.
- Six themes in light and dark with automated contrast checks, at 390, 768 and 1440 px.
- A clean clone installs and runs the acceptance case with no credentials (`docs/verification/clean_install.log`, exit {code('clean_install')}).

Supported modes: **offline** is verified. **Assisted** and **bounded automation** work with the rule planner and with a scripted test double; **no real model has ever been called**, so their model behaviour is unverified.

Why not more than demo-ready: LEDGER-03 (assisted mode with a real model) is unverified; Windows, Docker and PostgreSQL were never run; the false auto-match rate regressed against the baseline; there has been no independent review.

Top three unresolved risks
1. **Amount-only matches are wrong too often.** On synthetic data {pct(pa['by_evidence']['amount_only']['false'], pa['by_evidence']['amount_only']['auto'])} of them were wrong under policy A, where the exact-reference baseline made none. A user who drafts a batch without reading the "Amount only · check" marks would carry wrong matches into approval.
2. **Assisted mode has never met a real model.** The tool allowlist, verifier and ceilings are tested against a scripted double. Real models fail in ways a script does not.
3. **Not hardened and not independently reviewed.** No TLS, MFA, login throttling, parser sandbox or encryption at rest; the author wrote the code, the tests and this report.

## 2. Scope and completion

Register: `scripts/register.py` → `docs/requirements.json` and `docs/REQUIREMENTS_MATRIX.md`. It was written after the engine, API and first tests, not before (HR-01, recorded as failed). No row was removed.

| Scope | N | Implemented I | Partial | Missing | Verified V | Failed | Blocked | Not run | Implementation coverage I/N | Verified coverage V/N |
|---|---|---|---|---|---|---|---|---|---|---|
{cov_rows}

- I counts only rows judged fully implemented. V counts rows that are fully implemented **and** whose verification passed.
- Rows that need a live external service are held at "not run" whatever their mock tests show: {', '.join(r['id'] for r in reqs.values() if 'Live validation is required' in r['note'])}.
- No row was marked "not applicable". Optional items (PostgreSQL, Docker, CI, Windows) stay in the denominator as partial, blocked or not run.
- These fractions count requirements. They say nothing about code quality or matching accuracy.

Rows that are not verified

| ID | Priority | Requirement | Implementation | Verification | Limitation or cause | Next action |
|---|---|---|---|---|---|---|
{rows_where(lambda r: not r['verified'])}

## 3. Functional inventory and evidence

| Feature | Code | Tests | State |
|---|---|---|---|
| Bank CSV, invoice PDF/CSV, PO, receipt, FX import with preview, correction, commit, revert, reprocess | `backend/ledger/ingest.py` | `tests/test_ingest.py`, `test_import_through_the_ui_*` | Working |
| Duplicate quarantine and human release | `engine.duplicate_candidates`, `ingest.requarantine`, `/api/actions/*` | `test_duplicate_invoice_handling_and_human_release` | Working; misses mistyped numbers |
| Matching: exact reference, bounded 1:n, n:1, m:n, credits, FX with dated rates | `backend/ledger/engine.py` | `tests/test_engine.py` | Working; amount-only tier unreliable |
| Partial payments | `Policy.allow_partial_payment` | `test_partial_payment_leaves_the_invoice_open` | Implemented, **off by default and not reachable from the UI** |
| Three-way receipt check, cash-flow projection | `engine.three_way`, `engine.cashflow` | `test_three_way_*`, `test_cashflow_*` | Working |
| Rehearsal runs: steps, events, step-through, cancel, resume | `backend/ledger/runs.py` | `tests/test_workflow.py` | Working |
| Batches: approval, simulated post, reverse, replay | `backend/ledger/batches.py` | `tests/test_acceptance.py`, `tests/test_workflow.py` | Working |
| Investigator and verifier | `backend/ledger/agents.py` | `tests/test_agents.py` | Rule planner working; model planner tested with a double only |
| Providers: Hugging Face, Groq, Ollama, replay | `backend/ledger/providers.py` | `tests/test_agents.py` | Adapters written; **no live call** |
| Auth, roles, tenant scoping, presenter redaction | `backend/ledger/security.py` | `tests/test_security.py` | Working |
| Exports: JSON, CSV, HTML | `backend/ledger/exports.py` | `test_ledger_04_*`, `test_exports_*` | Working; HTML is one fixed light style |
| Workbench, exception review, batch approval, import, runs, history, settings | `frontend/src/*.tsx` | `tests/test_browser.py` | Working |
| Appearance studio and tokens | `frontend/src/theme.ts`, `Studio.tsx`, `public/boot.js` | `theme.test.ts`, `test_theme_*`, `test_six_presets_*` | Working |

Placeholders, stubs and loose ends
- No TODO markers, disabled routes or screens backed by static data. The reference PNGs are not rendered anywhere.
- `create_draft` is in the automation allowlist vocabulary but nothing automates it.
- The demo sample files are generated in `backend/ledger/demo.py`. They are inputs; every figure on screen is computed from them by the normal services.
- "Connect" (bank or ERP connectors) does not exist; the Import screen says so.
- OCR does not exist; scanned PDFs are rejected with that reason.
- The workspace switcher appears only for accounts with more than one workspace and has no browser test.
- Multi-currency: the engine and API are per currency; the UI headline shows the base currency only.

## 4. Test and build evidence

Baseline: none. The repository was empty before this build, so there was nothing to run first.

Automated suites (final run)

| Suite | Collected | Passed | Failed | Errors | Skipped | Xfailed |
|---|---|---|---|---|---|---|
{suite_rows}

No test is marked skip or xfail in the code. Browser tests skip themselves only if `frontend/dist` or Chrome is missing; in this run {S['browser (pytest + Chrome)']['skipped']} were skipped.

Commands of the final run (raw output in the log column)

| Step | Command | Directory | Started (UTC) | Result | Exit | Log |
|---|---|---|---|---|---|---|
{cmd_rows}

Notes
- `mypy` exit {code('mypy')}: `{mypy_last}`. These are typing findings in ORM helper code and argument unions; they were **not fixed**. CI runs mypy as informational.
- `pytest_failure_paths_x3` repeats the permission, stale-approval, idempotency, provider-failure, recovery and adversarial tests three times to look for flakiness. Exit {code('pytest_failure_paths_x3')}.
- `clean_clone_tests` reruns the backend suite inside the fresh clone used for the clean install. Exit {code('clean_clone_tests')}.
- Platforms: **Linux verified** in this one container. **Windows not run.** `scripts/setup.ps1`, `scripts/demo.ps1` and `push_to_github.bat` were written and never executed. **Docker not run** (no daemon). **GitHub Actions workflow never executed.**

Defects found by the tests during the build, and fixed (kept here so the history is visible)
| Found by | Defect | Fix |
|---|---|---|
| `test_boundary_tolerance_*` | An underpayment just outside tolerance was auto-matched as a "partial payment" | Partial payments made opt-in |
| `test_duplicate_invoice_handling_*` | `INV-0007` and `inv 7` were not seen as the same number | Zero padding ignored in number keys |
| `test_ledger_04_ui_flow_*` | After switching persona, the approval screen kept the previous person's permissions | Reload keyed on user |
| `test_ledger_03_ask_*` | Headline figures flickered to the posted position while a new rehearsal ran | Last completed result kept on screen |
| `test_six_presets_*` | Accent text on its own tint fell to 4.43:1 in one derived variant | Accent and tint settled together |
| `test_keyboard_operation_*` | Focus escaped the dialog through a hidden file input | Hidden controls excluded from the trap |
| `test_responsive_*[390]` | Two pages scrolled sideways on a phone | Grid tracks and scroll wrappers fixed |
| Provider test | A rejected key was retried | Rejection made terminal |
| Verification run 1, `clean_install` | The lockfile pinned a Pillow build that exists only in the build container, so a clean install failed | Lockfile regenerated from a fresh virtual environment (`docs/verification/history/run1-transcribed/`) |
| Verification run 2, `pytest_browser` | One browser test failed once: after "Reset demo" it read the figures before the new rehearsal had finished (a race in the test) | Test now waits for the new rehearsal; three consecutive passes, then the final run (`docs/verification/history/`) |
| Synthetic benchmark | Bounded matching made wrong matches on coincidental amounts | **Not fixed.** Groups are now labelled "Amount only · check"; see sections 1 and 9 |

This report describes the third verification run. The first two had failing steps; their output is kept under `docs/verification/history/`
(run 1 is a transcription, because its logs were overwritten before the script learned to archive them).

Reproduce everything: `./scripts/verify.sh` (about four minutes including the clean install).

Negative cases you can try by hand: approve your own batch (refused, 403); post after importing one more bank line (refused, stale); upload a scanned PDF (rejected, OCR missing); open `/api/batches/<id from another workspace>` (404).

## 5. AI and provider report

| Item | State |
|---|---|
| Providers implemented | Hugging Face router and Groq (OpenAI-compatible), Ollama, replay |
| Providers configured in this run | none |
| Live-verified providers | **none** |
| Requests sent to a real provider, ever | **0** |
| Real tokens, latency, cost | **not measured; nothing to report** |
| Mocked | Local scripted HTTP double in `tests/test_agents.py`, labelled `model_mock` in traces |
| Replay | `providers.Replay`, labelled `replay` |

Real agent roles: extractor (deterministic regex), matcher (deterministic), reviewer (deterministic), investigator (rule planner; optional model planner), verifier (deterministic).
There is no model in the offline path. The rule planner is a fixed decision table with data-dependent branches and is labelled as such everywhere, including the Ask panel.

Two contrasting offline runs of "Why is ₹40 pending when the payment balances?" (real output, `docs/verification/sample_trace.json`)

| | Run 1: as imported | Run 2: after one more unit is received |
|---|---|---|
| Planner / source | {t1.get('planner')} / {t1.get('answer_source')} | {t2.get('planner')} / {t2.get('answer_source')} |
| Tools called, in order | {' → '.join(t1['tools'])} | {' → '.join(t2['tools'])} |
| Verifier | {t1['verifier'].get('supported')} of {t1['verifier'].get('checked')} claims supported, {len(t1['verifier']['challenges'])} challenge(s) | {t2['verifier'].get('supported')} of {t2['verifier'].get('checked')} supported, {len(t2['verifier']['challenges'])} challenge(s): {'; '.join(c['reason'] for c in t2['verifier']['challenges'])} |
| Model calls / tokens | {t1.get('usage', {}).get('model_calls')} / {t1.get('usage', {}).get('tokens')} | {t2.get('usage', {}).get('model_calls')} / {t2.get('usage', {}).get('tokens')} |

The tool path changes in run 2 because evidence gathered at step two shows a receipt recorded after the previous answer. That is a rule reacting to data, not a model adapting.

With the scripted double (`test_ledger_03_assisted_with_scripted_double_*`): the double chooses two tools, then asserts two unsupported claims; the verifier challenges both; a revised answer passes. This proves the loop, the tool permissions, sanitised requests and usage accounting. **It does not prove that any real model would behave this way.** One explanatory call to a live provider would prove connectivity only, and even that was not done.

Fallback and budget behaviour (tested with the double): bounded retries then cooldown; timeout; rejected key not retried; token ceiling stops the loop; unknown price reported as "unknown"; no call without workspace consent; no call in offline mode.

Redaction: account numbers masked before storage; trace parameters and results pass through `agents.sanitize`; the key never appears in traces (`test_ledger_03_assisted_*`).

## 6. Differentiator evaluation

Differentiator: the reversible close rehearsal.

Functional evidence (synthetic fixtures, expected values derived in the test file from the inputs)
| Claim | Fixture | Independent expectation | Observed | Test |
|---|---|---|---|---|
| Two policies on one ledger, diff listed, nothing posted | month-end sample; engine fixture | exactly the near-miss groups appear in the diff; balance hash unchanged | as expected | `test_diff_lists_exactly_*`, `test_slider_previews_without_posting_*` |
| Whole batch reversed, history kept | acceptance case | position hash returns to the pre-post value; events and compensating rows remain | as expected | `test_ledger_01_*` |
| Replay gives identical balances | acceptance case, twice | one distinct hash across post and two replays | as expected | `test_ledger_02_*` |
| Approval dies when inputs change | acceptance case plus a new bank line or receipt | batch and approval become stale; replay refused | as expected | `test_approval_goes_stale_*`, `test_ledger_02_*` |

Measured comparison with the exact-reference baseline: `docs/BENCHMARK.md`, synthetic, {base['sample_size_bank_lines']} bank lines over seeds {bench['seeds']}.
| Measure | Baseline | Policy A | Policy B |
|---|---|---|---|
| False auto-match rate | {pct(base['false_auto_match_rate']['numerator'], base['false_auto_match_rate']['denominator'])} | {pct(pa['false_auto_match_rate']['numerator'], pa['false_auto_match_rate']['denominator'])} | {pct(pb['false_auto_match_rate']['numerator'], pb['false_auto_match_rate']['denominator'])} |
| Amount left unexplained | {base['amount_left_unexplained']['value'] * 100:.2f}% | {pa['amount_left_unexplained']['value'] * 100:.2f}% | {pb['amount_left_unexplained']['value'] * 100:.2f}% |
| Duplicate recall | {pct(base['duplicate_recall']['numerator'], base['duplicate_recall']['denominator'])} | same | same |
| Reviewer effort (items) | {base['reviewer_effort']['total_touches']} | {pa['reviewer_effort']['total_touches']} | {pb['reviewer_effort']['total_touches']} |

Do the results support the proposed client benefit?
- The rehearsal mechanics work as described. That is a functional result.
- Whether a controller clears the queue faster or more safely with it is **not shown**. There is no user study, no real ledger and no competitor test.
- One result argues against a simple benefit claim: bounded matching reduced unexplained value but introduced wrong matches. No ROI figure is offered.

Competitor comparison: `docs/competition.md`. No hands-on test of BlackLine or Tipalti. Both publicly describe most of LEDGER's supporting features. The rehearsal workflow was "not found in the public material reviewed", which is weak evidence, especially for BlackLine, whose documentation is behind a login.

## 7. UI and UX audit

Screens and their reference images

| Reference | Implemented screen | Kept from the reference | Departures |
|---|---|---|---|
| `01_Payment_matching.png` | Payment matching (`#/workbench`) | Header with brand, nav and theme select; breadcrumb, large title, workspace chip; three headline figures; links from payment to invoices; selected-evidence line | The single "allocation map" canvas with supplier record nodes and dotted connectors became three scrolling panes (bank lines, matched groups, invoices) joined by curved links, as section 5 specifies. No "Supplier record" nodes. No "Evidence view" toggle; evidence opens in the invoice pane. The decision note and the inline Ask card are not on this screen (Ask is a drawer). A rehearsal control card sits above the panes, so at 1440 × 900 the panes start about 740 px down |
| `02_Exception_review.png` | Exception review (`#/exceptions`) | Record / Expected / Verified / Decision table; decision note card on the right with quarantine and hold lines | Extra rows for open invoices and unmatched bank lines; an actions column; a filter; a cash-flow chart below |
| `03_Batch_approval.png` | Batch approval (`#/approval`) | Draft panel with accent rule, decision note and decision list; "Draft · internal" state; six-swatch appearance studio on the right | History card above the studio; approval block, action buttons and export row added; the full studio opens as a dialog |

Other departures: seven navigation entries instead of three; system fonts only, so the headings are not the reference typefaces; amounts in tables show two decimals; the footer shows product state, not "design preview". The brand mark is an original drawing of nested rotated squares; it is in the same family as the reference mark and should be reviewed if distinctiveness matters.

Six-theme matrix (rendered contrast measured in Chrome on 17 element types of the workbench; token pairs checked in `theme.test.ts`)

| Preset | Native scheme | Light | Dark | High contrast |
|---|---|---|---|---|
| Neural Nexus | dark | pass (derived) | pass | tokens pass |
| Porcelain | light | pass | pass (derived) | tokens pass; rendered pass |
| Blueprint | dark | pass (derived) | pass | tokens pass |
| Copper Atelier | light | pass | pass (derived) | tokens pass |
| Orchid | dark | pass (derived) | pass | tokens pass |
| Field Notes | light | pass | pass (derived) | tokens pass |

{theme_note} Source: `test_six_presets_light_dark_rendered_contrast_and_screenshots` and the vitest token suite, both in section 4. Rendered high contrast was measured for Porcelain only.

Screenshots of the implementation: `docs/screenshots/` ({len(list((ROOT / 'docs' / 'screenshots').glob('*.png')))} files): three main screens plus import and settings at 390, 768 and 1440 px; twelve theme variants; the approval screen under each preset while a review is open; empty, stale, offline and presenter states; both Ask runs.

Navigation: every entry leads to a working screen. Animation provenance: the step strip advances on server events of a real run; dialog, drawer and toast transitions are 160 ms state changes; the loading shimmer shows only while a request is open. Reduced motion and motion off were measured (`test_high_contrast_reduced_motion_*`, `test_theme_persists_*`).

Accessibility checks that ran: keyboard reachability of rows, links, slider and dialog with focus trap and return; 3 px focus outline; status by icon and word; chart data table; touch targets at 390 px; contrast as above. Checks that did not run: a screen reader pass, an automated accessibility scanner, a keyboard walk of every form.

Known visual defects
- Full-page screenshots repeat the sticky header part way down and show toasts over content. The header repeat is a capture artefact; toasts do cover the bottom of the page for 4.5 seconds.
- Between about 720 and 1200 px the top navigation scrolls sideways instead of wrapping.
- On a phone the demo control bar takes three lines.
- Theme switching can move the scroll offset by a few pixels because presets differ in label metrics; the content being read stays in place.
- Screenshots were inspected by geometry assertions for all, and by eye for a contact sheet of four. Not all {len(list((ROOT / 'docs' / 'screenshots').glob('*.png')))} were looked at individually.

Aesthetic quality is a matter of taste; the screenshots are there for review.

## 8. Operational and security readiness

| Area | State | Evidence |
|---|---|---|
| Tenant isolation | Every id lookup scoped to the session's workspace; foreign ids return 404 | `test_unauthorised_user_cannot_retrieve_results_by_guessing_ids` |
| Roles | admin, preparer, approver, viewer, plus presenter sessions | `test_role_permissions_are_enforced_on_every_write` |
| Persistence | SQLite file plus originals on disk; WAL mode | clean install log |
| Schema and migrations | One Alembic revision; models match it | `test_migrations_match_the_models_*` |
| Idempotency and replay | Idempotency keys on writes; batch replay by hash | `test_idempotency_keys_*`, `test_ledger_02_*` |
| Recovery | Interrupted runs resume from the last completed step | `test_interrupted_run_resumes_from_its_checkpoint` |
| Secrets | Key from environment only; tokens hashed; scrypt passwords | `test_sessions_are_stored_hashed_*`, `test_no_secrets_*` |
| Logging | Request lines; sanitised traces | `docs/THREAT_MODEL.md` |

Installation and deployment, judged separately from unit tests
- Native Linux install from lockfiles: verified once (`clean_install`, exit {code('clean_install')}).
- Windows install: unverified. Docker image: unverified. PostgreSQL: unverified. CI: unverified.
- Single process, in-process worker threads, no TLS. Suitable for a laptop demo or a supervised pilot on one machine. Not a production deployment.

Threat-model limits are listed in `docs/THREAT_MODEL.md` under "Not addressed".

## 9. Known gaps and remediation

Critical
| Gap | Where | Cause | Fix | Acceptance check |
|---|---|---|---|---|
| LEDGER-03 not verified with a real model | `backend/ledger/agents.py`, `providers.py` | No credentials were supplied | Set `LEDGER_LLM_*` for one provider, run both questions in assisted mode, keep the trace | A trace with `source: model_live`, real usage figures, and the verifier result for both runs |
| Amount-only matches counted as matches | `engine._Matcher.bounded_pass`, `Workbench.tsx` | Design choice now contradicted by the benchmark | Emit amount-only groups as suggestions that a person confirms before they can enter a draft | Benchmark false auto-match rate for policy A returns to the baseline's; new test that an unconfirmed suggestion cannot be drafted |

Major
| Gap | Where | Cause | Fix | Acceptance check |
|---|---|---|---|---|
| Windows unverified | `scripts/*.ps1`, `push_to_github.bat` | No Windows machine | Run CI on `windows-latest`, run the scripts by hand once | Green CI job; demo opens on Windows 11 |
| Docker and PostgreSQL unverified | `Dockerfile`, `docker-compose.yml` | No daemon | `docker compose up --build`; run pytest with a PostgreSQL URL | Smoke script passes in the container and on PostgreSQL |
| No independent review | whole repository | Single author | Run the audit prompt in `spec/CLAUDE_INSTRUCTIONS.md` in a fresh session | `AUDIT_REPORT.md` |
| Duplicate recall {pct(base['duplicate_recall']['numerator'], base['duplicate_recall']['denominator'])} | `engine.duplicate_candidates` | Exact key only | Add fuzzy candidates (same supplier, amount and date, near number) as review items | Recall rises on the benchmark with false quarantines reported |
| Security hardening absent | deployment | Out of scope for a demo | TLS, MFA, login throttling, parser sandbox, retention job | Items in the threat model closed with tests |
| mypy findings | `backend/ledger/*.py` | Not fixed | Annotate or restructure | `mypy ledger` exits 0 |

Minor
| Gap | Fix |
|---|---|
| Totals-mismatch approval blocker has no test | Add one in `tests/test_workflow.py` |
| Workspace switcher and client reconnect lack browser tests | Add two tests |
| Navigation scrolls sideways at tablet widths | Collapse to a menu below 1200 px |
| Exported HTML brief ignores the theme | Pass the resolved tokens to the export |
| Extractor has no model-assisted path; no OCR | Add behind the same preview and confidence flags |
| Requirements register not frozen first | Process: write it before code next time |

What cannot be assessed with what was available: behaviour of any real model; behaviour on real ledgers; behaviour on Windows, Docker and PostgreSQL; either competitor hands-on; buyer demand.

Effort (uncertain; author's estimate, not measured): suggestion gating plus benchmark rerun, one to two days; live provider run, half a day once a key exists; Windows and Docker verification, one day; hardening for a supervised pilot, one to two weeks.

## 10. Reproduction and handover

| Task | Command |
|---|---|
| Set up (Linux/macOS) | `./scripts/setup.sh` |
| Set up (Windows, unverified) | `.\\scripts\\setup.ps1` |
| Demo | `./scripts/demo.sh` then open http://127.0.0.1:8000 and choose **Open the demo** |
| Reset the demo | **Reset demo** in the demo bar, or `POST /api/demo/reset` |
| Backend tests | `cd backend && python -m pytest -m "not browser" -q` |
| Browser tests | `cd frontend && npm run build && cd ../backend && python -m pytest -m browser -q` |
| Token contrast tests | `cd frontend && npm test` |
| Benchmark | `cd backend && python -m ledger.bench --out ../docs/benchmarks` |
| Everything, with logs | `./scripts/verify.sh` |
| Export a batch | **Printable brief / CSV / JSON** on Batch approval, or `GET /api/exports/batch/<id>.json` |
| Synthetic data | `python scripts/generate_data.py --seed 42 --payments 60 --out ./sample-data` |
| Push to GitHub | `./push_to_github.sh https://github.com/<you>/<repository>.git` (Windows: `push_to_github.bat ...`) |

Matrix: `docs/REQUIREMENTS_MATRIX.md` (machine-readable: `docs/requirements.json`). Logs: `docs/verification/`. Status and resume command: `STATUS.md`.

Continuation prompt for the first unverified critical item

> Read `COMPLETION_REPORT.md` section 9 and `docs/AGENTS.md`. A provider key is now available in the untracked `.env` as `LEDGER_LLM_PROVIDER`, `LEDGER_LLM_MODEL` and `LEDGER_LLM_API_KEY`. Without printing the key: start the server, open a demo workspace, set mode to assisted, and ask "Why is ₹40 pending when the payment balances?" before and after recording one more unit received on order 77. Save both traces to `docs/verification/live_trace.json` with provider, model, tokens, latency and cost (or "unknown"). Report where the verifier challenged the model, whether tool selection changed between runs, and any failure. Keep spend under the configured ceiling. Then update row LEDGER-03 in `scripts/register.py` only as far as the evidence supports and rerun `./scripts/verify.sh`.
"""
(ROOT / "COMPLETION_REPORT.md").write_text(report)
print("report verdict:", verdict)
print("suites:", json.dumps(S))
