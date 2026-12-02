# =============================================================================
# Setup: Podman e WSL2 para o modulo 10 (containers)
#
# 1. Confere a virtualizacao (BIOS/hipervisor).
# 2. Ativa o WSL2 se faltar (pode exigir reinicio: o script avisa e sai FAIL;
#    reinicie e rode de novo).
# 3. Instala o Podman CLI no escopo da maquina (C:\Program Files\Podman) e
#    garante a pasta no PATH da maquina (contorna o bug do MSI do Podman que
#    grava o PATH apenas no usuario instalador - containers/podman#29160).
#    Via 1: winget (--scope machine). Via 2 (plano B): MSI oficial do release
#    do GitHub (containers/podman) verificado por SHA256 + Authenticode,
#    instalado com ALLUSERS=1.
# 4. Cria a podman machine rootful (se nao existir) e liga.
# 5. Confere com "podman info" e "podman compose version".
# Idempotente: com tudo pronto, sai PASS sem alterar nada.
# Roda elevado (o hub roda como administrador).
# =============================================================================

$ErrorActionPreference = "Continue"
$ProgressPreference    = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

# Assinante esperado do MSI oficial do Podman (Red Hat atualmente; CNCF/LF caso mude)
$AssinantePodman = '(^|, )O="?(Red Hat, LLC|Red Hat, Inc\.|The Linux Foundation|Cloud Native Computing Foundation)"?(,|$)'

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

# Localiza o diretorio onde podman.exe esta instalado (prioriza escopo machine).
function Get-PodmanInstallDir {
    param(
        [string[]]$MachineDirs = @(
            (Join-Path $env:ProgramFiles "Podman"),
            (Join-Path $env:ProgramFiles "RedHat\Podman")
        ),
        [string[]]$UserDirs = @(
            (Join-Path $env:LOCALAPPDATA "Programs\Podman")
        )
    )
    foreach ($dir in $MachineDirs) {
        if ($dir -and (Test-Path -LiteralPath (Join-Path $dir "podman.exe") -PathType Leaf)) {
            return [pscustomobject]@{ Dir = $dir; Scope = "Machine" }
        }
    }
    foreach ($dir in $UserDirs) {
        if ($dir -and (Test-Path -LiteralPath (Join-Path $dir "podman.exe") -PathType Leaf)) {
            return [pscustomobject]@{ Dir = $dir; Scope = "User" }
        }
    }
    return $null
}

