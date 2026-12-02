# =============================================================================
#  Teste de regressao: Setup 3 (descoberta do Windows Performance Toolkit e PATH)
#
#  Garante que 3_softwares_msStore.ps1:
#    - localiza wpaexporter.exe nas pastas machine do Windows Kits (x86 e x64);
#    - grava a pasta do WPT no PATH da maquina preservando REG_EXPAND_SZ;
#    - usa --override com OptionId.WindowsPerformanceToolkit para o ADK e tem
#      plano B automatico pela Microsoft Store (9N0W1B2BXGNZ).
#  Sem rede. Executado pelo CI no Windows PowerShell 5.1.
# =============================================================================
param([string]$SetupPath = (Join-Path $PSScriptRoot "..\..\Setup\environment\3_softwares_msStore.ps1"))
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$setup = (Resolve-Path -LiteralPath $SetupPath).Path
$ast = [System.Management.Automation.Language.Parser]::ParseFile($setup, [ref]$null, [ref]$null)
foreach ($nome in "Add-PathMaquina", "Add-SessionPathDir", "Get-WptInstallDir") {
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

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("setup3test " + [guid]::NewGuid().ToString('N') + " [x]")
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
try {
    Write-Host "`n  Descoberta do Windows Performance Toolkit (escopo maquina)" -ForegroundColor Cyan
    $wpt86 = Join-Path $tmp "PF86\Windows Kits\10\Windows Performance Toolkit"
    $wpt64 = Join-Path $tmp "PF64\Windows Kits\10\Windows Performance Toolkit"
    New-Item -ItemType Directory -Path $wpt86, $wpt64 -Force | Out-Null

    Assert-Condition ($null -eq (Get-WptInstallDir -MachineDirs @($wpt86, $wpt64))) "pastas sem wpaexporter.exe -> null"

    Set-Content -LiteralPath (Join-Path $wpt64 "wpaexporter.exe") -Value "x64"
    Assert-Condition ((Get-WptInstallDir -MachineDirs @($wpt86, $wpt64)) -eq $wpt64) "encontra WPT em Program Files (64 bits)"

    Set-Content -LiteralPath (Join-Path $wpt86 "wpaexporter.exe") -Value "x86"
    Assert-Condition ((Get-WptInstallDir -MachineDirs @($wpt86, $wpt64)) -eq $wpt86) "encontra WPT em Program Files (x86)"

    Write-Host "`n  PATH da maquina (REG_EXPAND_SZ preservado)" -ForegroundColor Cyan
    $hk = [Microsoft.Win32.Registry]::CurrentUser
    $sub = "Software\WinTestHubSetup3Test_$([guid]::NewGuid().ToString('N'))"
    $k = $hk.CreateSubKey($sub)
    $k.SetValue("Path", "%SystemRoot%\system32", [Microsoft.Win32.RegistryValueKind]::ExpandString); $k.Close()
    try {
        $p1 = Add-PathMaquina -Pasta "C:\Program Files (x86)\Windows Kits\10\Windows Performance Toolkit" -Raiz $hk -RegKey $sub
        $p2 = Add-PathMaquina -Pasta "C:\Program Files (x86)\Windows Kits\10\Windows Performance Toolkit\" -Raiz $hk -RegKey $sub
        $k = $hk.OpenSubKey($sub)
        $raw  = $k.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $kind = $k.GetValueKind("Path"); $k.Close()
        Assert-Condition ($p1 -and -not $p2) "acrescenta uma vez sem duplicar barra final"
        Assert-Condition ($raw -eq "%SystemRoot%\system32;C:\Program Files (x86)\Windows Kits\10\Windows Performance Toolkit") "valor NAO expandido preservado"
        Assert-Condition ($kind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) "tipo REG_EXPAND_SZ preservado"
    } finally { $hk.DeleteSubKeyTree($sub, $false) }

    Write-Host "`n  Contrato do instalador WPT/WPA no script" -ForegroundColor Cyan
    $texto = Get-Content -LiteralPath $setup -Raw
    Assert-Condition ($texto -match 'Microsoft\.WindowsADK' -and $texto -match 'OptionId\.WindowsPerformanceToolkit') "ADK instala apenas OptionId.WindowsPerformanceToolkit via --override"
    Assert-Condition ($texto -match '9N0W1B2BXGNZ' -and $texto -match '--source\s+msstore') "plano B automatico pela Microsoft Store (9N0W1B2BXGNZ)"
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
