<#
Copies the AI team between this repository and Claude Code's own folders.

  ./sync.ps1 check        list the files that differ; changes nothing
  ./sync.ps1 save         Claude Code's folders -> this repository
  ./sync.ps1 install      this repository -> Claude Code's folders
  ./sync.ps1 retire-old   remove the team as it was installed before it was a plugin

The team is one plugin: the folder team.json names, here and as
~/.claude/skills/<that name>. Only the plugin's own files ($PluginFiles below)
and the skills and agent types named in team.json are touched. Nothing else in ~/.claude
(other skills, credentials, transcripts) is read or copied, and the
__pycache__ folders that Python writes inside a skill are left out. A skill or
agent type of the plugin that team.json does not name, such as a role that was
removed, is named by check and install and left in place.

Before it was a plugin the team was ten folders in ~/.claude/skills and three
files in ~/.claude/agents. Left beside the plugin they give Claude Code every
skill twice, so check and install name them, and retire-old removes them.
#>
param(
    [Parameter(Mandatory)][ValidateSet('check', 'save', 'install', 'retire-old')][string]$Mode,
    [string]$ClaudeDir = (Join-Path $HOME '.claude')
)

$ErrorActionPreference = 'Stop'

# The team roster. The write guard in .claude/hooks/team-scope.ps1 reads the same file.
$Team = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'team.json') -Raw | ConvertFrom-Json
$Plugin = $Team.plugin
$Skills = @($Team.skills)
$Agents = @($Team.agents)

# A malformed roster stops the script: an empty name would make it walk every skill there is.
foreach ($name in @($Plugin) + $Skills + $Agents) {
    if ($name -isnot [string] -or $name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') {
        throw "team.json holds '$name', which is not the name of a plugin, a skill folder or an agent file. Nothing was done."
    }
}
if (-not $Skills -or -not $Agents) { throw 'team.json names no skills or no agent types. Nothing was done.' }
if ($Plugin -in $Skills) { throw "team.json gives the plugin the name of one of its skills, '$Plugin'. Nothing was done." }

# The plugin's own files, beside its skills and agent types. SKILL.md at the root is the short name
# of team-lead: installed as a folder of ~/.claude/skills, the plugin's name alone is a command.
$PluginFiles = '.claude-plugin/plugin.json', 'hooks/hooks.json', 'SKILL.md'

# The roster entries that have no file under a root.
function Get-MissingEntries([string]$Root) {
    foreach ($file in $PluginFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root $file))) { $file }
    }
    foreach ($skill in $Skills) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root "skills/$skill/SKILL.md"))) { "skills/$skill" }
    }
    foreach ($agent in $Agents) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root "agents/$agent"))) { "agents/$agent" }
    }
}

