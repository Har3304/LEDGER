from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, date, datetime
from typing import Any


def new_id() -> str:
    return uuid.uuid4().hex


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def sha(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def hash_obj(obj: Any) -> str:
    return sha(canon(obj))


_SUFFIX = {"LTD", "LIMITED", "PVT", "PRIVATE", "INC", "LLC", "LLP", "CO", "CORP", "GMBH", "PLC"}


def party_key(name: str | None) -> str:
    """Normalised counterparty identity used only for comparison, never for display."""
    toks = [t for t in re.findall(r"[A-Z0-9]+", (name or "").upper()) if t not in _SUFFIX]
    return " ".join(toks)


def _unpad(s: str) -> str:
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", s)


def number_key(num: str | None) -> str:
    """Comparison key for document numbers: case, punctuation and zero padding are ignored (INV-0007 == inv 7)."""
    return _unpad(re.sub(r"[^A-Z0-9]", "", (num or "").upper()))


def ref_tokens(ref: str | None) -> set[str]:
    toks = [_unpad(t) for t in re.findall(r"[A-Z0-9]+", (ref or "").upper())]
    toks = [t for t in toks if t]
    out = set(toks)
    for n in (2, 3):
        for i in range(len(toks) - n + 1):
            out.add("".join(toks[i : i + n]))
    return out


def parse_date(text: str | None) -> tuple[str | None, bool]:
    """Returns (ISO date, ambiguous). Day-first is assumed for slash dates; flagged when both readings are valid."""
    if not text:
        return None, False
    t = text.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(t, fmt).date().isoformat(), False
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            iso = date(y, mo, d).isoformat()
        except ValueError:
            try:
                return date(y, d, mo).isoformat(), False
            except ValueError:
                return None, False
        return iso, (d <= 12 and mo <= 12 and d != mo)
    return None, False


def mask_account(acct: str | None) -> str:
    digits = re.sub(r"\s", "", acct or "")
    if not digits:
        return ""
    return "••••" + digits[-4:] if len(digits) > 4 else "••••"


def csv_safe(value: Any) -> Any:
    """Neutralise spreadsheet formula injection in exported cells."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
