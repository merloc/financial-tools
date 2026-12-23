param(
    [string]$Python = "python",
    [int]$PartSizeMB = 39,
    [switch]$IncludeOcr,
    [string]$PackageTag = "v2",
    [string]$OutputSubdir = ""
)

$ErrorActionPreference = "Stop"
if ($PartSizeMB -lt 1 -or $PartSizeMB -gt 39) {
    throw "PartSizeMB must be between 1 and 39 (strictly below 40 MB email limit)."
}

$ProjectRoot = $PSScriptRoot
$Version = (Get-Content -LiteralPath (Join-Path $ProjectRoot "VERSION") -Raw -Encoding UTF8).Trim()
$TagSuffix = if ($PackageTag -and $PackageTag.Trim()) { "-" + $PackageTag.Trim() } else { "" }
$PackageStem = "AnnualReportCheck-v$Version$TagSuffix-win64"
$PackageBase = "$PackageStem.zip"
$OutputDirectory = Join-Path $ProjectRoot "产出\客户交付"
$DefaultSubdir = "v$Version$TagSuffix-exe-40m"
$VolumeDirectory = Join-Path $ProjectRoot ("产出\客户邮件分卷\" + ($(if ($OutputSubdir) { $OutputSubdir } else { $DefaultSubdir })))
$WorkDirectory = Join-Path $env:TEMP "annual-check-pyi-work"
$SpecDirectory = Join-Path $env:TEMP "annual-check-pyi-spec"
$OcrDirectory = Join-Path $ProjectRoot "产出\tesseract-runtime"
$TemplatePath = Join-Path $ProjectRoot "样板\新华保险_2025年度_勾稽底稿.xlsx"

& $Python -c "import PyInstaller, pymupdf, fitz, docx, lxml, openpyxl, audit_v2; print('Build dependencies OK')"
if ($LASTEXITCODE -ne 0) {
    throw "Build dependencies are missing. Install requirements-build.txt first."
}

$PyiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "AnnualReportCheck",
    "--distpath", $OutputDirectory,
    "--workpath", $WorkDirectory,
    "--specpath", $SpecDirectory,
    "--additional-hooks-dir", (Join-Path $ProjectRoot "hooks"),
    "--collect-submodules", "audit_v2",
    "--collect-submodules", "lxml",
    "--collect-binaries", "lxml",
    "--hidden-import", "lxml._elementpath",
    "--hidden-import", "audit_v2.adapters.pdf_reader",
    "--hidden-import", "audit_v2.integration.envelope_adapter",
    "--hidden-import", "audit_v2.pipeline",
    "--hidden-import", "pymupdf",
    "--exclude-module", "numpy",
    "--exclude-module", "onnxruntime",
    "--exclude-module", "pymupdf4llm",
    "--exclude-module", "pymupdf_layout",
    "--exclude-module", "torch",
    "--exclude-module", "tensorflow",
    "--exclude-module", "scipy",
    "--exclude-module", "pandas",
    "--exclude-module", "matplotlib",
    "--add-data", "$(Join-Path $ProjectRoot 'VERSION');.",
    "--add-data", "$(Join-Path $ProjectRoot 'web');web",
    "--add-data", "$(Join-Path $ProjectRoot 'config');config"
)

if (Test-Path -LiteralPath $TemplatePath -PathType Leaf) {
    Write-Host "Including template workbook: $TemplatePath"
    $PyiArgs += @("--add-data", "$TemplatePath;样板")
}
else {
    Write-Host "Template workbook not found; building without optional sample template."
}

if ($IncludeOcr) {
    Write-Host "Preparing bundled Tesseract OCR runtime..."
    Push-Location $ProjectRoot
    try {
        & $Python -m audit_core.extraction.tesseract_setup --prepare-bundle $OcrDirectory
        if ($LASTEXITCODE -ne 0) {
            throw "Verified OCR runtime assets could not be prepared."
        }
    }
    finally {
        Pop-Location
    }
    $PyiArgs += @("--add-data", "$OcrDirectory;tesseract-runtime")
}
else {
    Write-Host "OCR runtime excluded (on-demand download prompt preserved for smaller EXE)."
}

