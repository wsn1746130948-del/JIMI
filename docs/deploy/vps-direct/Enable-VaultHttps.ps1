#requires -Version 5.1
# Desktop Windows PowerShell. No server credentials or certificate keys ship in this kit.
$ErrorActionPreference = 'Stop'
$name = 'JimiPublicHttps'
$install = Join-Path $env:ProgramFiles 'JIMI Public HTTPS'
$caddy = Join-Path $install 'caddy.exe'
$legacy = Join-Path $install 'Caddyfile'
$config = Join-Path $install 'Caddyfile.secure-groups'
$private = Join-Path $install 'VaultIdentity'
$envfile = Join-Path $private 'proxy.env'
$oldCommand = '"{0}" run --config "{1}" --adapter caddyfile' -f $caddy, $legacy
$newCommand = '"{0}" run --config "{1}" --adapter caddyfile --envfile "{2}"' -f $caddy, $config, $envfile
function Normalize([string]$value) { return $value.Replace("`r`n","`n").Trim() }
function Test-JimiProxyUpgrade([string]$installed, [string]$template) {
    $current = Normalize $template
    if ((Normalize $installed) -ceq $current) { return $false }
    # Only migrate the unmodified, previously shipped group-only route.
    $match = "@protected path /api/secure-groups/* /api/oxygen/assistant/speech/clip`n`thandle @protected {"
    $previous = $current.Replace($match, 'handle /api/secure-groups/* {')
    if ((Normalize $installed) -ceq $previous) { return $true }
    throw '加密群代理配置已经自定义，已保留。'
}
function Assert-NoLink([string]$path) {
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -Force -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing a redirected installation path: $path"
    }
}
function Set-ServiceCommand([string]$line) {
    $svc = Get-CimInstance Win32_Service -Filter "Name='JimiPublicHttps'"
    $result = Invoke-CimMethod -InputObject $svc -MethodName Change -Arguments @{PathName=$line}
    if ($result.ReturnValue -ne 0) { throw "Service configuration failed ($($result.ReturnValue))." }
}
try {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]::new($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw '请以管理员身份运行「启用加密群直连.cmd」。'
    }
    $svc = Get-CimInstance Win32_Service -Filter "Name='JimiPublicHttps'"
    if (-not $svc) {
        # Preserve the established bootstrapping flow (listener, ACME storage, firewall and recovery).
        & (Join-Path $PSHOME 'powershell.exe') -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Enable-JimiHttps.ps1')
        if ($LASTEXITCODE -ne 0) { throw '首次直连安装未完成。请先启动 VPS 上原来的 JIMI 服务端并按提示重试。' }
        $svc = Get-CimInstance Win32_Service -Filter "Name='JimiPublicHttps'"
    }
    if (-not $svc -or $svc.PathName -notin @($oldCommand,$newCommand) -or $svc.StartName -notin @('NT AUTHORITY\LocalService','LocalService')) {
        throw '检测到自定义 Windows 服务。请按说明手动接入，原服务配置已保留。'
    }
    foreach ($path in @($install,$caddy,$legacy,$private,$envfile,$config)) { Assert-NoLink $path }
    if ((Get-FileHash -LiteralPath $caddy -Algorithm SHA256).Hash -ne '2622E239C79DF700B0EB92CBD950D1EDEE365E155A7859F358F0E55F002DF591') {
        throw '此版本的 Caddy 与原直连包不同，已保留现有安装。'
    }
    $original = Normalize ([IO.File]::ReadAllText($legacy))
    if ($original -cne (Normalize ([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'Caddyfile'))))) {
        throw '现有站点有自定义配置，已保留。请按说明添加加密群路由。'
    }
    $template = Join-Path $PSScriptRoot 'Caddyfile.secure-groups'
    $upgradeRoute = $false
    if (Test-Path -LiteralPath $config) {
        $installedConfig = [IO.File]::ReadAllText($config)
        $upgradeRoute = Test-JimiProxyUpgrade $installedConfig ([IO.File]::ReadAllText($template))
    }
    & $caddy adapt --adapter caddyfile --config $template | Out-Null
    if ($LASTEXITCODE -ne 0) { throw '安全站点配置无法解析。' }

    # Create a private directory before writing any secret, including partial/failed installations.
    $admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    $serviceId = [Security.Principal.SecurityIdentifier]::new('S-1-5-19')
    $allowed = @($admins.Value,$system.Value,$serviceId.Value,$id.User.Value)
    if (-not [IO.Directory]::Exists($private)) {
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetAccessRuleProtection($true,$false)
        foreach ($identity in @($admins,$system,$serviceId,$id.User)) {
            $rights = if ($identity.Value -in @($admins.Value,$system.Value)) { 'FullControl' } else { 'ReadAndExecute' }
            $rule = [Security.AccessControl.FileSystemAccessRule]::new($identity,$rights,'ContainerInherit,ObjectInherit','None','Allow')
            $acl.AddAccessRule($rule)
        }
        $null = [IO.Directory]::CreateDirectory($private,$acl)
    }
    foreach ($file in @($private,$envfile)) {
        if (-not (Test-Path -LiteralPath $file)) { continue }
        $acl = Get-Acl -LiteralPath $file
        $rules = $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
        if ($rules | Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $allowed }) {
            throw '代理凭据目录已有其他访问授权，请检查权限；已有密钥不会被覆盖。'
        }
    }
    if (Test-Path -LiteralPath $envfile) {
        if ([IO.File]::ReadAllText($envfile) -cnotmatch '\AJIMI_VAULT_TLS_PROXY_TOKEN=[0-9a-f]{64}\s*\z') {
            throw '现有代理凭据损坏，请从原安装恢复。'
        }
    } else {
        if ($svc.PathName -eq $newCommand) { throw '已有部署缺少代理凭据，请恢复原凭据。' }
        $token = [Environment]::GetEnvironmentVariable('JIMI_VAULT_TLS_PROXY_TOKEN')
        if ($token -and $token -cnotmatch '\A[0-9a-f]{64}\z') {
            throw '检测到自定义代理凭据；请使用手动方式保留现有配置。'
        }
        if (-not $token) {
            $bytes = [byte[]]::new(32)
            $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
            try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
            $token = [BitConverter]::ToString($bytes).Replace('-','').ToLowerInvariant()
        }
        $stream = [IO.File]::Open($envfile,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try {
            $record = [Text.Encoding]::ASCII.GetBytes("JIMI_VAULT_TLS_PROXY_TOKEN=$token")
            $stream.Write($record,0,$record.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose(); $token=$null }
    }
    $changed = $svc.PathName -ne $newCommand
    $wasRunning = $svc.State -eq 'Running'
    $restoreRoute = $false
    try {
        if (($changed -or $upgradeRoute) -and $wasRunning) { Stop-Service -Name $name -ErrorAction Stop }
        if ($upgradeRoute) {
            if ([IO.File]::ReadAllText($config) -cne $installedConfig) { throw '配置已改变，请重新运行。' }
            $restoreRoute = $true
            [IO.File]::Copy($template,$config,$true)
        } elseif (-not (Test-Path -LiteralPath $config)) {
            [IO.File]::Copy($template,$config,$false)
        }
        if ($changed) { Set-ServiceCommand $newCommand }
        if ((Get-Service $name).Status -ne 'Running') { Start-Service -Name $name }
        (Get-Service $name).WaitForStatus('Running',[TimeSpan]::FromSeconds(15))
        $ready = $false
        for ($i=0; $i -lt 12; $i++) {
            $pidOfService = (Get-CimInstance Win32_Service -Filter "Name='JimiPublicHttps'").ProcessId
            if ($pidOfService -gt 0 -and (Get-NetTCPConnection -State Listen -LocalPort 443 -OwningProcess $pidOfService -ErrorAction SilentlyContinue)) { $ready=$true; break }
            Start-Sleep -Milliseconds 500
        }
        if (-not $ready) { throw 'Caddy 未开始监听 HTTPS。' }
    } catch {
        if ($changed -or $upgradeRoute) {
            if ((Get-Service $name).Status -ne 'Stopped') { Stop-Service -Name $name }
            if ($restoreRoute) { [IO.File]::WriteAllText($config, $installedConfig) }
            if ($changed) { Set-ServiceCommand $oldCommand }
            if ($wasRunning) { Start-Service -Name $name }
        }
        throw
    }
    Write-Host '加密群与云端朗读 HTTPS 代理已就绪。关闭旧服务端窗口，再双击「启动服务端.cmd」运行新版 server plus.exe。'
} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
