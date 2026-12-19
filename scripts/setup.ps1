# 새 PC 설치: 전용 파이썬 환경(.venv)을 만들고 필요한 패키지를 넣는다. 여러 번 실행해도 된다.
# 사용: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
$Check = "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    $Found = $null
    foreach ($Name in @("python", "py")) {
        $Exe = Get-Command $Name -ErrorAction SilentlyContinue
        if ($Exe) {
            & $Exe.Source -c $Check
            if ($LASTEXITCODE -eq 0) { $Found = $Exe.Source; break }
        }
    }
    if (-not $Found) {
        Write-Output "NEED_PYTHON: Python 3.11 이상이 없습니다. winget install -e --id Python.Python.3.13 후 새 터미널에서 다시 실행하세요."
        exit 2
    }
    & $Found -m venv .venv
    if ($LASTEXITCODE -ne 0) { Write-Output "FAILED: 파이썬 환경 만들기 실패"; exit 1 }
}

& $VenvPython -m pip install --disable-pip-version-check -q -e ".[dev]"
if ($LASTEXITCODE -ne 0) { Write-Output "FAILED: 패키지 설치 실패"; exit 1 }
& $VenvPython -m pytest -q
if ($LASTEXITCODE -ne 0) { Write-Output "FAILED: 자동 테스트 실패"; exit 1 }
Write-Output "INSTALLED: 설치 완료. 다음은 설정값 입력(scripts\open_setup.ps1)입니다."