$PyiArgs += (Join-Path $ProjectRoot "desktop.py")

& $Python @PyiArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$ExePath = Join-Path $OutputDirectory "AnnualReportCheck.exe"
if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
    throw "Expected executable not produced: $ExePath"
}

$Instructions = Join-Path $ProjectRoot "使用说明.txt"
$Archive = Join-Path $OutputDirectory $PackageBase
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
for ($Attempt = 1; $Attempt -le 5; $Attempt++) {
    try {
        Compress-Archive -LiteralPath $ExePath, $Instructions -DestinationPath $Archive -CompressionLevel Optimal -Force -ErrorAction Stop
        break
    }
    catch {
        if ($Attempt -eq 5) { throw }
        Start-Sleep -Seconds 2
    }
}

$ArchiveSize = (Get-Item -LiteralPath $Archive).Length
$ArchiveSha = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLower()
$PartSize = [int64]$PartSizeMB * 1000000

New-Item -ItemType Directory -Path $VolumeDirectory -Force | Out-Null
Get-ChildItem -Path $VolumeDirectory -File -ErrorAction SilentlyContinue | Remove-Item -Force

if ($ArchiveSize -le $PartSize) {
    $DeliveredZip = Join-Path $VolumeDirectory $PackageBase
    Copy-Item -LiteralPath $Archive -Destination $DeliveredZip -Force
    "$ArchiveSha  $PackageBase`n" | Set-Content -LiteralPath (Join-Path $VolumeDirectory "SHA256SUMS.txt") -Encoding ASCII -NoNewline
    $EmailReadme = @"
年报勾稽工作台 Windows 可执行版 ($Version$TagSuffix)

文件：$PackageBase（$ArchiveSize 字节，低于 40 MB 邮件附件上限，无需分卷合并）
SHA-256：$ArchiveSha
内容：仅包含 AnnualReportCheck.exe 与 使用说明.txt（不含任何源码文件）。

使用说明：
1. 将 $PackageBase 解压到本地任意文件夹。
2. 双击 AnnualReportCheck.exe 启动工作台（无需预装 Python）。
3. 处理扫描版 PDF 时按弹窗提示按需下载 OCR 组件；拒绝不影响 Word 与文本型 PDF。
4. Word (.docx) 与原生文本型 PDF 默认启用 V2 结构化审计引擎（纯离线、秒级出结果）；扫描件或数字字体缺失的 PDF 自动回退 OCR 流程。
"@
    [System.IO.File]::WriteAllText((Join-Path $VolumeDirectory "README-邮件使用说明.txt"), $EmailReadme, [System.Text.UTF8Encoding]::new($false))
    Write-Host "Single-file EXE email package created: $DeliveredZip ($ArchiveSize bytes)"
}
else {
    $InputStream = [System.IO.File]::OpenRead($Archive)
    $PartNames = [System.Collections.Generic.List[string]]::new()
    try {
        $Buffer = New-Object byte[] (1024 * 1024)
        $PartNumber = 1
        while ($InputStream.Position -lt $InputStream.Length) {
            $PartName = "{0}.part.{1:D3}" -f $PackageBase, $PartNumber
            $PartPath = Join-Path $VolumeDirectory $PartName
            $OutputStream = [System.IO.File]::Create($PartPath)
            try {
                $PartBytes = 0
                while ($PartBytes -lt $PartSize -and $InputStream.Position -lt $InputStream.Length) {
                    $ReadCount = $InputStream.Read($Buffer, 0, [Math]::Min($Buffer.Length, [int]($PartSize - $PartBytes)))
                    if ($ReadCount -le 0) { break }
                    $OutputStream.Write($Buffer, 0, $ReadCount)
                    $PartBytes += $ReadCount
                }
            }
            finally {
                $OutputStream.Dispose()
            }
            $PartNames.Add($PartName)
            $PartNumber++
        }
    }
    finally {
        $InputStream.Dispose()
    }

    $MergeScript = @"
@echo off
setlocal EnableExtensions
set "ROOT=%~dp0"
set "ZIP_PATH=%ROOT%$PackageBase"
set "EXTRACT_DIR=%ROOT%$PackageStem"
echo Joining package parts...
powershell -NoProfile -ExecutionPolicy Bypass -Command "`$parts = @(Get-ChildItem -LiteralPath '%ROOT%' -Filter '$PackageBase.part.*' -File | Sort-Object Name); if (`$parts.Count -lt 2) { throw 'Download all package parts first.' }; `$out = [IO.File]::Create('%ZIP_PATH%'); try { foreach (`$p in `$parts) { `$in = [IO.File]::OpenRead(`$p.FullName); try { `$in.CopyTo(`$out) } finally { `$in.Dispose() } } } finally { `$out.Dispose() }; `$sha = [System.Security.Cryptography.SHA256]::Create(); `$fs = [IO.File]::OpenRead('%ZIP_PATH%'); try { `$actual = ([BitConverter]::ToString(`$sha.ComputeHash(`$fs))).Replace('-', '').ToLower() } finally { `$fs.Dispose(); `$sha.Dispose() }; if (`$actual -ne '$ArchiveSha') { throw 'Package SHA256 mismatch.' }"
if errorlevel 1 (
    echo Join or checksum verification failed.
    pause
    exit /b 1
)
if not exist "%EXTRACT_DIR%\AnnualReportCheck.exe" (
    echo Extracting AnnualReportCheck.exe...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "`$ErrorActionPreference='Stop'; Expand-Archive -LiteralPath '%ZIP_PATH%' -DestinationPath '%EXTRACT_DIR%' -Force"
    if errorlevel 1 (
        echo Extraction failed.
        pause
        exit /b 1
    )
)
start "" "%EXTRACT_DIR%\AnnualReportCheck.exe"
endlocal
"@
    [System.IO.File]::WriteAllText((Join-Path $VolumeDirectory "MergeAndStart.bat"), ($MergeScript -replace "`r?`n", "`r`n"), [System.Text.Encoding]::ASCII)

    $SumLines = foreach ($Name in $PartNames) {
        $H = (Get-FileHash -LiteralPath (Join-Path $VolumeDirectory $Name) -Algorithm SHA256).Hash.ToLower()
        "$H  $Name"
    }
    [System.IO.File]::WriteAllText((Join-Path $VolumeDirectory "SHA256SUMS.txt"), (($SumLines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)

    $Readme = @"
Annual Report Check Windows EXE email package (split)

Version: $Version$TagSuffix
Full archive SHA-256: $ArchiveSha
Place all part files and MergeAndStart.bat in the same folder.
Double-click MergeAndStart.bat to join, verify SHA-256, extract, and launch AnnualReportCheck.exe.
Each part is at most $PartSizeMB MB ($PartSize bytes, strictly below 40 MB).
"@
    Set-Content -LiteralPath (Join-Path $VolumeDirectory "README.txt") -Value $Readme -Encoding ASCII
    Write-Host "Split EXE email package created ($($PartNames.Count) parts) in: $VolumeDirectory"
}

$AllFiles = Get-ChildItem -Path $VolumeDirectory -File
$Oversized = $AllFiles | Where-Object { $_.Length -gt $PartSize -or $_.Length -ge 40000000 }
if ($Oversized) {
    throw "Output contains file exceeding 40 MB limit: $($Oversized.Name -join ', ')"
}

Write-Host "Email delivery files in: $VolumeDirectory"
$AllFiles | Select-Object Name, Length | Format-Table -AutoSize
