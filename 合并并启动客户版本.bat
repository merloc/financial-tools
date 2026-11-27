@echo off
setlocal
set "BASE=%~dp0AnnualReportCheck-v__VERSION__.zip"
set "EXTRACT_DIR=%~dp0AnnualReportCheck-v__VERSION__"

echo Joining package parts...
 powershell -NoProfile -ExecutionPolicy Bypass -Command "$parts = @(Get-ChildItem -LiteralPath '%~dp0' -Filter 'AnnualReportCheck-v__VERSION__.zip.part.*' -File | Sort-Object Name); if ($parts.Count -lt 2) { throw 'Download all package parts first.' }; for ($i = 0; $i -lt $parts.Count; $i++) { if ($parts[$i].Name -ne ('AnnualReportCheck-v__VERSION__.zip.part.{0:D3}' -f ($i + 1))) { throw 'Package part numbering is incomplete.' } }; $out = [IO.File]::Create('%BASE%'); try { foreach ($part in $parts) { $input = [IO.File]::OpenRead($part.FullName); try { $input.CopyTo($out) } finally { $input.Dispose() } } } finally { $out.Dispose() }"
if errorlevel 1 (
    echo Join failed. Check all numbered parts are present.
    pause
    exit /b 1
)

if not exist "%EXTRACT_DIR%\AnnualReportCheck.exe" (
    echo Extracting package...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference = 'Stop'; Expand-Archive -LiteralPath '%BASE%' -DestinationPath '%EXTRACT_DIR%' -Force; if (-not (Test-Path -LiteralPath '%EXTRACT_DIR%\AnnualReportCheck.exe')) { throw 'Application file not found after extraction.' }"
    if errorlevel 1 (
        echo Extraction failed. The package may be incomplete.
        pause
        exit /b 1
    )
) else (
    echo Existing application found. Reusing it without overwriting the running executable.
)

if not exist "%EXTRACT_DIR%\AnnualReportCheck.exe" (
    echo Application file not found.
    pause
    exit /b 1
)
start "" "%EXTRACT_DIR%\AnnualReportCheck.exe"
endlocal
