$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

& (Join-Path $PSScriptRoot 'install-shortcut.ps1')

$workspace = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$devCachePath = Join-Path $workspace 'work'
if (Test-Path $devCachePath) {
    $cachePath = Join-Path $devCachePath 'pip-cache'
    $env:CAPI_VOZ_CACHE_DIR = $devCachePath
    $env:VOXSHIELD_CACHE_DIR = $devCachePath # compatibilidade com versões anteriores
} else {
    $cachePath = Join-Path $env:LOCALAPPDATA 'VoxShield\pip-cache'
    $env:CAPI_VOZ_CACHE_DIR = Join-Path $env:LOCALAPPDATA 'VoxShield\cache'
    $env:VOXSHIELD_CACHE_DIR = $env:CAPI_VOZ_CACHE_DIR # compatibilidade com versões anteriores
}
New-Item -ItemType Directory -Force -Path $cachePath | Out-Null
$env:PIP_CACHE_DIR = $cachePath

$portablePython = Join-Path $workspace 'work\python311\python.exe'
if (Test-Path $portablePython) {
    $python = (Resolve-Path $portablePython).Path
} elseif (Test-Path '.venv\Scripts\python.exe') {
    $python = (Resolve-Path '.venv\Scripts\python.exe').Path
} else {
    py -3.11 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Instale Python 3.11 para executar o Capi Voz.' }
    $python = (Resolve-Path '.venv\Scripts\python.exe').Path
}

& $python -c 'import fastapi, uvicorn, whisper, soundfile, scipy, multipart, numpy, torch'
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Preparando os componentes do Capi Voz na primeira execução...'
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Não foi possível instalar os componentes. Confira sua conexão e tente novamente.' }
}

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    throw 'FFmpeg não foi encontrado. Instale o FFmpeg e adicione-o ao PATH.'
}

$port = $null
foreach ($candidate in 8765..8795) {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $candidate)
    try {
        $listener.Start()
        $port = $candidate
        break
    } catch {
        # Se a porta já estiver ocupada, tenta a próxima.
    } finally {
        $listener.Stop()
    }
}
if (-not $port) { throw 'Não encontrei uma porta livre para abrir o Capi Voz.' }

$url = "http://127.0.0.1:$port/"
$server = $null
try {
    $server = Start-Process -FilePath $python -ArgumentList @('-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', "$port") -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        if ($server.HasExited) { throw 'O servidor encerrou antes de ficar pronto.' }
        try {
            $null = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/health" -TimeoutSec 1
            $ready = $true
            break
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $ready) { throw 'O servidor demorou demais para iniciar.' }

    Write-Host ''
    Write-Host 'Capi Voz está aberto no navegador:' -ForegroundColor Green
    Write-Host $url -ForegroundColor Cyan
    Start-Process $url
    Write-Host ''
    Write-Host 'Deixe esta janela aberta enquanto usa o aplicativo.'
    [void](Read-Host 'Pressione Enter para fechar o Capi Voz')
} finally {
    if ($server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -Force
    }
}
