"""Runtime configuration. Everything comes from LEDGER_* environment variables; no secrets in code."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel


class Settings(BaseModel):
    database_url: str = "sqlite:///./data/ledger.db"
    data_dir: str = "./data"
    max_upload_bytes: int = 2_000_000
    max_rows: int = 5000
    max_pdf_pages: int = 10
    max_cell_chars: int = 500
    session_hours: int = 12
    approval_minutes: int = 60
    # LLM provider (optional). "none" keeps every path disconnected.
    llm_provider: str = "none"  # none | huggingface | groq | ollama | replay
    llm_model: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_timeout_s: float = 20.0
    llm_max_retries: int = 2
    llm_cooldown_s: float = 30.0
    llm_max_tokens_per_run: int = 6000
    llm_max_cost_per_run: float = 0.05
    llm_price_in_per_mtok: float | None = None  # unknown stays unknown
    llm_price_out_per_mtok: float | None = None
    llm_replay_file: str = ""
    frontend_dist: str = "../frontend/dist"

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache
def get_settings() -> Settings:
    vals = {}
    for name in Settings.model_fields:
        env = os.environ.get("LEDGER_" + name.upper())
        if env is not None and env != "":
            vals[name] = env
    return Settings(**vals)
