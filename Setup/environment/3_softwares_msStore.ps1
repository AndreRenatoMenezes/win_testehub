# ---------------------------------------------------------------- objective
# Script: Instalacao Automatizada (Admin)
# Apps: Windows Performance Toolkit (ADK / WPA), CrystalDiskMark,
#       CrystalDiskInfo e LibreOffice
# Integracao: Validacao HTTP, Retry Loop, Escopo Machine para WPT e Plano B
# --------------------------------------------------------------------------

$ErrorActionPreference = "Continue"

# Acrescenta uma pasta ao PATH da maquina pelo registro, preservando o valor
# NAO expandido (%SystemRoot%...) e o tipo REG_EXPAND_SZ.
function Add-PathMaquina {
    param(
        [string]$Pasta,
        [Microsoft.Win32.RegistryKey]$Raiz = [Microsoft.Win32.Registry]::LocalMachine,
        [string]$RegKey = "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    )
    $key = $Raiz.OpenSubKey($RegKey, $true)
    if ($null -eq $key) { throw "chave de ambiente nao encontrada: $($Raiz.Name)\$RegKey" }
    try {
        $atual = [string]$key.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $norm = $Pasta.TrimEnd('\')
        $existe = @($atual -split ';' | Where-Object { $_ -and ([Environment]::ExpandEnvironmentVariables($_)).TrimEnd('\') -ieq $norm }).Count -gt 0
        if ($existe) { return $false }
        $novo = if ($atual) { $atual.TrimEnd(';') + ";" + $Pasta } else { $Pasta }
        $key.SetValue("Path", $novo, [Microsoft.Win32.RegistryValueKind]::ExpandString)
        return $true
    } finally { $key.Close() }
}

function Add-SessionPathDir {
    param([string]$Pasta)
    if ([string]::IsNullOrWhiteSpace($Pasta) -or -not (Test-Path -LiteralPath $Pasta -PathType Container)) { return }
    $norm = $Pasta.TrimEnd('\')
    $existe = @($env:PATH -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ieq $norm }).Count -gt 0
    if (-not $existe) {
        $env:PATH = if ($env:PATH) { $env:PATH.TrimEnd(';') + ";" + $Pasta } else { $Pasta }
    }
}

# Localiza o Windows Performance Toolkit instalado no escopo da maquina (ADK).
function Get-WptInstallDir {
    param(
        [string[]]$MachineDirs = @(
            (Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\Windows Performance Toolkit"),
            (Join-Path $env:ProgramFiles "Windows Kits\10\Windows Performance Toolkit")
        )
    )
    foreach ($dir in $MachineDirs) {
        if ($dir -and (Test-Path -LiteralPath (Join-Path $dir "wpaexporter.exe") -PathType Leaf)) {
            return $dir
        }
    }
    return $null
}

function Update-SessionPath {
    param(
        [switch]$PersistMachinePath,
        [string[]]$MachineDirs = @(
            (Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\Windows Performance Toolkit"),
            (Join-Path $env:ProgramFiles "Windows Kits\10\Windows Performance Toolkit")
        )
    )
    $env:PATH = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
    Add-SessionPathDir (Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps")

    $wptDir = Get-WptInstallDir -MachineDirs $MachineDirs
    if ($wptDir) {
        if ($PersistMachinePath) {
            try {
                if (Add-PathMaquina -Pasta $wptDir) {
                    Write-Host "  PATH da maquina atualizado com $wptDir." -ForegroundColor DarkYellow
                }
            } catch {
                Write-Host "  aviso: nao foi possivel gravar $wptDir no PATH da maquina ($($_.Exception.Message))." -ForegroundColor DarkYellow
            }
        }
        Add-SessionPathDir $wptDir
    }
    return $wptDir
}

function Get-WpaExporterCommand {
    return (Get-Command wpaexporter.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1)
}

# Corpo do setup (fora de funcao para a CI poder extrair e testar as funcoes acima)
if ($MyInvocation.InvocationName -ne '.') {
    # 1. Verificacao de Administrador (Apenas se NAO estiver rodando pelo Hub)
    $isHub = -not [string]::IsNullOrWhiteSpace($env:HUB_TRACE_DIR)

    if (-not $isHub) {
        if (!([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole] "Administrator")) {
            Write-Host "Solicitando permissoes de administrador (Execucao Avulsa)..." -ForegroundColor Yellow
            Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`"" -Verb RunAs
            exit
        }
    }

    Write-Host "--- Iniciando Setup de Softwares ---" -ForegroundColor Green

    # 2. Verificar Conexao com a Internet (Metodo HTTP - Anti-Firewall)
    Write-Host "Verificando conexao com a internet... " -NoNewline
    try {
        $req = Invoke-WebRequest -Uri "http://www.msftconnecttest.com/connecttest.txt" -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        if ($req.Content -match "Microsoft Connect Test") {
            Write-Host "OK!" -ForegroundColor Green
        } else {
            throw "Conteudo da resposta inesperado."
        }
    } catch {
        Write-Host "FALHA!" -ForegroundColor Red
        Write-Error "Erro: Sem conexao com a internet ou bloqueio de rede detectado."
        exit 1
    }

    # 3. Verificar se o Winget esta instalado
    if (!(Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Error "Erro: Winget nao encontrado. Atualize o 'Instalador de Aplicativos' na Microsoft Store."
        exit 1
    }

    # 4. Windows Performance Toolkit / WPA (wpr.exe + wpaexporter.exe)
    #    Via 1: ADK com --override instalando SOMENTE OptionId.WindowsPerformanceToolkit
    #           (escopo maquina: sobrevive a troca de usuario/AD, ~120 MB e evita o erro
    #           0x80070057 das flags padrao do winget no adksetup.exe).
    #    Via 2 (plano B): Windows Performance Analyzer da Microsoft Store (9N0W1B2BXGNZ,
    #           escopo usuario) caso o ADK falhe.
    Write-Host "`n[Processando]: Windows Performance Toolkit / WPA (wpaexporter)" -ForegroundColor Cyan
    Write-Host "Verificando o status de instalacao... " -NoNewline

    $wptFalhou = $false
    $wptDir = Update-SessionPath -PersistMachinePath
    $wpaCmd = Get-WpaExporterCommand

    if ($wptDir) {
        Write-Host "Ja Instalado (escopo maquina: $wptDir)!" -ForegroundColor Yellow
    } elseif ($wpaCmd) {
        Write-Host "Ja Instalado (escopo usuario: $($wpaCmd.Source))!" -ForegroundColor Yellow
    } else {
        Write-Host "Nao encontrado. Instalando Windows Performance Toolkit (escopo maquina)..." -ForegroundColor Magenta

        for ($tentativa = 1; $tentativa -le 2 -and -not (Get-WpaExporterCommand); $tentativa++) {
            if ($tentativa -gt 1) {
                Write-Host "  -> Tentativa $tentativa de 2 (ADK WPT)..." -ForegroundColor DarkYellow
                Start-Sleep -Seconds 3
            }
            winget install --id Microsoft.WindowsADK --exact --override "/quiet /norestart /ceip off /features OptionId.WindowsPerformanceToolkit" --disable-interactivity --accept-package-agreements --accept-source-agreements
            $null = Update-SessionPath -PersistMachinePath
        }

        if (Get-WpaExporterCommand) {
            Write-Host "OK: Windows Performance Toolkit instalado (escopo maquina)." -ForegroundColor Green
        } else {
            Write-Host "  ADK nao instalou o wpaexporter (codigo $LASTEXITCODE); tentando Windows Performance Analyzer via Microsoft Store (9N0W1B2BXGNZ)..." -ForegroundColor Yellow
            winget install --id 9N0W1B2BXGNZ --source msstore --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
            $null = Update-SessionPath -PersistMachinePath

            if (Get-WpaExporterCommand) {
                Write-Host "OK: Windows Performance Analyzer instalado via Microsoft Store (escopo usuario; ao trocar de usuario no Windows, rode este setup novamente)." -ForegroundColor Green
            } else {
                Write-Host "[FALHA] wpaexporter.exe nao encontrado apos ADK e Microsoft Store (codigo $LASTEXITCODE)." -ForegroundColor Red
                $wptFalhou = $true
            }
        }
    }

    # 5. Demais pacotes
    $apps = @(
        "CrystalDewWorld.CrystalDiskMark",
        "CrystalDewWorld.CrystalDiskInfo",
        "TheDocumentFoundation.LibreOffice"
    )
    $okWingetCodes = @(0, 3010, -1978335189)

    foreach ($app in $apps) {
        Write-Host "`n[Processando]: $app" -ForegroundColor Cyan
        Write-Host "Verificando o status de instalacao... " -NoNewline

        $listOutput = winget list --id $app --exact --disable-interactivity --accept-source-agreements 2>&1

        if ($listOutput -match [regex]::Escape($app)) {
            Write-Host "Ja Instalado!" -ForegroundColor Yellow
            Write-Host "-> Pulando download/instalacao de $app." -ForegroundColor DarkGray
        } else {
            Write-Host "Nao encontrado. Iniciando download e instalacao..." -ForegroundColor Magenta

            $maxTentativas = 3
            $tentativaAtual = 0
            $instaladoSucesso = $false

            while ($tentativaAtual -lt $maxTentativas -and -not $instaladoSucesso) {
                $tentativaAtual++

                if ($tentativaAtual -gt 1) {
                    Write-Host "  -> Tentativa $tentativaAtual de $maxTentativas..." -ForegroundColor DarkYellow
                    Start-Sleep -Seconds 3
                }

                winget install --id $app --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements

                if ($okWingetCodes -contains $LASTEXITCODE) {
                    $instaladoSucesso = $true
                }
            }

            if ($instaladoSucesso) {
                Write-Host "OK: $app instalado com sucesso." -ForegroundColor Green
            } else {
                Write-Warning "Nota: Falha na instalacao de $app apos $maxTentativas tentativas. (Ultimo Codigo: $LASTEXITCODE)"
            }
        }
    }

    if ($wptFalhou) {
        Write-Host "`n--- Operacao concluida com FALHA (wpaexporter.exe ausente) ---" -ForegroundColor Red
        exit 1
    }

    Write-Host "`n--- Operacao Concluida ---" -ForegroundColor Green
    exit 0
}
