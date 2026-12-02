# =============================================================================
#  Teste de regressao: Setup 10 (descoberta do Podman, PATH da maquina e plano B)
#
#  Garante que 10_preparar_podman.ps1:
#    - localiza podman.exe em Program Files\Podman, RedHat\Podman e perfil do usuario;
#    - grava o PATH da maquina preservando REG_EXPAND_SZ sem duplicar;
#    - valida SHA256 (shasums / digest) e assinatura Authenticode antes de rodar
#      o MSI oficial (plano B com ALLUSERS=1).
#  Sem rede: usa arquivos temporarios e mocks das chamadas HTTP/msiexec.
#  Executado pelo CI no Windows PowerShell 5.1.
# =============================================================================
param([string]$SetupPath = (Join-Path $PSScriptRoot "..\..\Setup\environment\10_preparar_podman.ps1"))
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$setup = (Resolve-Path -LiteralPath $SetupPath).Path
$ast = [System.Management.Automation.Language.Parser]::ParseFile($setup, [ref]$null, [ref]$null)
foreach ($as in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -like '$Assinante*' }, $false)) {
    . ([scriptblock]::Create($as.Extent.Text))
}
foreach ($nome in "Add-PathMaquina", "Add-SessionPathDir", "Get-PodmanInstallDir", "Test-ArquivoAssinado",
                "Test-ArquivoSha256", "Get-Sha256DoManifesto", "New-PastaDownload", "Save-Download",
                "Get-PodmanLatestMsiAsset", "Install-PodmanMsiDireto") {
    $fn = $ast.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $nome
    }, $true) | Select-Object -First 1
    if (-not $fn) { throw "Funcao $nome nao encontrada em $setup" }
    . ([scriptblock]::Create($fn.Extent.Text))
}

