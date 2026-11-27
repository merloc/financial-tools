"""Config-driven issuer profile registry.

PDF extraction and page navigation stay issuer-agnostic. Optional legacy or
format adapters are selected only from config/report_profiles.json keyed by
detected issuer aliases.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


PROFILE_CONFIG = Path(os.environ.get(
    "ANNUAL_CHECK_PROFILE_CONFIG",
    Path(__file__).resolve().parent / "config" / "report_profiles.json",
))


@dataclass(frozen=True)
class ReportProfile:
    key: str
    aliases: tuple[str, ...]
    engine: str
    note_profile: str = ""
    currency: str = ""
    unit: str = ""


def load_profiles(path=None):
    source = Path(path or PROFILE_CONFIG)
    data = json.loads(source.read_text(encoding="utf-8"))
    result = []
    seen = set()
    for item in data.get("profiles", []):
        key = str(item.get("key") or "").strip()
        aliases = tuple(str(alias).strip() for alias in item.get("aliases", []) if str(alias).strip())
        engine = str(item.get("engine") or "").strip()
        if not key or not aliases or not engine:
            raise ValueError("report profile requires key, aliases and engine: " + str(item))
        if key in seen:
            raise ValueError("duplicate report profile: " + key)
        seen.add(key)
        result.append(ReportProfile(
            key=key, aliases=aliases, engine=engine,
            note_profile=str(item.get("note_profile") or "").strip(),
            currency=str(item.get("currency") or "").strip(),
            unit=str(item.get("unit") or "").strip(),
        ))
    return tuple(result)


REPORT_PROFILES = load_profiles()


def _haystack(value):
    return str(value or "").casefold().replace(" ", "")


def profile_for_company(company):
    """Return the registered profile matching a company name or alias."""
    candidate = _haystack(company)
    if not candidate:
        return None
    for profile in REPORT_PROFILES:
        aliases = (_haystack(profile.key), *(_haystack(alias) for alias in profile.aliases))
        if candidate == aliases[0] or any(alias and alias in candidate for alias in aliases):
            return profile
    return None


def detect_company(filename, document_text, fallback=""):
    """Detect a registered issuer from filename and leading document text."""
    filename_text = _haystack(filename)
    for profile in REPORT_PROFILES:
        if any(_haystack(alias) in filename_text for alias in profile.aliases):
            return profile.key
    text = _haystack(document_text)
    for profile in REPORT_PROFILES:
        if any(_haystack(alias) in text for alias in profile.aliases):
            return profile.key
    name = str(filename or "").split("：")[0].split(":")[0].split("_")[0]
    return name or fallback


def analyzer_for_company(company):
    """Resolve an optional analyzer without importing it at module load time."""
    profile = profile_for_company(company)
    if not profile:
        return None
    if profile.engine == "xinhua_legacy":
        from analysis_engine import analyze
        return analyze
    if profile.engine == "structured_adapter":
        from report_adapters import analyze
        return analyze
    return None


def note_profile_for_company(company):
    profile = profile_for_company(company)
    return profile.note_profile if profile else ""


def money_defaults_for_company(company):
    profile = profile_for_company(company)
    return (profile.currency, profile.unit) if profile else ("", "")
