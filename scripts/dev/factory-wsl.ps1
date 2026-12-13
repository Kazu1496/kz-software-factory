<#
Open Factory in an existing WSL2 distribution. Installs nothing.
Example: .\scripts\dev\factory-wsl.ps1 -RepoPath /home/me/src/kz-software-factory -Agent codex
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^/')]
    [string] $RepoPath,
    [ValidateSet('codex', 'claude')]
    [string] $Agent = 'codex',
    [string] $Distribution
)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw 'WSL2 is required. Follow docs/codex.md, then run this launcher again.'
}
$wslArgs = @()
if ($Distribution) { $wslArgs += @('--distribution', $Distribution) }
# Pass paths and arguments directly, never through a constructed shell command.
$wslArgs += @('--cd', $RepoPath, '--exec', $Agent)
& wsl.exe @wslArgs
if ($LASTEXITCODE -ne 0) {
    throw "WSL launch failed (exit $LASTEXITCODE). Check the distribution, Linux repo path and $Agent installation in WSL. See docs/codex.md."
}