$script:falhas = 0
function Assert-Condition {
    param([bool]$Condition, [string]$Description)
    if ($Condition) {
        Write-Host "  OK      $Description" -ForegroundColor Green
    } else {
        Write-Host "  FALHOU  $Description" -ForegroundColor Red
        $script:falhas++
    }
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("setup10test " + [guid]::NewGuid().ToString('N') + " [x]")
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
try {
    Write-Host "`n  Descoberta de instalacao do Podman" -ForegroundColor Cyan
    $mPodman = Join-Path $tmp "PF\Podman"
    $mRedHat = Join-Path $tmp "PF\RedHat\Podman"
    $uPodman = Join-Path $tmp "User\Programs\Podman"
    New-Item -ItemType Directory -Path $mPodman, $mRedHat, $uPodman -Force | Out-Null

    $rVazio = Get-PodmanInstallDir -MachineDirs @($mPodman, $mRedHat) -UserDirs @($uPodman)
    Assert-Condition ($null -eq $rVazio) "pastas vazias (sem podman.exe) -> null"

    Set-Content -LiteralPath (Join-Path $uPodman "podman.exe") -Value "u"
    $rUser = Get-PodmanInstallDir -MachineDirs @($mPodman, $mRedHat) -UserDirs @($uPodman)
    Assert-Condition ($null -ne $rUser -and $rUser.Dir -eq $uPodman -and $rUser.Scope -eq "User") "somente no usuario -> Scope=User"

    Set-Content -LiteralPath (Join-Path $mRedHat "podman.exe") -Value "rh"
    $rRh = Get-PodmanInstallDir -MachineDirs @($mPodman, $mRedHat) -UserDirs @($uPodman)
    Assert-Condition ($null -ne $rRh -and $rRh.Dir -eq $mRedHat -and $rRh.Scope -eq "Machine") "RedHat\Podman tem prioridade sobre pasta de usuario"

    Set-Content -LiteralPath (Join-Path $mPodman "podman.exe") -Value "pm"
    $rPm = Get-PodmanInstallDir -MachineDirs @($mPodman, $mRedHat) -UserDirs @($uPodman)
    Assert-Condition ($null -ne $rPm -and $rPm.Dir -eq $mPodman -and $rPm.Scope -eq "Machine") "Program Files\Podman tem prioridade sobre legado RedHat\Podman"

    Write-Host "`n  PATH da maquina (REG_EXPAND_SZ preservado)" -ForegroundColor Cyan
    $hk = [Microsoft.Win32.Registry]::CurrentUser
    $sub = "Software\WinTestHubSetup10Test_$([guid]::NewGuid().ToString('N'))"
    $k = $hk.CreateSubKey($sub)
    $k.SetValue("Path", "%SystemRoot%\system32;C:\Tools\", [Microsoft.Win32.RegistryValueKind]::ExpandString); $k.Close()
    try {
        $p1 = Add-PathMaquina -Pasta "C:\Program Files\Podman" -Raiz $hk -RegKey $sub
        $p2 = Add-PathMaquina -Pasta "C:\Program Files\Podman\" -Raiz $hk -RegKey $sub
        $k = $hk.OpenSubKey($sub)
        $raw  = $k.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $kind = $k.GetValueKind("Path"); $k.Close()
        Assert-Condition ($p1 -and -not $p2) "acrescenta uma vez sem duplicar barra final"
        Assert-Condition ($raw -eq "%SystemRoot%\system32;C:\Tools\;C:\Program Files\Podman") "valor NAO expandido preservado (%SystemRoot%)"
        Assert-Condition ($kind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) "tipo REG_EXPAND_SZ preservado"
    } finally { $hk.DeleteSubKeyTree($sub, $false) }

    Write-Host "`n  Manifesto shasums" -ForegroundColor Cyan
    $hAmd = "a" * 64
    $hArm = "b" * 64
    $manifesto = "$hAmd  podman-installer-windows-amd64.msi`n$hArm *./podman-installer-windows-arm64.msi`n"
    Assert-Condition ((Get-Sha256DoManifesto -Conteudo $manifesto -NomeArquivo "podman-installer-windows-amd64.msi") -eq $hAmd) "extrai hash de linha padrao (dois espacos)"
    Assert-Condition ((Get-Sha256DoManifesto -Conteudo $manifesto -NomeArquivo "podman-installer-windows-arm64.msi") -eq $hArm) "extrai hash de linha com asterisco e prefixo ./"
    Assert-Condition ($null -eq (Get-Sha256DoManifesto -Conteudo $manifesto -NomeArquivo "inexistente.msi")) "arquivo ausente -> null"

    Write-Host "`n  Assinante esperado do Podman" -ForegroundColor Cyan
    Assert-Condition ('CN="Red Hat, LLC", OU=Podman, O="Red Hat, LLC", L=Raleigh, S=North Carolina, C=US' -match $AssinantePodman) "Subject real da Red Hat, LLC casa"
    Assert-Condition ('CN="Red Hat, Inc.", O="Red Hat, Inc.", C=US' -match $AssinantePodman) "Subject Red Hat, Inc. casa"
    Assert-Condition ('CN=Podman, O=The Linux Foundation, C=US' -match $AssinantePodman) "Subject The Linux Foundation casa"
    Assert-Condition (-not ('CN=Evil, O="Red Hat, LLC Fake", C=US' -match $AssinantePodman)) "Subject falsificado nao casa"

    Write-Host "`n  Install-PodmanMsiDireto (verificacao offline)" -ForegroundColor Cyan
    $msiBytes = [byte[]](77, 90, 0, 0, 1, 2, 3)
    $tmpHashFile = Join-Path $tmp "fake.msi"
    [System.IO.File]::WriteAllBytes($tmpHashFile, $msiBytes)
    $realHash = (Get-FileHash -LiteralPath $tmpHashFile -Algorithm SHA256).Hash

    # Caso 1: SHA256 diferente -> recusado antes do msiexec
    function Invoke-RestMethod { param($Uri, $Headers, [switch]$UseBasicParsing, $ErrorAction)
        [PSCustomObject]@{
            tag_name = "v5.9.9"
            assets = @(
                [PSCustomObject]@{ name = "podman-installer-windows-amd64.msi"; browser_download_url = "https://example.invalid/podman.msi" },
                [PSCustomObject]@{ name = "podman-installer-windows-arm64.msi"; browser_download_url = "https://example.invalid/podman-arm64.msi" },
                [PSCustomObject]@{ name = "shasums"; browser_download_url = "https://example.invalid/shasums" }
            )
        }
    }
    function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing, $ErrorAction)
        if ($OutFile) {
            [System.IO.File]::WriteAllBytes($OutFile, $msiBytes)
            return
        }
        $errado = ("0" * 63) + "1"
        return [PSCustomObject]@{ Content = "$errado  podman-installer-windows-amd64.msi`n$errado  podman-installer-windows-arm64.msi`n" }
    }
    $script:executou = $false
    function Start-Process { $script:executou = $true; throw "nao deveria executar msiexec" }
    $r1 = Install-PodmanMsiDireto 6>$null
    Assert-Condition ($r1 -eq "assinatura" -and -not $script:executou) "SHA256 divergente -> 'assinatura', msiexec nao executa"

    # Caso 2: SHA256 bate, mas arquivo sem assinatura Authenticode -> recusado
    function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing, $ErrorAction)
        if ($OutFile) {
            [System.IO.File]::WriteAllBytes($OutFile, $msiBytes)
            return
        }
        return [PSCustomObject]@{ Content = "$realHash  podman-installer-windows-amd64.msi`n$realHash  podman-installer-windows-arm64.msi`n" }
    }
    $script:executou = $false
    $r2 = Install-PodmanMsiDireto 6>$null
    Assert-Condition ($r2 -eq "assinatura" -and -not $script:executou) "SHA256 ok mas sem assinatura valida -> 'assinatura', msiexec nao executa"

    # Caso 3: sem rede -> $null, nada executa
    function Invoke-RestMethod { throw "sem rede (teste)" }
    $script:executou = $false
    $r3 = Install-PodmanMsiDireto 6>$null
    Assert-Condition ($null -eq $r3 -and -not $script:executou) "sem rede -> null, msiexec nao executa"
}
finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ""
if ($script:falhas -gt 0) {
    Write-Host "  $($script:falhas) verificacao(oes) falharam." -ForegroundColor Red
    exit 1
}
Write-Host "  Todas as verificacoes passaram." -ForegroundColor Green
exit 0
