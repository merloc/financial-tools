"""Central, manifest-gated configuration loading for iteration infrastructure."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "config" / "config_manifest.json"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ConfigArtifact:
    name: str
    path: Path
    payload: dict[str, Any]
    sha256: str


def _resolve_manifest(path: str | Path | None = None) -> Path:
    return Path(path) if path else DEFAULT_MANIFEST


def load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    manifest_path = _resolve_manifest(path)
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"无法读取配置 manifest：{exc}") from exc
    if payload.get("schema_version") != 1 or not isinstance(payload.get("configs"), dict):
        raise ConfigError("config_manifest schema_version 必须为 1，且 configs 必须是对象")
    return payload


def _entry_root(entry: dict[str, Any], manifest_path: Path) -> Path:
    configured = str(entry.get("path") or "").strip()
    if not configured:
        raise ConfigError("配置 manifest 存在空路径")
    candidate = (ROOT / configured).resolve()
    config_root = (ROOT / "config").resolve()
    try:
        candidate.relative_to(config_root)
    except ValueError as exc:
        raise ConfigError(f"配置路径必须位于 config/：{configured}") from exc
    if "candidate" in candidate.parts or manifest_path.resolve().parent not in candidate.parents:
        if "candidate" in candidate.parts:
            raise ConfigError(f"生产 loader 拒绝候选配置：{configured}")
    return candidate


def load_config(name: str, *, manifest_path: str | Path | None = None) -> ConfigArtifact:
    manifest_path = _resolve_manifest(manifest_path)
    manifest = load_manifest(manifest_path)
    entry = manifest.get("configs", {}).get(name)
    if not isinstance(entry, dict):
        raise ConfigError(f"配置未在 manifest 登记：{name}")
    path = _entry_root(entry, manifest_path)
    if not path.exists():
        if bool(entry.get("required", True)):
            raise ConfigError(f"必需配置不存在：{path}")
        return ConfigArtifact(name, path, {}, "")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"无法读取配置 {name}：{exc}") from exc
    expected_schema = int(entry.get("schema_version") or 1)
    if payload.get("schema_version") != expected_schema:
        raise ConfigError(
            f"配置 {name} schema_version 必须为 {expected_schema}"
        )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return ConfigArtifact(name, path, payload, digest)


def config_digests(names: Iterable[str] | None = None, *,
                   manifest_path: str | Path | None = None) -> dict[str, str]:
    manifest = load_manifest(manifest_path)
    selected = list(names or manifest.get("configs", {}))
    result = {}
    for name in selected:
        artifact = load_config(name, manifest_path=manifest_path)
        if artifact.sha256:
            result[name] = artifact.sha256
    combined = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    result["combined"] = combined
    return result


__all__ = [
    "ConfigArtifact",
    "ConfigError",
    "DEFAULT_MANIFEST",
    "config_digests",
    "load_config",
    "load_manifest",
]
