$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Version = (Get-Content -LiteralPath (Join-Path $Root "VERSION") -Raw -Encoding UTF8).Trim()
$Output = Join-Path $Root "产出\客户源码"
$Archive = Join-Path $Output "AnnualReportCheck-source-v$Version.zip"

$RootFiles = @(
    "VERSION", "README.md", "overview.md", "客户源码交付说明.md", "使用说明.txt",
    "requirements.txt", "requirements-build.txt",
    "app.py", "report_profiles.py", "local_server.py", "portable_start.py", "launcher.py", "desktop.py", "启动工具.bat",
    "打包客户版本.ps1", "打包客户源码.ps1", "合并并启动客户版本.bat"
)
$TreeFilters = @{
    "application" = "*.py"
    "audit_core" = "*.py"
    "audit_v2" = "*.py"
    "config" = "*.json"
    "hooks" = "*.py"
    "observability" = "*.py"
    "presentation" = "*.py"
    "tests" = "*.py"
    "web" = "*.html", "*.css", "*.js"
}
$Files = [System.Collections.Generic.List[string]]::new()
foreach ($Relative in $RootFiles) {
    $Path = Join-Path $Root $Relative
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing source file: $Relative" }
    $Files.Add($Path)
}
foreach ($Directory in $TreeFilters.Keys) {
    $Base = Join-Path $Root $Directory
    foreach ($Filter in $TreeFilters[$Directory]) {
        Get-ChildItem -LiteralPath $Base -Recurse -File -Filter $Filter | ForEach-Object { $Files.Add($_.FullName) }
    }
}
$Template = Join-Path $Root "样板\新华保险_2025年度_勾稽底稿.xlsx"
if (-not (Test-Path -LiteralPath $Template -PathType Leaf)) { throw "Missing Excel template" }
$Files.Add($Template)

New-Item -ItemType Directory -Path $Output -Force | Out-Null
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$TemporaryArchive = "$Archive.tmp"
if (Test-Path -LiteralPath $TemporaryArchive) { Remove-Item -LiteralPath $TemporaryArchive -Force }
$Stream = [System.IO.File]::Create($TemporaryArchive)
$Zip = [System.IO.Compression.ZipArchive]::new($Stream, [System.IO.Compression.ZipArchiveMode]::Create, $false, [System.Text.Encoding]::UTF8)
try {
    foreach ($Path in ($Files | Sort-Object -Unique)) {
        $Relative = $Path.Substring($Root.Length + 1).Replace('\', '/')
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($Zip, $Path, $Relative, [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
    }
}
finally {
    $Zip.Dispose()
}
Move-Item -LiteralPath $TemporaryArchive -Destination $Archive -Force
$Hash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash
Write-Host "Source package: $Archive"
Write-Host "Files: $(($Files | Sort-Object -Unique).Count)"
Write-Host "SHA256: $Hash"
