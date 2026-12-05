[CmdletBinding()]
param(
    [switch]$RunTests,
    # Create (or reuse) .venv in this checkout and install into it instead of the interpreter on PATH.
    [switch]$Venv
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

function Get-PythonExecutable {
    # Resolve the real interpreter path so every later step uses the same one.
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    $command = if ($launcher) { $launcher } else { Get-Command python -ErrorAction SilentlyContinue }
    if (-not $command) { throw 'Python was not found. Install Python 3.10 or newer first.' }
    $path = & $command.Source -c 'import sys; print(sys.executable)'
    if ($LASTEXITCODE -ne 0 -or -not $path) { throw 'Could not determine the Python interpreter.' }
    return ($path | Select-Object -First 1).Trim()
}

$probeCode = @'
import json, sys, sysconfig
from importlib.metadata import PackageNotFoundError, distribution

def info(name):
    try:
        dist = distribution(name)
    except PackageNotFoundError:
        return None
    direct = dist.read_text('direct_url.json')
    url = None
    if direct:
        try:
            payload = json.loads(direct)
            if payload.get('dir_info', {}).get('editable'):
                url = payload.get('url')
        except ValueError:
            pass
    return {'version': dist.version, 'editable_url': url}

print(json.dumps({'executable': sys.executable, 'scripts': sysconfig.get_path('scripts'),
                  'forge': info('forge-workbench'), 'legacy': info('ai-workbench')}))
'@

Push-Location $root
try {
    $python = Get-PythonExecutable
    if ($Venv) {
        $venvPython = Join-Path $root '.venv\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $venvPython)) {
            Write-Host "Creating virtual environment: $(Join-Path $root '.venv')"
            & $python -m venv (Join-Path $root '.venv')
            if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed' }
        }
        $python = $venvPython
    }

    & $python -m pip install -e .
    if ($LASTEXITCODE -ne 0) { throw 'Python installation failed' }

    $probe = ($probeCode | & $python - ) | ConvertFrom-Json
    Write-Host "Interpreter used: $($probe.executable)"
    Write-Host "Scripts directory: $($probe.scripts)"
    $onPath = @($env:PATH -split ';' | Where-Object { $_ }) |
        Where-Object { $_.TrimEnd('\') -ieq $probe.scripts.TrimEnd('\') }
    if (-not $onPath) {
        Write-Warning "The scripts directory is not on PATH; run forge-workbench as '$($probe.scripts)\forge-workbench.exe' or add it to PATH."
    }
    if ($probe.legacy) {
        Write-Warning ("The legacy 'ai-workbench' distribution ($($probe.legacy.version)) is still installed in this interpreter. " +
            "Remove it with: `"$($probe.executable)`" -m pip uninstall ai-workbench")
    }
    if ($probe.forge -and $probe.forge.editable_url) {
        $installed = [Uri]::new($probe.forge.editable_url).LocalPath.TrimEnd('\')
        if ($installed -ine $root.TrimEnd('\')) {
            Write-Warning "forge-workbench is installed in editable mode from a different checkout: $installed (this checkout: $root)"
        }
    } elseif ($probe.forge) {
        Write-Warning 'forge-workbench is not installed in editable mode from this checkout.'
    }

    if ($RunTests) {
        & $python -m unittest discover -s tests -v
        if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
    }
    if ($Venv) {
        Write-Host "Forge Workbench installed. Activate the environment with: $(Join-Path $root '.venv\Scripts\Activate.ps1')"
    } else {
        Write-Host 'Forge Workbench installed. Open a new shell, then run: forge-workbench doctor'
    }
} finally { Pop-Location }
