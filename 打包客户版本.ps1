param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
$Version = (Get-Content -LiteralPath (Join-Path $ProjectRoot "VERSION") -Raw).Trim()
$PackageBase = "AnnualReportCheck-v$Version.zip"
$OutputDirectory = Join-Path $ProjectRoot "产出\客户交付"
$VolumeDirectory = Join-Path $ProjectRoot ("产出\客户邮件分卷\v" + $Version)
$WorkDirectory = Join-Path $env:TEMP "annual-check-pyi-work"
$SpecDirectory = Join-Path $env:TEMP "annual-check-pyi-spec"
$OcrDirectory = Join-Path $ProjectRoot "产出\tesseract-runtime"

& $Python -c "import PyInstaller, fitz, docx, openpyxl; print('Build dependencies OK')"
if ($LASTEXITCODE -ne 0) {
    throw "Build dependencies are missing. Install requirements.txt and pyinstaller first."
}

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

& $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name "AnnualReportCheck" `
    --distpath $OutputDirectory `
    --workpath $WorkDirectory `
    --specpath $SpecDirectory `
    --additional-hooks-dir (Join-Path $ProjectRoot "hooks") `
    --exclude-module numpy `
    --exclude-module onnxruntime `
    --exclude-module pymupdf4llm `
    --exclude-module pymupdf_layout `
    --exclude-module torch `
    --exclude-module tensorflow `
    --exclude-module scipy `
    --exclude-module pandas `
    --exclude-module matplotlib `
    --add-data "$(Join-Path $ProjectRoot 'VERSION');." `
    --add-data "$(Join-Path $ProjectRoot 'web');web" `
    --add-data "$(Join-Path $ProjectRoot 'config');config" `
    --add-data "$OcrDirectory;tesseract-runtime" `
    --add-data "$(Join-Path $ProjectRoot '样板\新华保险_2025年度_勾稽底稿.xlsx');样板" `
    (Join-Path $ProjectRoot "desktop.py")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$Instructions = Join-Path $ProjectRoot "使用说明.txt"
$Archive = Join-Path $ProjectRoot ("产出\" + $PackageBase)
for ($Attempt = 1; $Attempt -le 5; $Attempt++) {
    try {
        Compress-Archive -LiteralPath (Join-Path $OutputDirectory "AnnualReportCheck.exe"), $Instructions -DestinationPath $Archive -CompressionLevel Optimal -Force -ErrorAction Stop
        break
    }
    catch {
        if ($Attempt -eq 5) { throw }
        Start-Sleep -Seconds 2
    }
}

New-Item -ItemType Directory -Path $VolumeDirectory -Force | Out-Null
$VolumePattern = Join-Path $VolumeDirectory ($PackageBase + ".part*")
Get-ChildItem -Path $VolumePattern -File -ErrorAction SilentlyContinue | Remove-Item -Force
$MergeTemplate = Get-Content -LiteralPath (Join-Path $ProjectRoot "合并并启动客户版本.bat") -Raw
$MergeContents = $MergeTemplate.Replace("__VERSION__", $Version)
[System.IO.File]::WriteAllText((Join-Path $VolumeDirectory "MergeAndStart.bat"), $MergeContents, [System.Text.Encoding]::ASCII)
$Instructions = @"
Annual Report Check customer email package

Version: $Version
Place all part files and MergeAndStart.bat in the same folder.
Double-click MergeAndStart.bat to join the parts, extract the app, and start it.

Each part is limited to 35,000,000 bytes (35 MB), below the 40 MB email limit.
Download every part before running the merge script.
"@
Set-Content -LiteralPath (Join-Path $VolumeDirectory "README.txt") -Value $Instructions -Encoding ASCII

$PartSize = 35000000
$InputStream = [System.IO.File]::OpenRead($Archive)
try {
    $Buffer = New-Object byte[] (1024 * 1024)
    $PartNumber = 1
    while ($InputStream.Position -lt $InputStream.Length) {
        $PartPath = "{0}.{1:D3}" -f (Join-Path $VolumeDirectory ($PackageBase + ".part")), $PartNumber
        $OutputStream = [System.IO.File]::Create($PartPath)
        try {
            $PartBytes = 0
            while ($PartBytes -lt $PartSize -and $InputStream.Position -lt $InputStream.Length) {
                $ReadCount = $InputStream.Read($Buffer, 0, [Math]::Min($Buffer.Length, $PartSize - $PartBytes))
                if ($ReadCount -le 0) { break }
                $OutputStream.Write($Buffer, 0, $ReadCount)
                $PartBytes += $ReadCount
            }
        }
        finally {
            $OutputStream.Dispose()
        }
        $PartNumber++
    }
}
finally {
    $InputStream.Dispose()
}

$Volumes = Get-ChildItem -Path (Join-Path $VolumeDirectory ($PackageBase + ".part.*")) -File
if (-not $Volumes -or ($Volumes | Where-Object Length -gt $PartSize)) {
    throw "Volume generation failed or a volume exceeds 35 MB."
}
Write-Host "Customer package created: $Archive"
Write-Host "Email volumes created in: $VolumeDirectory"
Get-ChildItem -Path (Join-Path $VolumeDirectory ($PackageBase + ".part.*")) -File | Select-Object Name, Length | Format-Table -AutoSize
