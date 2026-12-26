# Threat model

Scope: the LEDGER API and web app as shipped in this repository, run by one organisation on its own machine or container.
This is a design review by the author, not a penetration test.

## Assets
Bank lines and supplier names; invoice documents; who approved what; session tokens; an optional model-provider key.

## Trust boundaries
1. Browser to API (bearer token per session).
2. API to database and to the originals directory on disk.
3. API to an optional model provider (off by default).
4. Imported files and model output entering the system. Both are treated as untrusted data.

## Threats and controls

| # | Threat | Control | Evidence | Residual risk |
|---|---|---|---|---|
| 1 | Read another tenant's run, batch, document or export by guessing an id | Every lookup goes through `security.owned`, which returns 404 for foreign and unknown ids alike; list queries filter by workspace | `test_unauthorised_user_cannot_retrieve_results_by_guessing_ids` | Routes were enumerated by hand, not by an automated audit |
| 2 | A role does something it may not (viewer imports, preparer approves) | `security.need(perm)` on each route; approval also requires a different person from the preparer | `test_role_permissions_are_enforced_on_every_write`, `test_ledger_02_*` | Admin can do everything except approve their own batch |
| 3 | Approving one thing and posting another | Approval stores the input hash, action, reviewer and expiry; posting recomputes the hash and the plan | `test_approval_goes_stale_when_data_changes_and_expires` | Hash covers engine inputs, not UI state |
| 4 | Double posting by retry | Idempotency keys; state machine refuses a second post | `test_idempotency_keys_prevent_double_posting` | A crash between the write and the key record is not simulated |
| 5 | Money sent to a bank | There is no connector that writes outside the database. Batches are a simulated journal | Code inspection; `test_ledger_03_offline_*` asserts no outbound connection | A future connector would need its own review |
| 6 | Malicious file: oversized, wrong type, malformed PDF, CSV with formulas or script | Size, row, page and cell limits; type sniffing; parser errors become a rejected import; exports prefix formula characters; HTML is escaped; CSP `script-src 'self'` | `test_adversarial_files_and_limits`, `test_exports_neutralise_spreadsheet_formulas_and_html`, `test_pages_are_served_with_a_restrictive_content_security_policy` | PDF parsing runs in-process with no CPU or memory cap |
| 7 | Prompt injection through imported text or model output | The model can only choose from seven read-only tools with typed arguments; unknown tools and extra arguments are refused; every claim is recomputed from evidence | `test_model_asking_for_a_forbidden_tool_or_bad_args_falls_back`, `test_ledger_03_assisted_*` | Tested with a scripted double, not a real model |
| 8 | Workspace data sent to a model without consent | Three gates: mode not offline, provider configured, workspace flag `llm_data_authorized` | `test_no_workspace_authorisation_means_no_model_call` | The flag is one switch per workspace, not per record |
| 9 | Runaway model spend | Timeout, bounded retries, cooldown, token and cost ceilings per run; unknown price is reported as unknown | `test_provider_failure_*`, `test_provider_timeout_rejection_and_ceilings` | Ceilings are per run, not per day |
| 10 | Account numbers leaking | Masked to the last four digits before a row is stored; the full value exists only in the original file | `test_preview_flags_rejects_and_correction`, `test_presenter_view_redacts_at_the_api_boundary` | Original bank files remain readable by preparers, approvers and admins |
| 11 | Shoulder-surfing in a demo | Presenter sessions get masked party names, references, filenames and no document images, applied in the API | `test_presenter_view_redacts_at_the_api_boundary` | Amounts and invoice numbers stay visible |
| 12 | Stolen database | Session tokens stored as SHA-256; passwords as scrypt | `test_sessions_are_stored_hashed_expire_and_log_out` | Data at rest is not encrypted; no MFA; no login rate limit |
| 13 | Secrets in the repository | Key only from the environment; `.env` ignored; push scripts refuse an unignored `.env` | `test_no_secrets_or_private_dependencies_in_the_repository` | |

## Not addressed
TLS termination, single sign-on, MFA, login throttling, encryption at rest, backup and restore, audit-log tamper evidence, a parser sandbox,
automated retention. These are prerequisites for production use.

## Retention
LEDGER keeps everything until someone deletes the database and the `data/originals` directory. Reverted imports and reversed batches are
kept on purpose. A demo workspace can be wiped with the reset control. No automatic purge exists; if you run a pilot, agree a retention
period and delete the data directory at the end.

## Logging
Application logs hold request lines only. Query strings never carry tokens or personal data. Traces store sanitised tool parameters and results;
keys named like account, token, key or password are replaced, and long digit runs are masked.
