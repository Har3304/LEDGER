# Verification run 1 (2026-12-22): failed steps

The raw logs of this run were overwritten by the next run, before `scripts/verify.sh` learned to archive them. What follows is transcribed
from the run's output as it was read at the time. It is kept so the failure stays on record.

| Step | Exit | What happened |
|---|---|---|
| `clean_install` | 1 | `pip install -r backend/requirements.lock` failed: `ERROR: No matching distribution found for pillow==13.0.0.post1`. The lockfile had been produced with `pip freeze` in the build container, which carried a Pillow build that does not exist on the package index. |
| `clean_clone_tests` | 4 | Consequence of the above: `ModuleNotFoundError: No module named 'fastapi'` in the fresh clone. |
| `sample_trace` | 1 | `ModuleNotFoundError: No module named 'ledger'`: the script did not add `backend/` to the import path. |
| `mypy` | 1 | 18 findings (unchanged in later runs). |
| all test suites | 0 | 84 backend, 14 browser, 37 token tests passed. |

Report verdict produced by that run: **Prototype** (the clean-install gate failed).

Fixes: the lockfile is now generated from a fresh virtual environment resolved against the package index; `scripts/sample_trace.py` sets its import path.
