<#
PreToolUse hook for Edit, Write and NotebookEdit.

The AI team is one plugin: the folder team.json names, in this repository and
as ~/.claude/skills/<that name>. This hook refuses a write
- under the plugin's skills or agents folder, unless the file belongs to a
  skill or agent type named in team.json;
- anywhere else under ~/.claude/skills or ~/.claude/agents;
- under a skills or agents folder in this repository's root, where the team
  was before it was a plugin.
A git worktree of this repository under .claude/worktrees is judged like the
repository itself, by the team.json of its own branch.
Writes anywhere else are not this hook's concern and pass through.
#>
$ErrorActionPreference = 'Stop'

function Deny([string]$Reason) {
    $json = @{
        hookSpecificOutput = @{
            hookEventName            = 'PreToolUse'
            permissionDecision       = 'deny'
            permissionDecisionReason = $Reason
        }
    } | ConvertTo-Json -Compress -Depth 3
    # Letters beyond ASCII go out as \u escapes. The console's code page would turn some of them, such as a
    # curly quote in the path, into one that breaks the JSON, and a refusal that cannot be read refuses nothing.
    [regex]::Replace($json, '[^\x00-\x7f]', { param($found) '\u{0:x4}' -f [int][char]$found.Value })
    exit 0
}

try {
    # Claude Code writes UTF-8. [Console]::In would read it in the console's code page, and a path with a
    # letter beyond ASCII would then lie nowhere this hook looks.
    $utf8 = New-Object Text.UTF8Encoding $false
    $reader = New-Object IO.StreamReader([Console]::OpenStandardInput(), $utf8)
    $call = $reader.ReadToEnd() | ConvertFrom-Json
    # Written without `??` and without the two-argument GetFullPath, which only
    # PowerShell 7 has: the Windows PowerShell 5.1 that comes with Windows runs this too.
    $target = $call.tool_input.file_path
    if (-not $target) { $target = $call.tool_input.notebook_path }
    if (-not $target) { exit 0 }
    $base = $call.cwd
    if (-not $base) { $base = (Get-Location).Path }
    $path = [IO.Path]::GetFullPath([IO.Path]::Combine($base, $target))

    $repo = Split-Path (Split-Path $PSScriptRoot)
    $live = Join-Path $HOME '.claude'
    $sep = [IO.Path]::DirectorySeparatorChar
    $anyCase = [StringComparison]::OrdinalIgnoreCase
    $kinds = 'skills', 'agents'

    # Where the path lies, and its parts below that place. Only three places concern this hook, and
    # team.json is read for no other: a write elsewhere passes even when team.json cannot be read.
    $place = $null
    $parts = @()
    $root = $repo
    foreach ($kind in $kinds) {
        $dir = (Join-Path $live $kind) + $sep
        if ($path.StartsWith($dir, $anyCase)) {
            $place = "live-$kind"
            $parts = @($path.Substring($dir.Length) -split '[\\/]')
        }
    }
    if ((-not $place) -and $path.StartsWith($repo + $sep, $anyCase)) {
        $parts = @($path.Substring($repo.Length + 1) -split '[\\/]')
        # A session that moved into a worktree still runs the main checkout's hook, so the path starts there.
        if (($parts.Count -gt 3) -and ($parts[0] -eq '.claude') -and ($parts[1] -eq 'worktrees')) {
            $root = Join-Path $repo ($parts[0..2] -join $sep)
            $parts = @($parts[3..($parts.Count - 1)])
        }
        if (($parts[0] -in $kinds) -or (($parts.Count -gt 1) -and ($parts[1] -in $kinds))) { $place = 'repo' }
    }
    if (-not $place) { exit 0 }

    $team = Get-Content -LiteralPath (Join-Path $root 'team.json') -Raw | ConvertFrom-Json
    if (-not $team.plugin) { throw 'team.json names no plugin.' }

    $inPlugin = ($place -in 'live-skills', 'repo') -and ($parts[0] -eq $team.plugin)
    # A folder named skills or agents one level down in the repository, outside the plugin: not the team's.
    if (($place -eq 'repo') -and (-not $inPlugin) -and ($parts[0] -notin $kinds)) { exit 0 }

    if ($inPlugin) {
        $inside = @()
        if ($parts.Count -gt 1) { $inside = @($parts[1..($parts.Count - 1)]) }
        if ($inside.Count -eq 0) { exit 0 }
        if ($inside[0] -eq 'skills') { $ok = ($inside.Count -gt 2) -and ($inside[1] -in $team.skills) }
        elseif ($inside[0] -eq 'agents') { $ok = ($inside.Count -eq 2) -and ($inside[1] -in $team.agents) }
        else { $ok = $true }
        if ($ok) { exit 0 }
    }
    Deny ("$path is not part of the AI team. The team is the plugin folder '$($team.plugin)', and only the " +
          "skills and agent types named in team.json may be written there. Adding one needs the user's " +
          "explicit request; see 'Adding a role' in README.md.")
} catch {
    Deny "The team-scope hook failed, so the write was refused: $_"
}