# The team's files under a plugin folder, as relative paths like "skills/team-lead/SKILL.md".
# Python's __pycache__ folders are not team files, so check, save and install all skip them.
function Get-TeamFiles([string]$Root) {
    if (-not (Test-Path -LiteralPath $Root)) { return @() }
    $full = (Resolve-Path -LiteralPath $Root).Path.TrimEnd('\', '/')
    $files = @()
    foreach ($file in $PluginFiles) {
        if (Test-Path -LiteralPath (Join-Path $full $file)) { $files += $file }
    }
    foreach ($skill in $Skills) {
        $dir = Join-Path $full "skills/$skill"
        if (Test-Path -LiteralPath $dir) {
            $files += Get-ChildItem -LiteralPath $dir -Recurse -File -Force |
                ForEach-Object { $_.FullName.Substring($full.Length + 1).Replace('\', '/') } |
                Where-Object { $_ -notmatch '/__pycache__/' }
        }
    }
    foreach ($agent in $Agents) {
        if (Test-Path -LiteralPath (Join-Path $full "agents/$agent")) { $files += "agents/$agent" }
    }
    return $files
}

# Skills and agent types under a root that Claude Code would load though team.json does not name them, such as
# a role that was removed.
function Get-StrangeEntries([string]$Root) {
    $dir = Join-Path $Root 'skills'
    if (Test-Path -LiteralPath $dir) {
        Get-ChildItem -LiteralPath $dir -Directory -Force |
            Where-Object { ($_.Name -notin $Skills) -and (Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md')) } |
            ForEach-Object { "skills/$($_.Name)" }
    }
    $dir = Join-Path $Root 'agents'
    if (Test-Path -LiteralPath $dir) {
        Get-ChildItem -LiteralPath $dir -File -Force |
            Where-Object { ($_.Name -notin $Agents) -and ($_.Extension -eq '.md') } |
            ForEach-Object { "agents/$($_.Name)" }
    }
}

# Not with Get-FileHash: Windows PowerShell does not find it when it was started from inside PowerShell 7.
function Get-ContentHash([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Path).ProviderPath)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return [System.BitConverter]::ToString($sha.ComputeHash($bytes)) } finally { $sha.Dispose() }
}

# One line for each file that is not the same in the repository and in Claude Code's folders.
function Compare-Team([string]$Repo, [string]$Live) {
    $all = @(Get-TeamFiles $Repo) + @(Get-TeamFiles $Live) | Sort-Object -Unique
    foreach ($rel in $all) {
        $inRepo = Get-ContentHash (Join-Path $Repo $rel)
        $inLive = Get-ContentHash (Join-Path $Live $rel)
        if ($inRepo -eq $inLive) { continue }
        if (-not $inRepo) { "only in ${Live}: $rel" }
        elseif (-not $inLive) { "only in the repository: $rel" }
        else { "differs: $rel" }
    }
}

# Copies the team's files from one root to the other. A file that exists only in
# the destination is removed when $RemoveExtra is set, and reported otherwise.
function Copy-Team([string]$From, [string]$To, [bool]$RemoveExtra) {
    $source = @(Get-TeamFiles $From)
    if (-not $source) { throw "No AI team files found in $From. Nothing was copied." }
    $missing = @(Get-MissingEntries $From)
    if ($missing) { throw "$From lacks $($missing -join ', '), named in team.json. Nothing was copied." }
    foreach ($rel in $source) {
        $dest = Join-Path $To $rel
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
        Copy-Item -LiteralPath (Join-Path $From $rel) -Destination $dest -Force
    }
    foreach ($rel in @(Get-TeamFiles $To)) {
        if ($rel -in $source) { continue }
        if ($RemoveExtra) {
            Remove-Item -LiteralPath (Join-Path $To $rel) -Force
            "removed, no longer in ${From}: $rel"
        } else {
            "left in place, not in the repository: $rel"
        }
    }
}

# What is left of the team as it was installed before it was a plugin: a skill folder of the
# team's in ~/.claude/skills, an agent file of the team's in ~/.claude/agents. A folder counts
# only if its SKILL.md gives it the team skill's name, so a skill of yours that happens to
# sit in a folder of that name is left alone.
function Get-OldLayout([string]$Root) {
    foreach ($skill in $Skills) {
        $file = Join-Path $Root "skills/$skill/SKILL.md"
        if ((Test-Path -LiteralPath $file) -and
            ((Get-Content -LiteralPath $file -Raw) -match "(?m)^name:\s*$([regex]::Escape($skill))\s*$")) {
            "skills/$skill"
        }
    }
    foreach ($agent in $Agents) {
        if (Test-Path -LiteralPath (Join-Path $Root "agents/$agent")) { "agents/$agent" }
    }
}

$Repo = Join-Path $PSScriptRoot $Plugin
$Live = Join-Path $ClaudeDir "skills/$Plugin"
$OldNote = "is the team as it was installed before it was a plugin: './sync.ps1 retire-old' removes it"
$StrangeNote = 'is not in team.json, but Claude Code loads it: delete it by hand, unless team.json should name it'

switch ($Mode) {
    'check' {
        $diff = @(Get-MissingEntries $Repo | ForEach-Object { "named in team.json, missing in the repository: $_" })
        $diff += @(Compare-Team $Repo $Live)
        $diff += @(Get-StrangeEntries $Repo | ForEach-Object {
            "in the repository, but not named in team.json, so install leaves it out: $_"
        })
        $diff += @(Get-StrangeEntries $Live | ForEach-Object { "$(Join-Path $Live $_) $StrangeNote" })
        $diff += @(Get-OldLayout $ClaudeDir | ForEach-Object { "$(Join-Path $ClaudeDir $_) $OldNote" })
        if ($diff) { $diff; exit 1 }
        "The repository and $Live match."
    }
    'save' {
        Copy-Team $Live $Repo $true
        "Saved from $Live. Review with 'git status', then commit and push."
    }
    'install' {
        Copy-Team $Repo $Live $false
        "Installed into $Live."
        Get-StrangeEntries $Live | ForEach-Object { "$(Join-Path $Live $_) $StrangeNote" }
        Get-OldLayout $ClaudeDir | ForEach-Object { "$(Join-Path $ClaudeDir $_) $OldNote" }
    }
    'retire-old' {
        $missing = @(Get-MissingEntries $Live)
        if ($missing) {
            throw "$Live lacks $($missing -join ', '), so the plugin is not installed there. Run './sync.ps1 install' first. Nothing was removed."
        }
        $old = @(Get-OldLayout $ClaudeDir)
        foreach ($rel in $old) {
            Remove-Item -LiteralPath (Join-Path $ClaudeDir $rel) -Recurse -Force
            "removed: $(Join-Path $ClaudeDir $rel)"
        }
        if (-not $old) { "Nothing of the old layout is left in $ClaudeDir." }
    }
}

# Without this, $LASTEXITCODE after a success would still be the last command's before it.
exit 0
