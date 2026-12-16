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
    parser.add_argument("--part-size", type=int, default=19_000_000)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.part_size <= 0 or args.part_size > 20_000_000:
        parser.error("--part-size must be between 1 and 20,000,000 bytes")

    version = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
    package_name = f"AnnualReportCheck-portable-v{version}"
    output = (
        args.output_dir
        if args.output_dir
        else ROOT / "产出" / "客户邮件分卷" / f"v{version}-portable"
    )
    output.mkdir(parents=True, exist_ok=True)
    for old in output.glob(f"{package_name}.zip.part.*"):
        old.unlink()

    with tempfile.TemporaryDirectory(prefix="annual-check-portable-") as temporary:
        work = Path(temporary)
        package_root = work / package_name
        package_root.mkdir(parents=True)
        wheels = _prepare_wheels(work, args.wheel_dir)
        _prepare_runtime(package_root, work, wheels, args.python_embed_zip)
        _copy_application(package_root)
        _write_launchers(package_root, version)
        archive = work / f"{package_name}.zip"
        _build_archive(package_root, archive)
        archive_sha = _sha256(archive)
        parts = _split_archive(archive, output, package_name, args.part_size)

    _write_assembly(
        output,
        package_name,
        archive_sha,
        [part.name for part in sorted(parts)],
    )
    (output / f"{package_name}.zip.sha256").write_text(
        archive_sha + "\n", encoding="ascii",
    )
    checksums = [
        f"{_sha256(part)}  {part.name}" for part in sorted(parts)
    ]
    (output / "SHA256SUMS.txt").write_text(
        "\n".join(checksums) + "\n", encoding="ascii",
    )
    print(f"Portable package parts: {output}")
    print(f"Parts: {len(parts)}")
    for part in sorted(parts):
        print(f"{part.stat().st_size:>11}  {part.name}")
    print(f"Archive SHA256: {archive_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
