#requires -Version 5.1
$ErrorActionPreference = 'Stop'
try {
    $exe = Join-Path $PSScriptRoot 'server plus.exe'
    if (-not [IO.File]::Exists($exe)) { throw '请把本工具解压到原来 server plus.exe 所在的文件夹。' }
    $envFile = Join-Path $env:ProgramFiles 'JIMI Public HTTPS\VaultIdentity\proxy.env'
    if (-not [IO.File]::Exists($envFile)) { throw '请先运行「启用加密群直连.cmd」。' }
    $record = [IO.File]::ReadAllText($envFile)
    if ($record -cnotmatch '\AJIMI_VAULT_TLS_PROXY_TOKEN=([0-9a-f]{64})\s*\z') { throw '代理凭据不可用，请检查原安装。' }
    if (Get-Process -Name 'server plus' -ErrorAction SilentlyContinue) { throw '已有服务端正在运行。请先从服务端窗口退出，再启动新版。' }
    # Scoped to this short-lived launcher and its GUI child; no machine-wide or user-wide variable.
    $env:JIMI_VAULT_TLS_PROXY_TOKEN = $Matches[1]
    Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot
} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
