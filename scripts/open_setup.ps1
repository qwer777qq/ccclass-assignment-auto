# 설정값 입력 창을 따로 연다. 비밀번호와 키는 그 창에 사람이 직접 입력한다.
$Root = Split-Path -Parent $PSScriptRoot
Start-Process -FilePath "cmd.exe" -ArgumentList "/k .\lms.cmd setup" -WorkingDirectory $Root
Write-Output "OPENED: 설정값 입력 창을 열었습니다."
