"""Build an email-friendly Windows portable runtime package on any OS."""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYTHON_EMBED_VERSION = "3.11.9"
PYTHON_EMBED_URL = (
    "https://www.python.org/ftp/python/"
    f"{PYTHON_EMBED_VERSION}/python-{PYTHON_EMBED_VERSION}-embed-amd64.zip"
)
WINDOWS_REQUIREMENTS = (
    "PyMuPDF==1.28.2",
    "python-docx==1.2.0",
    "openpyxl==3.1.5",
    "Pillow==13.0.0",
)
SOURCE_FILES = (
    "VERSION",
    "README.md",
    "overview.md",
    "使用说明.txt",
    "requirements.txt",
    "app.py",
    "local_server.py",
    "portable_start.py",
    "report_profiles.py",
)
SOURCE_DIRECTORIES = (
    "application",
    "audit_core",
    "audit_v2",
    "config",
    "observability",
    "presentation",
    "web",
)


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        url, headers={"User-Agent": "AnnualCheckWorkbench/packager"},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        with destination.open("wb") as output:
            shutil.copyfileobj(response, output)


def _copy_tree(source: Path, destination: Path) -> None:
    def ignore(_directory, names):
        return {
            name for name in names
            if name in {"__pycache__", ".pytest_cache", ".mypy_cache"}
            or name.endswith((".pyc", ".pyo"))
        }

    shutil.copytree(source, destination, ignore=ignore, dirs_exist_ok=True)


def _prepare_wheels(work: Path, wheel_source: Path | None) -> Path:
    wheel_dir = work / "wheels"
    if wheel_source:
        wheel_dir.mkdir(parents=True, exist_ok=True)
        for wheel in wheel_source.glob("*.whl"):
            shutil.copy2(wheel, wheel_dir / wheel.name)
    else:
        subprocess.run(
            [
                "python", "-m", "pip", "download",
                "--dest", str(wheel_dir),
                "--only-binary=:all:",
                "--platform", "win_amd64",
                "--python-version", "311",
                "--implementation", "cp",
                "--abi", "cp311",
                *WINDOWS_REQUIREMENTS,
            ],
            check=True,
        )
    wheels = sorted(wheel_dir.glob("*.whl"))
    if not wheels:
        raise RuntimeError("No Windows wheels were prepared")
    return wheel_dir


def _prepare_runtime(
    package_root: Path,
    work: Path,
    wheels: Path,
    python_zip: Path | None,
) -> None:
    archive = python_zip or work / f"python-{PYTHON_EMBED_VERSION}-embed-amd64.zip"
    if python_zip is None:
        _download(PYTHON_EMBED_URL, archive)
    runtime = package_root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    shutil.unpack_archive(str(archive), str(runtime))
    pth = runtime / "python311._pth"
    pth.write_text(
        "python311.zip\n"
        ".\n"
        "..\n"
        "Lib\\site-packages\n"
        "import site\n",
        encoding="ascii",
    )
    site_packages = runtime / "Lib" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "python", "-m", "pip", "install",
            "--target", str(site_packages),
            "--no-deps",
            "--only-binary=:all:",
            "--platform", "win_amd64",
            "--python-version", "311",
            "--implementation", "cp",
            "--abi", "cp311",
            *[str(wheel) for wheel in sorted(wheels.glob("*.whl"))],
        ],
        check=True,
    )
    shutil.rmtree(site_packages / "pymupdf" / "mupdf-devel", ignore_errors=True)
    for cache in list(site_packages.rglob("__pycache__")):
        shutil.rmtree(cache, ignore_errors=True)
    for compiled in site_packages.rglob("*.py[co]"):
        compiled.unlink(missing_ok=True)


