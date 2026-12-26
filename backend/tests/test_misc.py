"""Migrations, benchmark sanity, cash-flow, and repository hygiene."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from conftest import INV_H, ROOT, H, csv_bytes, ok, upload

from ledger import bench
from ledger.engine import Policy


def test_migrations_match_the_models_and_upgrade_a_blank_database(tmp_path):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "LEDGER_DATABASE_URL": f"sqlite:///{tmp_path}/m.db", "LEDGER_DATA_DIR": str(tmp_path)}
    code = ("from ledger.db import migrate, engine; migrate(); from alembic.autogenerate import compare_metadata; from alembic.migration import MigrationContext;"
            "from ledger.models import Base; c = engine().connect(); d = compare_metadata(MigrationContext.configure(c), Base.metadata); print('DIFF', d); "
            "import sqlalchemy as sa; print('REV', c.execute(sa.text('select version_num from alembic_version')).scalar())")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    assert "DIFF []" in out.stdout and "REV 0001" in out.stdout


def test_benchmark_is_reproducible_and_never_lets_a_duplicate_absorb_payment():
    a, b = bench.run([7], 60), bench.run([7], 60)
    assert a["raw"] == [{**r, "engine_ms": a["raw"][i]["engine_ms"]} for i, r in enumerate(b["raw"])], "same seed, same result"
    for row in a["raw"]:
        assert row["quarantined_absorbing_payment"] == 0
        assert row["correct_auto_matches"] + row["false_auto_matches"] == row["auto_matched"] <= row["bank_lines"]
    base, pol_a = a["totals"]["baseline_exact_reference"], a["totals"]["ledger_policy_a"]
    assert base["false_auto_match_rate"]["numerator"] == 0
    assert pol_a["amount_left_unexplained"]["numerator_minor"] <= base["amount_left_unexplained"]["numerator_minor"]
    snap, truth = bench.generate(7, 60)
    assert bench.score(snap, truth, Policy(exact_only=True))["by_evidence"].get("amount_only") is None


def test_cashflow_buckets_open_items_per_currency(client, ws):
    t = ws["preparer"]
    upload(client, t, "invoice_csv", "i.csv", csv_bytes(INV_H, "S,1,2026-01-05,2026-01-20,INR,100.00,0,,invoice", "S,2,2099-01-05,2099-01-07,INR,50.00,0,,invoice",
                                                        "S,3,2099-01-05,2099-01-08,USD,7.00,0,,invoice", "S,4,,,INR,5.00,0,,invoice"))
    flow = ok(client.get("/api/ledger", headers=H(t)))["cashflow"]
    got = {(r["currency"], r["bucket"]): r["due_minor"] for r in flow}
    assert got == {("INR", "overdue"): 10000, ("INR", "2099-01-05"): 5000, ("INR", "undated"): 500, ("USD", "2099-01-05"): 700}


def test_no_secrets_or_private_dependencies_in_the_repository():
    bad = re.compile(r"(sk-[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|BEGIN (RSA |EC )?PRIVATE KEY)")
    for p in ROOT.rglob("*"):
        if p.is_file() and not any(part in ("node_modules", ".git", "dist", "__pycache__", "data", "screenshots") for part in p.parts) and p.stat().st_size < 400_000:
            text = p.read_text(errors="ignore")
            assert not bad.search(text), f"possible secret in {p}"
    env_example = (ROOT / ".env.example").read_text()
    assert "LEDGER_LLM_API_KEY=" in env_example and not re.search(r"LEDGER_LLM_API_KEY=\S", env_example)
    src = "\n".join(p.read_text() for p in (ROOT / "backend" / "ledger").glob("*.py"))
    assert not re.search(r"\b(iaea|lumiere|omni)\b", src, re.I), "no private portfolio checkout is required"
    assert Path(ROOT / ".gitignore").read_text().count(".env") >= 1
