<#
.SYNOPSIS
SestavÃ­ SpeechScope pro Windows: GUI (PyInstaller), prostÅ™edÃ­ knihovny,
instalÃ¡tor (Inno Setup) a kouÅ™ovÃ½ test.

.DESCRIPTION
VÃ½sledek: dist\SpeechScope\ (spustitelnÃ¡ sloÅ¾ka) a dist\SpeechScope-Setup-<verze>.exe.
Modely se nebalÃ­, GUI je pÅ™i prvnÃ­m spuÅ¡tÄ›nÃ­ nabÃ­dne ke staÅ¾enÃ­.

Kroky (kaÅ¾dÃ½ jde pÅ™eskoÄit pÅ™epÃ­naÄem):
  1. GUI          uv run --group build pyinstaller packaging\speechscope-app.spec
  2. knihovna     samostatnÃ½ Python (uv python install) + wheel knihovny
                  s extras whisper, nlp, onnx; torch jen CPU
  3. instalÃ¡tor   ISCC packaging\speechscope.iss (kdyÅ¾ je Inno Setup)
  4. kouÅ™ovÃ½ test SpeechScope.exe --fake --smoke a speechscope doctor --json

.PARAMETER LibraryRepo
Cesta k repozitÃ¡Å™i knihovny SpeechScope (vÃ½chozÃ­ ..\SpeechScope\SpeechScope vedle tohoto repa).

.PARAMETER Edition
team (výchozí) nebo free. Free jde do dist\free\SpeechScope\, v knihovně zůstanou jen
moduly feature edice Free (packaging\free_modules.py) a aplikace dostane edition.txt.

.PARAMETER Native
Přeloží knihovnu do nativních modulů (.pyd) a zdrojáky z instalace smaže
(packaging\native_build.py; potřebuje Visual Studio Build Tools). U Free zapnuto samo.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Edition free
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -SkipLib -SkipInstaller
#>
param(
    [string]$LibraryRepo = "",
    [string]$PythonVersion = "3.11",
    [ValidateSet("team", "free")][string]$Edition = "team",
    [switch]$Native,
    [switch]$SkipGui,
    [switch]$SkipLib,
    [switch]$SkipInstaller,
    [switch]$SkipSmoke
)

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Free = $Edition -eq "free"
if ($Free) { $Native = $true }
$DistRoot = if ($Free) { Join-Path $Root "dist\free" } else { Join-Path $Root "dist" }
$Dist = Join-Path $DistRoot "SpeechScope"
$Lib = Join-Path $Dist "speechscope-lib"
if (-not $LibraryRepo) { $LibraryRepo = Join-Path (Split-Path $Root -Parent) "SpeechScope\SpeechScope" }