def _reuse_runtime_from(package_root: Path, source_path: Path) -> None:
    """Extract a verified Windows ``runtime/`` directory from a previous portable package or split parts."""
    if not source_path.exists():
        raise FileNotFoundError(f"Runtime source does not exist: {source_path}")
    runtime_dst = package_root / "runtime"
    runtime_dst.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="annual-check-reuse-") as tmp:
        tmp_dir = Path(tmp)
        if source_path.is_dir():
            parts = sorted(source_path.glob("*.zip.part.*"))
            zips = sorted(source_path.glob("*.zip"))
            if parts:
                # Group by prefix before .zip.part. so unrelated zips aren't mixed.
                prefix = parts[0].name.split(".zip.part.")[0]
                matched_parts = [p for p in parts if p.name.startswith(f"{prefix}.zip.part.")]
                joined = tmp_dir / "source_portable.zip"
                with joined.open("wb") as out:
                    for part in matched_parts:
                        with part.open("rb") as inp:
                            shutil.copyfileobj(inp, out)
                archive = joined
            elif zips:
                archive = zips[0]
            else:
                direct_rt = source_path / "runtime"
                if not direct_rt.is_dir():
                    raise RuntimeError(f"No portable zip/parts/runtime found under: {source_path}")
                _copy_tree(direct_rt, runtime_dst)
                archive = None
        else:
            archive = source_path

        if archive is not None:
            with zipfile.ZipFile(archive, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = info.filename
                    if rel.startswith("runtime/"):
                        sub = rel[len("runtime/"):]
                    else:
                        idx = rel.find("/runtime/")
                        if idx < 0:
                            continue
                        sub = rel[idx + len("/runtime/"):]
                    if not sub or ".." in Path(sub).parts:
                        continue
                    target = runtime_dst / sub
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)

    for required in ("python.exe", "python311.dll", "python311.zip", "python311._pth"):
        if not (runtime_dst / required).is_file():
            raise RuntimeError(f"Reused runtime is incomplete; missing: runtime/{required}")
    lxml_dir = runtime_dst / "Lib" / "site-packages" / "lxml"
    if not lxml_dir.is_dir():
        raise RuntimeError(f"Reused runtime is missing required lxml package: {lxml_dir}")


def _copy_application(package_root: Path) -> None:
    for name in SOURCE_FILES:
        source = ROOT / name
        if not source.is_file():
            raise FileNotFoundError(source)
        shutil.copy2(source, package_root / name)
    for name in SOURCE_DIRECTORIES:
        source = ROOT / name
        if not source.is_dir():
            raise FileNotFoundError(source)
        _copy_tree(source, package_root / name)
    template = ROOT / "样板" / "新华保险_2025年度_勾稽底稿.xlsx"
    if not template.is_file():
        raise FileNotFoundError(template)
    destination = package_root / "样板" / template.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template, destination)


def _write_launchers(package_root: Path, version: str) -> None:
    start = """@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH="
title Annual Report Check
set "MISSING="
if not exist "%~dp0runtime\\python.exe" set "MISSING=%MISSING%runtime\\python.exe "
if not exist "%~dp0runtime\\python311.dll" set "MISSING=%MISSING%runtime\\python311.dll "
if not exist "%~dp0runtime\\python311.zip" set "MISSING=%MISSING%runtime\\python311.zip "
if not exist "%~dp0runtime\\python311._pth" set "MISSING=%MISSING%runtime\\python311._pth "
if not exist "%~dp0portable_start.py" set "MISSING=%MISSING%portable_start.py"
if defined MISSING goto :missing_runtime
echo Starting Annual Report Check...
"%~dp0runtime\\python.exe" "%~dp0portable_start.py"
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%

:missing_runtime
echo Portable Python runtime is incomplete under: "%~dp0runtime"
echo Missing files: %MISSING%
pause
exit /b 1
"""
    _write_batch(package_root / "Start.bat", start)
    readme = f"""年报勾稽工作台便携版 {version}

1. 将所有 part 文件和 AssembleAndStart.bat 放在同一个文件夹。
2. 双击 AssembleAndStart.bat，脚本会自动合并、校验、解压并启动。
3. 已安装 Tesseract 时直接启动；未安装时会先弹窗询问，确认后才下载并安装固定版本。
4. 拒绝 OCR 安装不会阻止程序启动，文本型 PDF 和 DOCX 仍可正常处理。
5. 本工具不需要客户机器预装 Python。

数据只保存在本机，不上传到外部服务。
"""
    (package_root / "README.txt").write_text(readme, encoding="utf-8")


def _write_batch(path: Path, text: str) -> None:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.write_bytes(normalized.replace("\n", "\r\n").encode("ascii"))


def _build_archive(package_root: Path, archive: Path) -> None:
    with zipfile.ZipFile(
        archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9,
    ) as bundle:
        for path in sorted(package_root.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(package_root).as_posix())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _split_archive(
    archive: Path,
    output: Path,
    package_name: str,
    part_size: int,
) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    with archive.open("rb") as stream:
        index = 1
        while True:
            chunk = stream.read(part_size)
            if not chunk:
                break
            part = output / f"{package_name}.zip.part.{index:03d}"
            part.write_bytes(chunk)
            if part.stat().st_size > part_size:
                raise RuntimeError(f"Part exceeds limit: {part}")
            parts.append(part)
            index += 1
    if not parts:
        raise RuntimeError("No package parts were generated")
    return parts


