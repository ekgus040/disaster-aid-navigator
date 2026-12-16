# 재난지원 내비게이터 — 노트북 로컬 시연 서버 (실제 CLOVA 키 사용)
$ErrorActionPreference = "Continue"
Set-Location -LiteralPath $PSScriptRoot
$log = Join-Path $PSScriptRoot "_local_run_log.txt"
function L($m) { "$m" | Out-File $log -Append -Encoding utf8 }
"[$(Get-Date)] start in $PSScriptRoot" | Out-File $log -Encoding utf8
$cands = New-Object System.Collections.ArrayList
function Add($p) { if ($p -and ($p -notlike "*WindowsApps*") -and (Test-Path -LiteralPath $p) -and -not $cands.Contains($p)) { [void]$cands.Add($p) } }
foreach ($c in @("python", "python3")) { Get-Command $c -All -ErrorAction SilentlyContinue | ForEach-Object { Add $_.Source } }
# py 런처가 아는 설치본
try { & py -0p 2>$null | ForEach-Object { if ($_ -match "([A-Za-z]:\\.*python\.exe)") { Add $Matches[1] } } } catch {}
foreach ($p in @("$env:USERPROFILE\anaconda3\python.exe", "$env:USERPROFILE\miniconda3\python.exe", "$env:LOCALAPPDATA\anaconda3\python.exe", "$env:ProgramData\anaconda3\python.exe", "$env:ProgramData\miniconda3\python.exe", "$env:USERPROFILE\w8venv\Scripts\python.exe")) { Add $p }
Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "C:\Python3*\python.exe", "C:\Program Files\Python3*\python.exe", "$env:USERPROFILE\*\Scripts\python.exe", "$env:USERPROFILE\.conda\envs\*\python.exe", "$env:USERPROFILE\anaconda3\envs\*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { Add $_.FullName }
# venv 이면 원본(base) 파이썬도 후보에 추가
foreach ($c in @($cands)) { $b = & $c -c "import sys,os;print(os.path.join(sys.base_prefix,'python.exe'))" 2>$null; if ($LASTEXITCODE -eq 0) { Add "$b".Trim() } }
$ready = $null; $withPip = $null
foreach ($c in $cands) {
  $v = & $c --version 2>&1
  if ($LASTEXITCODE -ne 0 -or -not ("$v" -match "Python 3\.(1[0-9]|9)")) { L "skip: $c -> $v"; continue }
  & $c -c "import fastapi, uvicorn" 2>$null; $hasLib = ($LASTEXITCODE -eq 0)
  & $c -m pip --version 2>$null | Out-Null; $hasPip = ($LASTEXITCODE -eq 0)
  L "found: $c -> $v | fastapi+uvicorn=$hasLib pip=$hasPip"
  if ($hasLib -and -not $ready) { $ready = $c }
  if ($hasPip -and -not $withPip) { $withPip = $c }
}
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$py = $ready
if (-not $py -and (Test-Path -LiteralPath $venvPy)) {
  & $venvPy -c "import fastapi, uvicorn" 2>$null
  if ($LASTEXITCODE -eq 0) { $py = $venvPy; L "existing .venv ready" }
}
if (-not $py) {
  # 시스템 파이썬은 건드리지 않고 mvp\.venv 를 만들어 거기에 설치
  foreach ($c in (@($withPip) + $cands | Where-Object { $_ })) {
    if (-not (Test-Path -LiteralPath $venvPy)) { L "create .venv with: $c"; & $c -m venv (Join-Path $PSScriptRoot ".venv") 2>&1 | Out-File $log -Append -Encoding utf8 }
    if (Test-Path -LiteralPath $venvPy) { break }
  }
  if (Test-Path -LiteralPath $venvPy) {
    & $venvPy -m pip --version 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { & $venvPy -m ensurepip --upgrade 2>&1 | Out-File $log -Append -Encoding utf8 }
    Write-Host "처음 한 번만 필요한 라이브러리를 설치합니다(1~2분)..."
    & $venvPy -m pip install -q -r requirements.txt 2>&1 | Out-File $log -Append -Encoding utf8
    L "venv pip exit: $LASTEXITCODE"
    & $venvPy -c "import fastapi, uvicorn" 2>$null
    if ($LASTEXITCODE -eq 0) { $py = $venvPy }
  }
}
if (-not $py) { L "NO USABLE PYTHON"; Write-Host "fastapi/uvicorn 을 설치할 수 있는 파이썬을 찾지 못했습니다. _local_run_log.txt 를 확인하세요."; Read-Host "Enter"; exit 1 }
L "using: $py"
$env:ADMIN_TOKEN = "localdemo"
Write-Host "시연 서버를 켭니다: http://localhost:8000  (이 창을 닫으면 꺼집니다)"
L "[$(Get-Date)] uvicorn start"
& $py -m uvicorn app.server:app --port 8000 2>&1 | Tee-Object -FilePath (Join-Path $PSScriptRoot "_local_server_log.txt")
Read-Host "Enter"