function Step($text) { Write-Host "`n=== $text" -ForegroundColor Cyan }
function Use-Compiler {
    # Prostředí Visual Studio Build Tools do tohoto procesu (pro packaging\native_build.py).
    # -all: instalace označená jako neúplná se jinak nehlásí (a setuptools ji nenajde sám)
    if ($env:DISTUTILS_USE_SDK -eq "1") { return }
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (-not (Test-Path $vswhere)) { throw "Visual Studio Build Tools nejsou nainstalované ($vswhere)" }
    $vcvars = & $vswhere -all -prerelease -products * -property installationPath |
        ForEach-Object { Join-Path $_ "VC\Auxiliary\Build\vcvars64.bat" } |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $vcvars) { throw "nenašel jsem vcvars64.bat (Visual Studio Build Tools s C++)" }
    cmd /c "`"$vcvars`" >nul 2>&1 && set" | ForEach-Object {
        if ($_ -match "^([^=]+)=(.*)$") { Set-Item -Path "env:$($Matches[1])" -Value $Matches[2] }
    }
    $env:DISTUTILS_USE_SDK = "1"
    $env:MSSdk = "1"
}
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what skonÄilo kÃ³dem $LASTEXITCODE" } }

Push-Location $Root
try {
    # --- 1. GUI --------------------------------------------------------------
    if (-not $SkipGui) {
        Step "GUI pÅ™es PyInstaller"
        if (Test-Path $Dist) { Remove-Item -Recurse -Force $Dist }
        # --extra dev, jinak `uv sync` z venv odstranÃ­ ruff a pytest
        uv sync --extra dev --group build; Check "uv sync"
        $env:SPEECHSCOPE_BUILD_EDITION = $Edition
        $env:SPEECHSCOPE_BUILD_NATIVE = ""
        if ($Native) {
            # GUI nativně: kopie zdrojáků se přeloží do .pyd, spec je dá do balíku místo bajtkódu
            Step "Nativní překlad GUI"
            $nativeGui = Join-Path $Root "build\native-gui"
            if (Test-Path $nativeGui) { Remove-Item -Recurse -Force $nativeGui }
            New-Item -ItemType Directory -Force $nativeGui | Out-Null
            Copy-Item (Join-Path $Root "src\speechscope_app") $nativeGui -Recurse
            Get-ChildItem $nativeGui -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
            if ($Free) { Remove-Item -Recurse -Force (Join-Path $nativeGui "speechscope_app\fake") }
            # YAML (dimenze, ulohy, nazvy, prahy, protokoly) do modulu _packed, at nejsou na disku
            $env:PYTHONUTF8 = "1"
            uv run --no-project --python $PythonVersion python "packaging\pack_assets.py" `
                (Join-Path $nativeGui "speechscope_app")
            Check "pack_assets"
            Use-Compiler
            $env:PYTHONUTF8 = "1"
            uv run --no-project --python $PythonVersion --with cython --with setuptools `
                python "packaging\native_build.py" $nativeGui speechscope_app
            Check "native_build (GUI)"
            $env:SPEECHSCOPE_BUILD_NATIVE = $nativeGui
        }
        uv run --group build pyinstaller "packaging\speechscope-app.spec" --noconfirm `
            --distpath $DistRoot --workpath "build\pyinstaller"
        Check "pyinstaller"
    }
    # edice instalace: čte ji backend/edition.py (Free nejde odemknout přepínačem)
    if (Test-Path $Dist) {
        Set-Content -Path (Join-Path $Dist "edition.txt") -Value $Edition -Encoding ascii
    }

    # --- 2. prostÅ™edÃ­ knihovny -----------------------------------------------
    if (-not $SkipLib) {
        Step "ProstÅ™edÃ­ knihovny z $LibraryRepo"
        if (-not (Test-Path (Join-Path $LibraryRepo "pyproject.toml"))) {
            throw "RepozitÃ¡Å™ knihovny nenalezen: $LibraryRepo (parametr -LibraryRepo)"
        }
        $wheelDir = Join-Path $Root "build\lib-wheel"
        if (Test-Path $wheelDir) { Remove-Item -Recurse -Force $wheelDir }
        Push-Location $LibraryRepo
        try { uv build --wheel --out-dir $wheelDir; Check "uv build" } finally { Pop-Location }
        $wheel = Get-ChildItem (Join-Path $wheelDir "speechscope-*.whl") | Select-Object -First 1
        if ($null -eq $wheel) { throw "wheel knihovny nevznikl" }

        # samostatnÃ½ Python (python-build-standalone je pÅ™enositelnÃ½), bez venv:
        # venv by ukazoval na Python build stroje, kterÃ½ u kliniky nenÃ­
        $pyRoot = Join-Path $Root "build\python"
        if (Test-Path $pyRoot) { Remove-Item -Recurse -Force $pyRoot }
        # --no-bin: nezakládat spouštěč v ~\.local\bin (build stroj ho nepotřebuje)
        uv python install $PythonVersion --install-dir $pyRoot --no-bin; Check "uv python install"
        # vedle skuteÄnÃ© sloÅ¾ky vznikÃ¡ i junction bez patch verze; ten nechceme
        $pyDir = Get-ChildItem $pyRoot -Directory |
            Where-Object { -not $_.LinkType -and (Test-Path (Join-Path $_.FullName "python.exe")) } |
            Select-Object -First 1
        if ($null -eq $pyDir) { throw "ve $pyRoot nenÃ­ sloÅ¾ka s python.exe" }
        if (Test-Path $Lib) { Remove-Item -Recurse -Force $Lib }
        New-Item -ItemType Directory -Force (Split-Path $Lib -Parent) | Out-Null
        Move-Item $pyDir.FullName $Lib
        $python = Join-Path $Lib "python.exe"
        if (-not (Test-Path $python)) { throw "po pÅ™esunu chybÃ­ $python" }
        # uv oznaÄuje svÃ© Pythony jako "externally managed" (PEP 668) a pak do
        # nich odmÃ­tÃ¡ instalovat; tahle kopie uÅ¾ uv nepatÅ™Ã­, znaÄka pryÄ
        Remove-Item (Join-Path $Lib "Lib\EXTERNALLY-MANAGED") -ErrorAction SilentlyContinue

        uv pip install --python $python `
            --override (Join-Path $Root "packaging\overrides.txt") `
            --extra-index-url "https://download.pytorch.org/whl/cpu" `
            --index-strategy unsafe-best-match `
            "$($wheel.FullName)[whisper,nlp,onnx]"
        Check "uv pip install"
        # uklidit, co u kliniky nikdo nepotÅ™ebuje
        Get-ChildItem $Lib -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
        Get-ChildItem $Lib -Recurse -Directory -Filter "tests" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        # Předpřeložený Python (1. 11. 2026): bez .pyc si knihovna při prvním spuštění
        # u kliniky překládala tisíce souborů a první kontrola prostředí trvala dlouho.
        # unchecked-hash: .pyc platí bez ohledu na čas souborů po instalaci.
        $site = Join-Path $Lib "Lib\site-packages"
        $env:PYTHONUTF8 = "1"
        if ($Free) {
            Step "Edice Free: jen povolené feature"
            $listJson = Join-Path $Root "build\lib-list.json"
            # přes cmd: PowerShell 5.1 by výstup překódoval a přidal BOM
            cmd /c "`"$python`" -m speechscope.cli list --json > `"$listJson`""; Check "list --json"
            $drop = @(uv run python "packaging\free_modules.py" $listJson); Check "free_modules"
            foreach ($module in $drop) {
                $file = Join-Path $site (($module -replace "\.", "\") + ".py")
                if (-not (Test-Path $file)) { throw "modul $module nemá soubor $file" }
                Remove-Item $file
            }
            Write-Host "vynecháno modulů feature: $($drop.Count)"
        }
        if ($Native) {
            Step "Nativní překlad knihovny"
            Use-Compiler
            uv run --no-project --python $PythonVersion --with cython --with setuptools `
                python "packaging\native_build.py" $site
            Check "native_build"
            if (Get-ChildItem (Join-Path $site "speechscope") -Recurse -Filter "*.py") {
                throw "v instalaci zůstaly zdrojáky knihovny"
            }
        }
        # spouštěč: přeloženou knihovnu `python -m speechscope.cli` nespustí
        Set-Content -Path (Join-Path $Lib "speechscope_cli.py") -Encoding ascii `
            -Value "from speechscope.cli import run`r`n`r`nrun()"
        & $python -m compileall -q -j 0 --invalidation-mode unchecked-hash (Join-Path $Lib "Lib")
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "compileall: některé soubory balíčků nejdou přeložit (nevadí, přeloží se za běhu)"
        }
        & $python (Join-Path $Lib "speechscope_cli.py") version; Check "speechscope version"
        if ($Free) {
            $listJson = Join-Path $Root "build\lib-list.json"
            $want = @(uv run python "packaging\free_modules.py" --keep $listJson)
            $after = Join-Path $Root "build\lib-list-free.json"
            cmd /c "`"$python`" `"$(Join-Path $Lib "speechscope_cli.py")`" list --json > `"$after`""
            Check "list --json (Free)"
            $have = @((Get-Content $after -Raw -Encoding UTF8 | ConvertFrom-Json) | ForEach-Object { $_.name } | Sort-Object)
            if (Compare-Object $want $have) { throw "knihovna Free nabízí jiné feature, než má: $($have -join ', ')" }
            Write-Host "knihovna Free nabízí feature: $($have.Count)"
        }
    }

    # --- 3. instalÃ¡tor --------------------------------------------------------
    if (-not $SkipInstaller) {
        Step "InstalÃ¡tor (Inno Setup)"
        $iscc = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        ) | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($null -eq $iscc) {
            Write-Warning "Inno Setup 6 nenÃ­ nainstalovanÃ½ (https://jrsoftware.org/isdl.php), instalÃ¡tor pÅ™eskoÄen. dist\SpeechScope\ jde spustit i bez nÄ›j."
        } else {
            $defs = @("/DSourceDir=$Dist")
            if ($Free) { $defs += "/DEdition=Free" }
            & $iscc @defs "packaging\speechscope.iss"; Check "ISCC"
        }
    }

    # --- 4. kouÅ™ovÃ½ test ------------------------------------------------------
    if (-not $SkipSmoke) {
        Step "KouÅ™ovÃ½ test"
        # S ÄasovÃ½m limitem: GUI, kterÃ© se neukonÄÃ­ (nebo se mnoÅ¾Ã­), musÃ­
        # test shodit, ne zablokovat. PÅ™eÅ¾ivÅ¡Ã­ procesy se ukonÄÃ­.
        $exe = Join-Path $Dist "SpeechScope.exe"
        # Free falešnou knihovnu neobsahuje: okno se otevře proti zabalené knihovně
        $smokeArgs = if ($Free) { @("--smoke") } else { @("--fake", "--smoke") }
        $proc = Start-Process -FilePath $exe -ArgumentList $smokeArgs -PassThru
        if (-not $proc.WaitForExit(60000)) {
            Get-Process SpeechScope -ErrorAction SilentlyContinue | Stop-Process -Force
            throw "SpeechScope.exe --fake --smoke se do 60 s neukonÄilo"
        }
        $stray = @(Get-Process SpeechScope -ErrorAction SilentlyContinue)
        if ($stray.Count -gt 0) {
            $stray | Stop-Process -Force
            throw "po kouÅ™ovÃ©m testu zÅ¯stalo $($stray.Count) procesÅ¯ SpeechScope.exe"
        }
        if ($proc.ExitCode -ne 0) { throw "SpeechScope.exe --fake --smoke skonÄilo kÃ³dem $($proc.ExitCode)" }
        if ($Free) { Write-Host "GUI naběhlo proti zabalené knihovně a skončilo." } else { Write-Host "GUI s falešnou knihovnou naběhlo a skončilo." }
        $python = Join-Path $Lib "python.exe"
        if (Test-Path $python) {
            $env:PYTHONUTF8 = "1"
            & $python (Join-Path $Lib "speechscope_cli.py") doctor --json | Out-Null
            if ($LASTEXITCODE -notin 0, 1) { throw "doctor skonÄil kÃ³dem $LASTEXITCODE" }
            Write-Host "ZabalenÃ¡ knihovna odpovÃ­dÃ¡ (doctor kÃ³d $LASTEXITCODE; 1 = chybÃ­ modely, to je v poÅ™Ã¡dku)."
        } else {
            Write-Warning "ZabalenÃ¡ knihovna chybÃ­ (SkipLib), test doctor pÅ™eskoÄen."
        }
    }

    Step "Hotovo: $Dist"
} finally {
    Pop-Location
}