def _write_assembly(
    output: Path,
    package_name: str,
    archive_sha: str,
    part_names: list[str],
) -> None:
    part_args = "+".join(f'"{name}"' for name in part_names)
    assembly = r"""@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "ROOT=%~dp0"
cd /d "%ROOT%"
set "BASE=__PACKAGE_NAME__"
set "ZIP_PATH=%ROOT%%BASE%.zip"
set "APP=%ROOT%%BASE%-__ARCHIVE_PREFIX__"
set "STAGE=%APP%_extracting"
set "PACKAGE_ZIP=%ZIP_PATH%"
set "PACKAGE_STAGE=%STAGE%"

echo Joining package parts...
copy /Y /B __PART_ARGS__ "%ZIP_PATH%" >nul
if errorlevel 1 goto :failed

powershell -NoProfile -ExecutionPolicy Bypass -Command "$actual=(Get-FileHash -LiteralPath $env:PACKAGE_ZIP -Algorithm SHA256).Hash.ToLower(); if ($actual -ne '__ARCHIVE_SHA__') { Write-Host 'Package checksum mismatch.'; exit 1 }"
if errorlevel 1 goto :failed

if not exist "%APP%\runtime\python.exe" goto :extract
if not exist "%APP%\runtime\python311.dll" goto :extract
if not exist "%APP%\runtime\python311.zip" goto :extract
if not exist "%APP%\runtime\python311._pth" goto :extract
if not exist "%APP%\portable_start.py" goto :extract
goto :start_app

:extract
echo Extracting package...
if exist "%STAGE%" rmdir /S /Q "%STAGE%"
if exist "%STAGE%" goto :failed_locked
mkdir "%STAGE%"
if errorlevel 1 goto :failed
if exist "%SystemRoot%\System32\tar.exe" (
  "%SystemRoot%\System32\tar.exe" -xf "%ZIP_PATH%" -C "%STAGE%"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; Expand-Archive -LiteralPath $env:PACKAGE_ZIP -DestinationPath $env:PACKAGE_STAGE -Force"
)
if not exist "%STAGE%\runtime\python.exe" goto :powershell_extract
if not exist "%STAGE%\runtime\python311.dll" goto :powershell_extract
if not exist "%STAGE%\runtime\python311.zip" goto :powershell_extract
if not exist "%STAGE%\runtime\python311._pth" goto :powershell_extract
if not exist "%STAGE%\portable_start.py" goto :failed
goto :stage_ready

:powershell_extract
echo Retrying extraction with PowerShell...
if exist "%STAGE%" rmdir /S /Q "%STAGE%"
if exist "%STAGE%" goto :failed_locked
mkdir "%STAGE%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; Expand-Archive -LiteralPath $env:PACKAGE_ZIP -DestinationPath $env:PACKAGE_STAGE -Force"
if errorlevel 1 goto :failed
if not exist "%STAGE%\runtime\python.exe" goto :failed
if not exist "%STAGE%\runtime\python311.dll" goto :failed
if not exist "%STAGE%\runtime\python311.zip" goto :failed
if not exist "%STAGE%\runtime\python311._pth" goto :failed
if not exist "%STAGE%\portable_start.py" goto :failed

:stage_ready
if exist "%APP%" rmdir /S /Q "%APP%"
if exist "%APP%" goto :failed_locked
move "%STAGE%" "%APP%" >nul
if errorlevel 1 goto :failed

:start_app
if not exist "%APP%\runtime\python.exe" goto :failed
if not exist "%APP%\runtime\python311.dll" goto :failed
if not exist "%APP%\runtime\python311.zip" goto :failed
if not exist "%APP%\runtime\python311._pth" goto :failed
if not exist "%APP%\portable_start.py" goto :failed
call "%APP%\Start.bat"
exit /b %errorlevel%

:failed_locked
echo Cannot replace the existing application folder:
echo "%APP%"
echo Close any running Annual Report Check window and try again.
pause
exit /b 1

:failed
echo Assembly or startup failed.
echo Verify every part is present and the extracted runtime is complete.
pause
exit /b 1
"""
    assembly = assembly.replace("__PACKAGE_NAME__", package_name)
    assembly = assembly.replace("__ARCHIVE_SHA__", archive_sha.lower())
    assembly = assembly.replace("__ARCHIVE_PREFIX__", archive_sha.lower()[:12])
    assembly = assembly.replace("__PART_ARGS__", part_args)
    _write_batch(output / "AssembleAndStart.bat", assembly)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel-dir", type=Path)
    parser.add_argument("--python-embed-zip", type=Path)
    parser.add_argument("--reuse-runtime-from", type=Path)
    parser.add_argument("--part-size", type=int, default=39_000_000)
    parser.add_argument("--force-split", action="store_true")
    parser.add_argument("--package-tag", type=str, default="")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.part_size <= 0 or args.part_size > 40_000_000:
        parser.error("--part-size must be between 1 and 40,000,000 bytes")

    version = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
    tag = args.package_tag.strip()
    suffix = f"-{tag}" if tag else ""
    package_name = f"AnnualReportCheck-portable-v{version}{suffix}"
    output = (
        args.output_dir
        if args.output_dir
        else ROOT / "产出" / "客户邮件分卷" / f"v{version}{suffix}-portable"
    )
    output.mkdir(parents=True, exist_ok=True)
    for old in output.glob(f"{package_name}.zip*"):
        old.unlink()
    for old_name in ("AssembleAndStart.bat", "README-邮件使用说明.txt", "SHA256SUMS.txt"):
        old_file = output / old_name
        if old_file.is_file():
            old_file.unlink()

    with tempfile.TemporaryDirectory(prefix="annual-check-portable-") as temporary:
        work = Path(temporary)
        package_root = work / package_name
        package_root.mkdir(parents=True)
        if args.reuse_runtime_from:
            _reuse_runtime_from(package_root, args.reuse_runtime_from)
        else:
            wheels = _prepare_wheels(work, args.wheel_dir)
            _prepare_runtime(package_root, work, wheels, args.python_embed_zip)
        _copy_application(package_root)
        _write_launchers(package_root, f"{version}{suffix}")
        archive = work / f"{package_name}.zip"
        _build_archive(package_root, archive)
        archive_size = archive.stat().st_size
        archive_sha = _sha256(archive)

        if not args.force_split and archive_size <= args.part_size:
            single_zip = output / f"{package_name}.zip"
            shutil.copy2(archive, single_zip)
            delivered = [single_zip]
            (output / f"{package_name}.zip.sha256").write_text(
                archive_sha + "\n", encoding="ascii",
            )
            (output / "SHA256SUMS.txt").write_text(
                f"{archive_sha}  {single_zip.name}\n", encoding="ascii",
            )
            email_readme = f"""年报勾稽审计辅助工具便携版 {version}{suffix}（邮件直发单文件版）

压缩包：{single_zip.name}（{archive_size:,} 字节，低于 40 MB 邮件附件上限）
SHA-256：{archive_sha}

使用步骤（Windows，无需预装 Python）：
1. 将 {single_zip.name} 完整解压到本地任意不含特殊符号的文件夹。
2. 双击解压目录中的 Start.bat 启动工具，浏览器将自动打开本地工作台。
3. Word（.docx）文档默认启用 V2 结构化原生审计引擎（无需 OCR、无需联网、纯离线运行）。
   如需对比旧版引擎，可在启动前设置环境变量 AUDIT_ENGINE=v1。
4. 如需处理扫描版 PDF，首次启动时按提示选择是否安装 Tesseract OCR；跳过不影响 Word 与文本型 PDF。

说明：本工具完全在本机运行，不上传任何年报数据至外部服务。
"""
            (output / "README-邮件使用说明.txt").write_text(email_readme, encoding="utf-8")
            print(f"Single-file email package: {output}")
            print(f"{archive_size:>11}  {single_zip.name}")
            print(f"Archive SHA256: {archive_sha}")
            return 0

        parts = _split_archive(archive, output, package_name, args.part_size)
        delivered = sorted(parts)

    _write_assembly(
        output,
        package_name,
        archive_sha,
        [part.name for part in delivered],
    )
    (output / f"{package_name}.zip.sha256").write_text(
        archive_sha + "\n", encoding="ascii",
    )
    checksums = [
        f"{_sha256(part)}  {part.name}" for part in delivered
    ]
    (output / "SHA256SUMS.txt").write_text(
        "\n".join(checksums) + "\n", encoding="ascii",
    )
    print(f"Portable package parts: {output}")
    print(f"Parts: {len(delivered)}")
    for part in delivered:
        print(f"{part.stat().st_size:>11}  {part.name}")
    print(f"Archive SHA256: {archive_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
