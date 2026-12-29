"""Shared utility helpers for CSV handling, date parsing, and safe exports."""

from __future__ import annotations

from datetime import date
from typing import List, Optional


def split_delimited_values(raw: Optional[str], delimiter: str = ";") -> List[str]:
    """Split a semicolon-delimited CSV field into clean, non-empty strings."""
    if not raw:
        return []
    return [item.strip() for item in str(raw).split(delimiter) if item.strip()]


def parse_optional_date(raw: Optional[str]) -> Optional[date]:
    """Parse an ISO-8601 date string (YYYY-MM-DD), returning None when blank."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return date.fromisoformat(text)


def parse_bool_flag(raw: object, default: bool = False) -> bool:
    """Convert common CSV/string truthy tokens safely into bool."""
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    text = str(raw).strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    return default


def escape_csv_formula(value: object) -> object:
    """Neutralize spreadsheet formula-injection characters when exporting CSV."""
    if not isinstance(value, str):
        return value
    if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def compute_age_years(dob: Optional[date], reference_date: Optional[date] = None) -> Optional[float]:
    """Calculate approximate age in years from a date of birth."""
    if dob is None:
        return None
    today = reference_date or date.today()
    if dob > today:
        raise ValueError("Date of birth cannot be in the future.")
    days = (today - dob).days
    return round(days / 365.25, 2)
