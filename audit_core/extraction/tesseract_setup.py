"""Provision a private Tesseract runtime without requiring end-user setup.

Text PDFs do not need OCR.  Scanned PDFs do need Tesseract, so the customer
build ships a pinned installer and language data when available.  At first
launch this module extracts/installs that runtime under the application data
directory.  Source checkouts fall back to a verified download.  A failure here
is reported to the caller but never prevents the general PDF workflow from
starting.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

TESSERACT_VERSION = "5.5.3.20260724"
TESSERACT_INSTALLER_NAME = f"tesseract-ocr-w64-setup-{TESSERACT_VERSION}.exe"
TESSERACT_INSTALLER_URL = (
    "https://github.com/tesseract-ocr/tesseract/releases/download/5.5.3/"
    + TESSERACT_INSTALLER_NAME
)
TESSERACT_INSTALLER_SHA256 = "bee9e3434bd94fd65387d9be28cd467a41f61b1275383b55b0f59a1331270ae4"
TESSDATA_COMMIT = "87416418657359cb625c412a48b6e1d6d41c29bd"
TESSDATA_API = "https://api.github.com/repos/tesseract-ocr/tessdata_fast/contents/{filename}?ref=" + TESSDATA_COMMIT
REQUIRED_LANGUAGES = ("chi_sim", "chi_tra", "eng")
TESSDATA_SHA256 = {
    "chi_sim": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    "chi_tra": "529c5b5797d64b126065cd55f2bb4c7fd7b15790798091b1ff259941a829330b",
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}
TSV_CONFIG = b"tessedit_create_tsv 1\n"
Progress = Callable[[str], None]
_LOCK = threading.RLock()
_LAST_STATUS = {
    "status": "not_checked",
    "source": None,
    "error": None,
    "installer": None,
    "data_dir": None,
}


class ProvisionError(RuntimeError):
    """A recoverable OCR runtime provisioning failure."""


@dataclass(frozen=True)
class Asset:
    filename: str
    url: str
    sha256: str
    github_api: bool = False


INSTALLER_ASSET = Asset(TESSERACT_INSTALLER_NAME, TESSERACT_INSTALLER_URL, TESSERACT_INSTALLER_SHA256)


def _progress(callback: Progress | None, message: str) -> None:
    if callback:
        callback(message)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify(path: Path, expected_sha256: str) -> bool:
    return path.is_file() and _sha256(path) == expected_sha256


def _user_data_dir() -> Path:
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return root / "AnnualCheckWorkbench"


def _bundled_dirs() -> list[Path]:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "tesseract-runtime")
    executable_dir = Path(sys.executable).resolve().parent
    candidates.extend((executable_dir / "tesseract-runtime",))
    project_root = Path(__file__).resolve().parents[2]
    candidates.extend((project_root / "tesseract-runtime", project_root / "产出" / "tesseract-runtime"))
    result = []
    seen = set()
    for directory in candidates:
        resolved = str(directory.resolve())
        if resolved not in seen:
            seen.add(resolved)
            result.append(directory)
    return result


def _candidate_executables() -> Iterable[Path]:
    seen: set[str] = set()

    def yield_path(value):
        if not value:
            return
        path = Path(value)
        key = str(path.resolve()) if path.exists() else str(path)
        if key not in seen:
            seen.add(key)
            yield path

    configured = os.environ.get("TESSERACT_CMD")
    if configured:
        yield from yield_path(configured)
    found = shutil.which("tesseract")
    if found:
        yield from yield_path(found)

    data_dir = _user_data_dir()
    if os.name == "nt":
        names = ("tesseract.exe",)
        candidates = [
            data_dir / "tesseract" / "tesseract.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Tesseract-OCR" / "tesseract.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
        ]
    else:
        names = ("tesseract",)
        candidates = [
            Path.home() / ".local" / "bin" / "tesseract",
            Path("/opt/homebrew/bin/tesseract"),
            Path("/usr/local/bin/tesseract"),
            Path("/opt/local/bin/tesseract"),
        ]
    candidates.extend(directory / name for directory in _bundled_dirs() for name in names)
    for candidate in candidates:
        yield from yield_path(candidate)

    # Bundled or portable layouts may use a nested bin directory.  Keep this
    # bounded to known runtime directories rather than walking the filesystem.
    for directory in _bundled_dirs() + [data_dir / "tesseract"]:
        if directory.is_dir():
            for name in ("tesseract.exe", "tesseract"):
                for candidate in directory.rglob(name):
                    yield from yield_path(candidate)


def find_executable() -> Path | None:
    for candidate in _candidate_executables():
        if candidate.is_file():
            return candidate
    return None


def _candidate_data_dirs(executable: Path | None) -> Iterable[Path]:
    seen: set[str] = set()

    def yield_dir(value):
        if not value:
            return
        path = Path(value)
        variants = (path, path / "tessdata") if path.name.lower() != "tessdata" else (path,)
        for variant in variants:
            resolved = str(variant.resolve()) if variant.exists() else str(variant)
            if resolved not in seen:
                seen.add(resolved)
                yield variant

    configured = os.environ.get("TESSDATA_PREFIX")
    if configured:
        yield from yield_dir(configured)
    data_dir = _user_data_dir()
    yield from yield_dir(data_dir / "tessdata")
    for bundled in _bundled_dirs():
        yield from yield_dir(bundled / "tessdata")
    if executable:
        yield from yield_dir(executable.parent / "tessdata")
        yield from yield_dir(executable.parent.parent / "share" / "tesseract-ocr" / "4.00" / "tessdata")
        yield from yield_dir(executable.parent.parent / "share" / "tesseract-ocr" / "5" / "tessdata")
    if os.name != "nt":
        yield from yield_dir(Path("/usr/share/tesseract-ocr/4.00/tessdata"))
        yield from yield_dir(Path("/usr/share/tesseract-ocr/5/tessdata"))
        yield from yield_dir(Path("/usr/share/tessdata"))


def _valid_tessdata(directory: Path) -> bool:
    return (
        directory.is_dir()
        and any(directory.glob("*.traineddata"))
        and (directory / "configs" / "tsv").is_file()
    )


def probe_runtime() -> tuple[str | None, str | None, set[str]]:
    """Return ``(executable, tessdata_dir, languages)`` without downloading."""
    executable = find_executable()
    if not executable:
        return None, None, set()
    for directory in _candidate_data_dirs(executable):
        if not _valid_tessdata(directory):
            continue
        languages = {path.stem for path in directory.glob("*.traineddata")}
        return str(executable), str(directory), languages
    return str(executable), None, set()


def provisioning_status() -> dict:
    return dict(_LAST_STATUS)


def _set_status(**values) -> None:
    _LAST_STATUS.update(values)


def _download(asset: Asset, destination: Path, progress: Progress | None = None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if _verify(destination, asset.sha256):
        return
    part = destination.with_name(destination.name + ".part")
    headers = {"User-Agent": "AnnualCheckWorkbench/ocr-runtime"}
    if asset.github_api:
        headers["Accept"] = "application/vnd.github.raw"
    last_error = None
    for attempt in range(3):
        if attempt:
            _progress(progress, f"重试下载 OCR 组件 ({attempt + 1}/3): {asset.filename}")
            time.sleep(2 * attempt)
        try:
            _progress(progress, f"下载 OCR 组件: {asset.filename}")
            request = urllib.request.Request(asset.url, headers=headers)
            with urllib.request.urlopen(request, timeout=120) as response, part.open("wb") as stream:
                total = response.headers.get("Content-Length")
                total_bytes = int(total) if total and total.isdigit() else None
                downloaded = 0
                last_report = 0
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    stream.write(chunk)
                    downloaded += len(chunk)
                    if total_bytes and downloaded - last_report >= 10 * 1024 * 1024:
                        last_report = downloaded
                        _progress(progress, f"下载 OCR 组件: {downloaded // (1024 * 1024)}/{max(1, total_bytes // (1024 * 1024))} MB")
            actual = _sha256(part)
            if actual != asset.sha256:
                part.unlink(missing_ok=True)
                last_error = ProvisionError(f"OCR 组件校验失败: {asset.filename}")
                continue
            part.replace(destination)
            return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            part.unlink(missing_ok=True)
            last_error = exc
    raise ProvisionError(f"OCR 组件下载失败: {asset.filename}: {last_error}")


def ensure_language_data(directory: Path, progress: Progress | None = None, allow_download: bool = True) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    config_dir = directory / "configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    if not (config_dir / "tsv").is_file():
        (config_dir / "tsv").write_bytes(TSV_CONFIG)
    for language in REQUIRED_LANGUAGES:
        asset = Asset(
            f"{language}.traineddata",
            TESSDATA_API.format(filename=f"{language}.traineddata"),
            TESSDATA_SHA256[language],
            github_api=True,
        )
        destination = directory / asset.filename
        if _verify(destination, asset.sha256):
            continue
        bundled_source = next(
            (folder / "tessdata" / asset.filename for folder in _bundled_dirs()
             if _verify(folder / "tessdata" / asset.filename, asset.sha256)),
            None,
        )
        if bundled_source:
            shutil.copyfile(bundled_source, destination)
        elif allow_download:
            _download(asset, destination, progress)
        else:
            raise ProvisionError(f"缺少 OCR 语言包且未允许下载: {asset.filename}")


def find_bundled_installer() -> Path | None:
    names = (TESSERACT_INSTALLER_NAME, "tesseract-ocr-w64-setup.exe")
    for directory in _bundled_dirs():
        for name in names:
            candidate = directory / name
            if _verify(candidate, TESSERACT_INSTALLER_SHA256):
                return candidate
        for candidate in directory.glob("tesseract-ocr-w64-setup-*.exe"):
            if _verify(candidate, TESSERACT_INSTALLER_SHA256):
                return candidate
    return None


def _wait_for_executable(directory: Path, timeout=20) -> Path | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        for name in ("tesseract.exe", "tesseract"):
            for candidate in directory.rglob(name):
                if candidate.is_file():
                    return candidate
        time.sleep(0.5)
    return None


def _extract_installer(installer: Path, target: Path) -> Path | None:
    """Try the built-in Windows bsdtar first; it can read the NSIS 7z payload."""
    if os.name != "nt":
        return None
    tar = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "tar.exe"
    if not tar.is_file():
        return None
    with tempfile.TemporaryDirectory(prefix="annual-check-tesseract-") as temporary:
        extract_dir = Path(temporary)
        process = subprocess.run([str(tar), "-xf", str(installer), "-C", str(extract_dir)],
                                 capture_output=True, timeout=120)
        if process.returncode:
            return None
        executable = next((item for item in extract_dir.rglob("tesseract.exe") if item.is_file()), None)
        if not executable:
            return None
        target.mkdir(parents=True, exist_ok=True)
        shutil.copytree(extract_dir, target, dirs_exist_ok=True)
        return target / executable.relative_to(extract_dir)


def _install_windows_runtime(installer: Path, target: Path, progress: Progress | None) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    _progress(progress, "正在准备本地 OCR 运行时...")
    extracted = _extract_installer(installer, target)
    if extracted:
        return extracted
    command = [str(installer), "/S", f"/D={target}"]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.run(command, capture_output=True, timeout=300, creationflags=creationflags)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProvisionError(f"OCR 运行时安装失败: {exc}") from exc
    executable = _wait_for_executable(target)
    if process.returncode or not executable:
        detail = process.stderr.decode("utf-8", errors="replace").strip()[:300]
        raise ProvisionError("OCR 运行时安装失败" + (f": {detail}" if detail else ""))
    return executable


def _clear_runtime_cache() -> None:
    try:
        from .document import tesseract_runtime
    except ImportError:
        return
    cache_clear = getattr(tesseract_runtime, "cache_clear", None)
    if cache_clear:
        cache_clear()


def ensure_tesseract(progress: Progress | None = None, allow_download: bool = True) -> dict:
    """Ensure OCR is ready, returning a serializable status summary.

    Existing system installations are reused.  On Windows, a private runtime
    is installed under ``%LOCALAPPDATA%\\AnnualCheckWorkbench`` when needed.
    """
    with _LOCK:
        executable, tessdata_dir, languages = probe_runtime()
        if executable and tessdata_dir and set(REQUIRED_LANGUAGES).issubset(languages):
            result = {
                "status": "ready",
                "source": "existing",
                "error": None,
                "installer": None,
                "data_dir": tessdata_dir,
                "executable": executable,
                "languages": sorted(languages),
            }
            _set_status(**result)
            return result
        if os.name != "nt":
            reason = "当前系统未安装完整 Tesseract；请通过系统包管理器安装 Tesseract 及中文语言包"
            _set_status(status="unavailable", source="system", error=reason, installer=None, data_dir=tessdata_dir)
            raise ProvisionError(reason)
        if os.environ.get("ANNUAL_CHECK_OCR_AUTO_INSTALL", "1").lower() in {"0", "false", "no"}:
            reason = "OCR 自动安装已通过 ANNUAL_CHECK_OCR_AUTO_INSTALL 禁用"
            _set_status(status="unavailable", source="disabled", error=reason, installer=None, data_dir=tessdata_dir)
            raise ProvisionError(reason)

        installer = find_bundled_installer()
        installer_source = "bundled"
        if not installer:
            if not allow_download:
                reason = "未找到随包 OCR 运行时，且当前未允许下载"
                _set_status(status="unavailable", source="missing", error=reason, installer=None, data_dir=tessdata_dir)
                raise ProvisionError(reason)
            installer = _user_data_dir() / "cache" / TESSERACT_INSTALLER_NAME
            _download(INSTALLER_ASSET, installer, progress)
            installer_source = "download"

        if not executable:
            try:
                executable = _install_windows_runtime(installer, _user_data_dir() / "tesseract", progress)
            except ProvisionError as exc:
                _set_status(status="failed", source=installer_source, error=str(exc), installer=str(installer), data_dir=tessdata_dir)
                raise

        user_tessdata = _user_data_dir() / "tessdata"
        ensure_language_data(user_tessdata, progress, allow_download=allow_download)
        os.environ["TESSDATA_PREFIX"] = str(user_tessdata)

        _clear_runtime_cache()
        executable, tessdata_dir, languages = probe_runtime()
        if not executable or not tessdata_dir or not set(REQUIRED_LANGUAGES).issubset(languages):
            reason = "OCR 运行时准备后仍未通过完整性检查"
            _set_status(status="failed", source=installer_source, error=reason, installer=str(installer), data_dir=tessdata_dir)
            raise ProvisionError(reason)
        result = {
            "status": "ready",
            "source": installer_source,
            "error": None,
            "installer": str(installer),
            "data_dir": tessdata_dir,
            "executable": executable,
            "languages": sorted(languages),
        }
        _set_status(**result)
        return result


def prepare_bundle(directory: Path, progress: Progress | None = None) -> dict:
    """Download and verify assets for an offline customer package."""
    directory.mkdir(parents=True, exist_ok=True)
    _download(INSTALLER_ASSET, directory / TESSERACT_INSTALLER_NAME, progress)
    ensure_language_data(directory / "tessdata", progress, allow_download=True)
    manifest = {
        "tesseract_version": TESSERACT_VERSION,
        "tessdata_commit": TESSDATA_COMMIT,
        "installer": {"name": TESSERACT_INSTALLER_NAME, "sha256": TESSERACT_INSTALLER_SHA256},
        "languages": [{"name": name, "sha256": TESSDATA_SHA256[name]} for name in REQUIRED_LANGUAGES],
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="Prepare or verify the private Tesseract OCR runtime")
    parser.add_argument("--prepare-bundle", type=Path, help="download verified OCR assets to this directory")
    parser.add_argument("--status", action="store_true", help="probe the installed runtime without installing")
    args = parser.parse_args(argv)
    if args.prepare_bundle:
        manifest = prepare_bundle(args.prepare_bundle, print)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    if args.status:
        executable, data_dir, languages = probe_runtime()
        print(json.dumps({"executable": executable, "data_dir": data_dir,
                          "languages": sorted(languages),
                          "ready": bool(executable and data_dir and set(REQUIRED_LANGUAGES).issubset(languages))},
                         ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