function Update-SessionPath {
    param(
        [switch]$PersistMachinePath,
        [string[]]$MachineDirs = @(
            (Join-Path $env:ProgramFiles "Podman"),
            (Join-Path $env:ProgramFiles "RedHat\Podman")
        ),
        [string[]]$UserDirs = @(
            (Join-Path $env:LOCALAPPDATA "Programs\Podman")
        )
    )
    $env:PATH = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
    Add-SessionPathDir (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links")

    $encontrado = Get-PodmanInstallDir -MachineDirs $MachineDirs -UserDirs $UserDirs
    if ($encontrado) {
        if ($PersistMachinePath -and $encontrado.Scope -eq "Machine") {
            try {
                if (Add-PathMaquina -Pasta $encontrado.Dir) {
                    Write-Host "  PATH da maquina atualizado com $($encontrado.Dir)." -ForegroundColor DarkYellow
                }
            } catch {
                Write-Host "  aviso: nao foi possivel gravar $($encontrado.Dir) no PATH da maquina ($($_.Exception.Message))." -ForegroundColor DarkYellow
            }
        }
        Add-SessionPathDir $encontrado.Dir
    }
    return $encontrado
}

function Test-PodmanCommand {
    return [bool](Get-Command podman -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Test-WingetUsable {
    $w = Get-Command winget -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $w) { return $false }
    try {
        $null = & $w.Source --version 2>&1
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

# ---- Verificacao do download (plano B: MSI oficial do GitHub) ----------------

function Test-ArquivoAssinado {
    param([string]$Path, [string]$SubjectPattern)
    try { $sig = Get-AuthenticodeSignature -LiteralPath $Path } catch { return $false }
    if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate) { return $false }
    return ($sig.SignerCertificate.Subject -match $SubjectPattern)
}

function Test-ArquivoSha256 {
    param([string]$Path, [string]$Esperado)
    if ([string]::IsNullOrWhiteSpace($Esperado)) { return $false }
    $hash = ($Esperado.Trim() -split '\s+')[0]
    if ($hash -notmatch '^[0-9a-fA-F]{64}$') { return $false }
    $atual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    return ($atual -ieq $hash)
}

# Extrai o SHA256 de um arquivo especifico dentro de um manifesto "shasums"
# (linhas no formato "<hash>  <arquivo>" ou "<hash> *<arquivo>").
function Get-Sha256DoManifesto {
    param([string]$Conteudo, [string]$NomeArquivo)
    if ([string]::IsNullOrWhiteSpace($Conteudo) -or [string]::IsNullOrWhiteSpace($NomeArquivo)) { return $null }
    foreach ($linha in ($Conteudo -split "`r?`n")) {
        if ($linha -match '^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$') {
            $arq = ($Matches[2].Trim() -split '[/\\]')[-1]
            if ($arq -ieq $NomeArquivo) { return $Matches[1] }
        }
    }
    return $null
}

function New-PastaDownload {
    $nome = "wintesthub-setup10-" + [guid]::NewGuid().ToString('N')
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if ($admin) {
        $dir = Join-Path $env:ProgramData $nome
        New-Item -ItemType Directory -Path $dir -Force -ErrorAction Stop | Out-Null
        $acl = New-Object System.Security.AccessControl.DirectorySecurity
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($sid in "S-1-5-32-544", "S-1-5-18") {   # Administradores, SYSTEM
            $id = New-Object System.Security.Principal.SecurityIdentifier($sid)
            $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($id, "FullControl", "ContainerInherit,ObjectInherit", "None", "Allow")))
        }
        Set-Acl -LiteralPath $dir -AclObject $acl -ErrorAction Stop
        return $dir
    }
    $dir = Join-Path ([IO.Path]::GetTempPath()) $nome
    New-Item -ItemType Directory -Path $dir -Force -ErrorAction Stop | Out-Null
    return $dir
}

function Save-Download {
    param([string]$Url, [string]$FileName)
    $dir = New-PastaDownload
    $file = Join-Path $dir $FileName
    Write-Host "  baixando $Url" -ForegroundColor DarkGray
    Invoke-WebRequest -Uri $Url -OutFile $file -UseBasicParsing -ErrorAction Stop
    return $file
}

function Get-PodmanLatestMsiAsset {
    $arch = if ($env:PROCESSOR_ARCHITECTURE -ieq "ARM64") { "arm64" } else { "amd64" }
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/containers/podman/releases/latest" -Headers @{ "User-Agent" = "WinTestHub-Setup" } -UseBasicParsing -ErrorAction Stop
    $padrao = "^podman-installer-windows-$arch\.msi$"
    $asset = @($rel.assets | Where-Object { $_.name -match $padrao }) | Select-Object -First 1
    if (-not $asset) { throw "asset '$padrao' nao encontrado no release $($rel.tag_name) de containers/podman" }
    $shasums = @($rel.assets | Where-Object { $_.name -match '^(shasums|sha256sums(\.txt)?)$' }) | Select-Object -First 1
    $digest = $null
    if ($asset.PSObject.Properties['digest'] -and "$($asset.digest)" -match '^sha256:([0-9a-fA-F]{64})$') {
        $digest = $Matches[1]
    }
    return [pscustomobject]@{
        Tag        = $rel.tag_name
        Name       = $asset.name
        Url        = $asset.browser_download_url
        ShasumsUrl = $(if ($shasums) { $shasums.browser_download_url } else { $null })
        Digest     = $digest
    }
}

# Instala o MSI oficial do Podman no escopo da maquina (ALLUSERS=1).
# Devolve o codigo de saida do msiexec, "assinatura" se a verificacao recusar,
# ou $null se nao chegou a executar (sem rede / erro no download).
function Install-PodmanMsiDireto {
    $file = $null
    try {
        $a = Get-PodmanLatestMsiAsset
        $esperado = $a.Digest
        if ($a.ShasumsUrl) {
            $textoSha = (Invoke-WebRequest -Uri $a.ShasumsUrl -UseBasicParsing -ErrorAction Stop).Content
            if ($textoSha -is [byte[]]) { $textoSha = [Text.Encoding]::ASCII.GetString($textoSha) }
            $hashManifesto = Get-Sha256DoManifesto -Conteudo $textoSha -NomeArquivo $a.Name
            if ($hashManifesto) { $esperado = $hashManifesto }
        }
        if (-not $esperado) { throw "release $($a.Tag) do Podman sem SHA256 publicado para $($a.Name)" }

        $file = Save-Download -Url $a.Url -FileName $a.Name
        if (-not (Test-ArquivoSha256 -Path $file -Esperado $esperado)) {
            Write-Host "  RECUSADO: SHA256 diferente do publicado ($($a.Name))" -ForegroundColor Red
            return "assinatura"
        }
        if (-not (Test-ArquivoAssinado -Path $file -SubjectPattern $AssinantePodman)) {
            Write-Host "  RECUSADO: assinatura Authenticode invalida ($($a.Name))" -ForegroundColor Red
            return "assinatura"
        }

        Write-Host "  instalando $($a.Name) (escopo machine, ALLUSERS=1)..." -ForegroundColor Magenta
        $code = (Start-Process -FilePath "msiexec.exe" -ArgumentList '/i', "`"$file`"", 'ALLUSERS=1', '/qn', '/norestart' -Wait -PassThru).ExitCode
        $dirMachine = Get-PodmanInstallDir -UserDirs @()
        if (-not $dirMachine -and ($code -eq 0 -or $code -eq 3010)) {
            # Se o MSI ja constava no registro mas os binarios sumiram, forca o reparo
            Write-Host "  reparando instalacao machine do MSI..." -ForegroundColor DarkYellow
            $code = (Start-Process -FilePath "msiexec.exe" -ArgumentList '/fa', "`"$file`"", 'ALLUSERS=1', '/qn', '/norestart' -Wait -PassThru).ExitCode
        }
        return $code
    } catch {
        Write-Host "  ERRO no instalador oficial do Podman: $($_.Exception.Message)" -ForegroundColor Red
        return $null
    } finally {
        if ($file) { Remove-Item -LiteralPath (Split-Path $file -Parent) -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Exit-Falha {
    param([string]$Mensagem)
    Write-Host "`n[FALHA] $Mensagem" -ForegroundColor Red
    exit 1
}

# Corpo do setup (fora de funcao para a CI poder extrair e testar as funcoes acima)
if ($MyInvocation.InvocationName -ne '.') {
    Write-Host "--- Podman + WSL2 (modulo 10) ---" -ForegroundColor Green
    $null = Update-SessionPath -PersistMachinePath

    # 1. Virtualizacao ------------------------------------------------------------
    Write-Host "`n[1/5] Virtualizacao... " -NoNewline
    $cs = Get-CimInstance Win32_ComputerSystem
    $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
    if ($cs.HypervisorPresent -or $cpu.VirtualizationFirmwareEnabled) {
        Write-Host "OK" -ForegroundColor Green
    } else {
        Write-Host "DESLIGADA" -ForegroundColor Red
        Exit-Falha "Habilite a virtualizacao (Intel VT-x / AMD-V) na BIOS/UEFI e rode este script de novo."
    }

    # 2. WSL2 ---------------------------------------------------------------------
    Write-Host "[2/5] WSL2... " -NoNewline
    # O "podman machine init" (provedor WSL) exige os DOIS recursos opcionais: o
    # VirtualMachinePlatform e o legado Microsoft-Windows-Subsystem-Linux. Se faltar
    # algum, o proprio Podman o ativa e REINICIA o Windows sem aviso. Por isso o
    # script ativa os dois aqui, sem reiniciar, e sai pedindo o reinicio.
    $recursos = @("VirtualMachinePlatform", "Microsoft-Windows-Subsystem-Linux")
    $pendentes = @()
    foreach ($r in $recursos) {
        $estadoRecurso = "$((Get-WindowsOptionalFeature -Online -FeatureName $r -ErrorAction SilentlyContinue).State)"
        if ($estadoRecurso -eq "EnablePending") {
            $pendentes += $r
        } elseif ($estadoRecurso -ne "Enabled") {
            Write-Host "ativando $r ($estadoRecurso)... " -ForegroundColor Magenta -NoNewline
            $res = Enable-WindowsOptionalFeature -Online -FeatureName $r -All -NoRestart -ErrorAction SilentlyContinue
            if (-not $res) { Exit-Falha "nao foi possivel ativar o recurso $r." }
            if ($res.RestartNeeded) { $pendentes += $r }
        }
    }
    if ($pendentes.Count -gt 0) {
        Exit-Falha "Recursos ativados aguardando reinicio ($($pendentes -join ', ')). REINICIE o Windows e rode este script de novo."
    }
    wsl.exe --version *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "instalando o pacote do WSL... " -ForegroundColor Magenta -NoNewline
        wsl.exe --install --no-distribution
        if ($LASTEXITCODE -ne 0) { Exit-Falha "wsl --install falhou (codigo $LASTEXITCODE). Confira a rede e rode de novo." }
        wsl.exe --version *> $null
        if ($LASTEXITCODE -ne 0) { Exit-Falha "WSL instalado mas sem responder. Reinicie e rode de novo." }
    }
    Write-Host "OK" -ForegroundColor Green

    # 3. Podman CLI ---------------------------------------------------------------
    Write-Host "[3/5] Podman CLI... " -NoNewline
    if (-not (Test-PodmanCommand)) {
        Write-Host "instalando Podman.CLI..." -ForegroundColor Magenta
        $useWinget = Test-WingetUsable
        $codigoWinget = $null
        $codigoMsi = $null

        if ($useWinget) {
            winget install --id Podman.CLI --exact --scope machine --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
            $codigoWinget = $LASTEXITCODE
            $null = Update-SessionPath -PersistMachinePath
        } else {
            Write-Host "  winget indisponivel nesta conta; usando o MSI oficial do Podman." -ForegroundColor Yellow
        }

        if (-not (Test-PodmanCommand)) {
            if ($useWinget) {
                Write-Host "  winget (--scope machine) nao deixou o podman disponivel (codigo $codigoWinget); usando o MSI oficial com ALLUSERS=1." -ForegroundColor DarkYellow
            }
            $codigoMsi = Install-PodmanMsiDireto
            $null = Update-SessionPath -PersistMachinePath
        }

        # Ultimo recurso caso o download direto do GitHub falhe, mas winget funcione
        # e nao tenha acusado "ja instalado" (-1978335189)
        if (-not (Test-PodmanCommand) -and $useWinget -and $codigoWinget -ne -1978335189) {
            Write-Host "  MSI oficial indisponivel (codigo $codigoMsi); tentando winget no escopo padrao do pacote." -ForegroundColor DarkYellow
            winget install --id Podman.CLI --exact --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
            $codigoWinget = $LASTEXITCODE
            $null = Update-SessionPath -PersistMachinePath
        }

        if (-not (Test-PodmanCommand)) {
            Exit-Falha "podman nao encontrado apos a instalacao (winget: $codigoWinget; MSI oficial: $codigoMsi)."
        }
    }
    Write-Host ((podman --version) -join ' ') -ForegroundColor Green

    # 4. podman machine -----------------------------------------------------------
    Write-Host "[4/5] podman machine... " -NoNewline
    $maquinas = @(podman machine list --format "{{.Name}}" 2>$null | Where-Object { $_ })
    if ($maquinas.Count -eq 0) {
        Write-Host "criando (rootful)..." -ForegroundColor Magenta
        # Processo oculto separado (como o start abaixo): o init provisiona a distro pelo wsl.exe,
        # que pode deixar wslhost/wslrelay vivos herdando o pipe do hub.
        $procInit = Start-Process -FilePath (Get-Command podman).Source -ArgumentList "machine", "init", "--rootful" -WindowStyle Hidden -PassThru
        $procInit.WaitForExit()
        if ($procInit.ExitCode -ne 0) { Exit-Falha "podman machine init falhou (codigo $($procInit.ExitCode)). Rode 'podman machine init --rootful' a mao para ver o erro." }
    }
    $rootful = (podman machine inspect --format "{{.Rootful}}" 2>$null | Select-Object -First 1)
    if ("$rootful" -ne "true") {
        Write-Host "passando a machine existente para rootful..." -ForegroundColor Magenta
        podman machine stop *> $null
        podman machine set --rootful
        if ($LASTEXITCODE -ne 0) { Exit-Falha "podman machine set --rootful falhou (codigo $LASTEXITCODE)." }
    }
    $estado = (podman machine inspect --format "{{.State}}" 2>$null | Select-Object -First 1)
    if ($estado -ne "running") {
        Write-Host "ligando..." -ForegroundColor Magenta
        # Processo separado e oculto: o "machine start" deixa wslrelay/wslhost vivos, e se eles
        # herdassem a saida capturada pelo hub (pipe), o hub esperaria para sempre. WaitForExit
        # espera so o podman, nao os processos que ele deixa rodando.
        $podmanExe = (Get-Command podman).Source
        $proc = Start-Process -FilePath $podmanExe -ArgumentList "machine", "start" -WindowStyle Hidden -PassThru
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { Exit-Falha "podman machine start falhou (codigo $($proc.ExitCode)). Rode 'podman machine start' a mao para ver o erro." }
    }
    Write-Host "OK (rodando)" -ForegroundColor Green

    # 5. Verificacao --------------------------------------------------------------
    Write-Host "[5/5] Verificacao..."
    $info = podman info --format "{{.Host.MemTotal}} {{.Host.CPUs}}" 2>$null
    if ($LASTEXITCODE -ne 0) { Exit-Falha "podman info falhou: a VM nao responde." }
    $partes = "$info" -split ' '
    Write-Host ("  VM: {0:N1} GiB, {1} CPUs" -f ([double]$partes[0] / 1GB), $partes[1]) -ForegroundColor Green
    $env:PODMAN_COMPOSE_WARNING_LOGS = "false"   # sem o aviso ">>>> Executing external compose provider"
    podman compose version *> $null
    if ($LASTEXITCODE -ne 0) {
        Exit-Falha "'podman compose' sem provider: rode o setup 7_install_devtools_dev.ps1 (docker-compose)."
    }
    Write-Host "  podman compose: OK" -ForegroundColor Green

    Write-Host "`nPodman pronto para o modulo 10." -ForegroundColor Green
    exit 0
}
