param([switch]$Preview)
$ErrorActionPreference = 'Stop'
$taskModRoot = Join-Path $PSScriptRoot 'dfy'
if (-not (Test-Path -LiteralPath (Join-Path $taskModRoot 'descriptor.mod'))) { throw '请完整解压后运行安装器，旁边需要有dfy文件夹。' }
$taskDocuments = [Environment]::GetFolderPath('MyDocuments')
$taskMods = Join-Path $taskDocuments 'Paradox Interactive\Hearts of Iron IV\mod'
$taskTarget = Join-Path $taskMods 'dfy.mod'
$taskNormalized = $taskModRoot.Replace('\','/')
$taskDescriptor = [IO.File]::ReadAllText((Join-Path $taskModRoot 'descriptor.mod'),[Text.Encoding]::UTF8).Trim()
# 本地入口必须与工坊入口区分；同名且共享remote_file_id会导致游戏忽略已启用的工坊版。
$taskNameMatch = [regex]::Match($taskDescriptor, '(?m)^\s*name\s*=\s*"([^"\r\n]+)"\s*$')
if (-not $taskNameMatch.Success) { throw '模组描述缺少名称，未更新启动器入口。' }
$taskLocalName = $taskNameMatch.Groups[1].Value + '（本地版）'
$taskLocalDescriptor = [regex]::Replace($taskDescriptor, '(?m)^\s*name\s*=\s*"[^"\r\n]+"\s*$', ('name="' + $taskLocalName + '"'))
$taskLocalDescriptor = [regex]::Replace($taskLocalDescriptor, '(?m)^[ \t]*remote_file_id\s*=\s*[^\r\n]+\r?\n?', '')
$taskContent = $taskLocalDescriptor.Trim() + "`npath=`"$taskNormalized`"`n"
Write-Host "模组内容：$taskModRoot"
Write-Host "启动器入口：$taskTarget"
Write-Host "本地名称：$taskLocalName"
if ($Preview) { Write-Host '仅预览，未写入。'; return }
if (-not (Test-Path -LiteralPath $taskMods)) { New-Item -ItemType Directory -Path $taskMods | Out-Null }
if (Test-Path -LiteralPath $taskTarget) {
    $taskOld = [IO.File]::ReadAllText($taskTarget,[Text.Encoding]::UTF8)
    if ($taskOld -notmatch '(?m)^\s*name\s*=\s*"(?:大肥鱼|大肥鱼也要玩钢4)(?:（本地版）)?"\s*$') { throw '同名入口不属于大肥鱼，已保留，请先检查dfy.mod。' }
    $taskBackup = $taskTarget + '.before-' + (Get-Date -Format 'yyyyMMdd-HHmmss-ffff') + '.bak'
    Copy-Item -LiteralPath $taskTarget -Destination $taskBackup
    Write-Host "旧入口备份：$taskBackup"
}
[IO.File]::WriteAllText($taskTarget,$taskContent,[Text.UTF8Encoding]::new($false))
Write-Host '安装完成。在启动器播放集中启用“大肥鱼也要玩钢4（本地版）”，使用新开局验收。'
Write-Host '本地版与工坊版只启用其中一份；本安装器不会更改工坊条目或工坊文件。'
