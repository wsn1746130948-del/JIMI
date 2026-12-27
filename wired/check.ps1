[CmdletBinding()]
param(
    [switch] $Full,
    [switch] $Preview,
    [switch] $Online,
    [ValidateRange(1024,65535)] [int] $Port = 18763
)
$ErrorActionPreference = 'Stop'
$engine = Join-Path $PSScriptRoot 'engine'
$bridge = Join-Path $PSScriptRoot '..\extensions\jimi-wired'
$pub = @('pub', 'get')
if (!$Online) { $pub += '--offline' }

function Invoke-WiredCheck {
    param([string] $Executable, [string[]] $Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Check failed in $PWD ($LASTEXITCODE): $Executable $Arguments"
    }
}

if ($Full) {
    $pure = 'engine_core','engine_performance','engine_usage','engine_interop','engine_vault','engine_media','engine_scheduler','engine_cache','engine_network'
    $ui = 'engine_3d','engine_character','engine_motion','engine_usage_android','engine_interop_android','engine_vault_android','engine_media_android','engine_database','engine_adaptive','engine_resources','engine_network_android'
    $projects = @($pure + $ui | ForEach-Object { "packages/$_" }) + @('example','consumer','custom_host')
    foreach ($project in $projects) {
        Push-Location -LiteralPath (Join-Path $engine $project)
        try {
            Write-Host "== $project =="
            $dartOnly = $pure -contains (Split-Path $project -Leaf)
            $tool = if ($dartOnly) { 'dart' } else { 'flutter' }
            Invoke-WiredCheck $tool ($pub + '--enforce-lockfile')
            Invoke-WiredCheck dart @('analyze')
            $options = @('test','--reporter','expanded')
            if (!$dartOnly) { $options += '--no-pub' }
            Invoke-WiredCheck $tool $options
            if ($project -eq 'example') {
                Invoke-WiredCheck dart @('tool/verify_manual.dart')
                Invoke-WiredCheck flutter ($options + @(
                    'tool/verify_glass_routes_test.dart',
                    'tool/verify_media_foreground_test.dart',
                    'tool/verify_fusion_test.dart',
                    'tool/verify_tabs_test.dart',
                    'tool/verify_scroll_test.dart'
                ))
            }
        } finally { Pop-Location }
    }
}

Push-Location -LiteralPath $bridge
try {
    Invoke-WiredCheck flutter $pub
    Invoke-WiredCheck dart @('analyze')
    Invoke-WiredCheck flutter @('test','--no-pub','--enable-impeller','--reporter','expanded')
    if ($Preview) {
        Invoke-WiredCheck flutter @('build','web','--no-pub','--no-web-resources-cdn','--no-wasm-dry-run','--target','example/main.dart')
        Write-Host "Preview at http://127.0.0.1:$Port/ (Ctrl+C to stop)"
        Invoke-WiredCheck python @('-m','http.server',"$Port",'--bind','127.0.0.1','--directory','build/web')
    }
} finally { Pop-Location }
