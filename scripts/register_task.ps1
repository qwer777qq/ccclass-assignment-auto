# 과제 자동검사를 Windows 작업 스케줄러에 등록한다.
# 사용: powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 [-Minutes 30] [-Remove]
# 자동 승인 여부는 .env.local 의 AUTO_APPROVE(기본 꺼짐)·MAX_APPROVALS_PER_RUN·LMS_MANAGER_ID 로 정한다.
param(
    [int]$Minutes = 30,
    [switch]$Remove
)
$TaskName = "ChallengeClassAutoReview"
$Root = Split-Path -Parent $PSScriptRoot

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "removed: $TaskName"
    exit 0
}

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { $Python = (Get-Command python).Source }
$Log = Join-Path $Root "data\run.log"
$Cmd = "/c cd /d `"$Root`" && set PYTHONIOENCODING=utf-8 && `"$Python`" -m lms_review run >> `"$Log`" 2>&1"
$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $Cmd -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
$Settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Write-Output "registered: $TaskName every $Minutes min -> $Log"
