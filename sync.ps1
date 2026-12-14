<#
Copies the AI team between this repository and Claude Code's own folders.

  ./sync.ps1 check        list the files that differ; changes nothing
  ./sync.ps1 save         Claude Code's folders -> this repository
  ./sync.ps1 install      this repository -> Claude Code's folders
  ./sync.ps1 retire-old   remove the team as it was installed before it was a plugin

The team is one plugin: the folder team.json names, here and as
~/.claude/skills/<that name>. Only the plugin's own two files and the skills
and agent types named in team.json are touched. Nothing else in ~/.claude
(other skills, credentials, transcripts) is read or copied, and the
__pycache__ folders that Python writes inside a skill are left out.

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
$Team = Get-Content (Join-Path $PSScriptRoot 'team.json') -Raw | ConvertFrom-Json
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
        if (-not (Test-Path (Join-Path $Root $file))) { $file }
    }
    foreach ($skill in $Skills) {
        if (-not (Test-Path (Join-Path $Root "skills/$skill/SKILL.md"))) { "skills/$skill" }
    }
    foreach ($agent in $Agents) {
        if (-not (Test-Path (Join-Path $Root "agents/$agent"))) { "agents/$agent" }
    }
}

# The team's files under a plugin folder, as relative paths like "skills/team-lead/SKILL.md".
# Python's __pycache__ folders are not team files, so check, save and install all skip them.
function Get-TeamFiles([string]$Root) {
    if (-not (Test-Path $Root)) { return @() }
    $full = (Resolve-Path $Root).Path.TrimEnd('\', '/')
    $files = @()
    foreach ($file in $PluginFiles) {
        if (Test-Path (Join-Path $full $file)) { $files += $file }
    }
    foreach ($skill in $Skills) {
        $dir = Join-Path $full "skills/$skill"
        if (Test-Path $dir) {
            $files += Get-ChildItem $dir -Recurse -File -Force |
                ForEach-Object { $_.FullName.Substring($full.Length + 1).Replace('\', '/') } |
                Where-Object { $_ -notmatch '/__pycache__/' }
        }
    }
    foreach ($agent in $Agents) {
        if (Test-Path (Join-Path $full "agents/$agent")) { $files += "agents/$agent" }
    }
    return $files
}

function Get-ContentHash([string]$Path) {
    if (Test-Path $Path) { return (Get-FileHash $Path -Algorithm SHA256).Hash }
    return $null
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
        Copy-Item (Join-Path $From $rel) $dest -Force
    }
    foreach ($rel in @(Get-TeamFiles $To)) {
        if ($rel -in $source) { continue }
        if ($RemoveExtra) {
            Remove-Item (Join-Path $To $rel) -Force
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
        if ((Test-Path $file) -and ((Get-Content $file -Raw) -match "(?m)^name:\s*$([regex]::Escape($skill))\s*$")) {
            "skills/$skill"
        }
    }
    foreach ($agent in $Agents) {
        if (Test-Path (Join-Path $Root "agents/$agent")) { "agents/$agent" }
    }
}

$Repo = Join-Path $PSScriptRoot $Plugin
$Live = Join-Path $ClaudeDir "skills/$Plugin"
$OldNote = "is the team as it was installed before it was a plugin: './sync.ps1 retire-old' removes it"

switch ($Mode) {
    'check' {
        $diff = @(Get-MissingEntries $Repo | ForEach-Object { "named in team.json, missing in the repository: $_" })
        $diff += @(Compare-Team $Repo $Live)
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
        Get-OldLayout $ClaudeDir | ForEach-Object { "$(Join-Path $ClaudeDir $_) $OldNote" }
    }
    'retire-old' {
        $missing = @(Get-MissingEntries $Live)
        if ($missing) {
            throw "$Live lacks $($missing -join ', '), so the plugin is not installed there. Run './sync.ps1 install' first. Nothing was removed."
        }
        $old = @(Get-OldLayout $ClaudeDir)
        foreach ($rel in $old) {
            Remove-Item (Join-Path $ClaudeDir $rel) -Recurse -Force
            "removed: $(Join-Path $ClaudeDir $rel)"
        }
        if (-not $old) { "Nothing of the old layout is left in $ClaudeDir." }
    }
}
