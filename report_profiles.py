"""Config-driven issuer profile registry.

Profiles only provide issuer aliases and fallback currency/unit defaults.
Document extraction, navigation and reconciliation stay issuer-agnostic;
issuer-specific analysers are not resolved through this module.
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
        if not key or not aliases:
            raise ValueError("report profile requires key and aliases: " + str(item))
        if key in seen:
            raise ValueError("duplicate report profile: " + key)
        seen.add(key)
        result.append(ReportProfile(
            key=key,
            aliases=aliases,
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


def money_defaults_for_company(company):
    profile = profile_for_company(company)
    return (profile.currency, profile.unit) if profile else ("", "")
