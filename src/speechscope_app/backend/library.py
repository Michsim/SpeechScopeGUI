"""Synchronní dotazy na knihovnu: verze, katalog feature, doctor, modely.

Každý dotaz je krátký podproces. Dlouhé běhy (`extract`, `segment`,
`transcribe`) tudy nejdou, ty řídí `runner.Runner`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import contract
from . import command, edition

#: Značka v prostředí každého podprocesu knihovny. Když ji GUI najde ve
#: vlastním prostředí, běží jako podproces sebe sama a musí hned skončit.
CHILD_ENV = "SPEECHSCOPE_APP_CHILD"


#: Dotazy puštěné napřed (`Library.prefetch`) podle celé příkazové řádky. Běží ve
#: vláknech souběžně; `Library.run` si výsledek vezme místo nového podprocesu.
_prefetched: dict[tuple[str, ...], Future[subprocess.CompletedProcess[str]]] = {}
_executor: ThreadPoolExecutor | None = None
#: Jak dlouho který dotaz puštěný napřed trval (klíč `lib_list`…), pro `startup.log`.
prefetch_seconds: dict[str, float] = {}


def _run_argv(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=subprocess_env(),
        creationflags=creation_flags(),
        timeout=timeout,
        check=False,
    )


def _timed_run(label: str, argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    start = time.perf_counter()
    try:
        return _run_argv(argv, timeout)
    finally:
        prefetch_seconds[label] = time.perf_counter() - start


def forget_prefetched() -> None:
    """Zahodí nevyzvednuté dotazy (testy; jiná knihovna v nastavení je stejně mine)."""
    _prefetched.clear()


class LibraryError(RuntimeError):
    """Knihovna skončila chybou nebo vrátila něco, čemu GUI nerozumí."""

    def __init__(self, message: str, *, returncode: int | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


def subprocess_env() -> dict[str, str]:
    """Prostředí pro každý podproces knihovny.

    `PYTHONUTF8=1` je nutné: bez něj knihovna při přesměrovaném stdout
    píše v cp1252 a na první české hlášce spadne na `UnicodeEncodeError`.
    """
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env[CHILD_ENV] = "1"
    return env


def creation_flags() -> int:
    """Na Windows bez konzolového okna, které by u zabaleného GUI blikalo."""
    if sys.platform == "win32":
        return subprocess.CREATE_NO_WINDOW
    return 0


LAUNCHER = "speechscope_cli.py"  # zapisuje packaging/build.ps1 vedle python.exe


def with_launcher(command: list[str]) -> list[str]:
    """Uložený příkaz `python -m speechscope.cli` převede na spouštěč, když u toho Pythonu je.

    Nastavení ukládalo i výchozí příkaz, takže po přeinstalaci na nativně přeloženou
    knihovnu zůstal starý tvar a knihovna končila „No code object available“ (20. 12. 2026).
    """
    if len(command) >= 3 and command[1:3] == ["-m", "speechscope.cli"]:
        script = Path(command[0]).parent / LAUNCHER
        if script.is_file():
            return [command[0], str(script), *command[3:]]
    return command


def find_default_command() -> list[str] | None:
    """Kde hledat knihovnu, když uživatel nic nenastavil.

    1. Prostředí přibalené k zabalené aplikaci (`speechscope-lib/` vedle exe):
       samostatný Python s knihovnou, spouští se `python speechscope_cli.py`
       (starší instalace bez spouštěče `python -m speechscope.cli`),
       protože launcher `speechscope.exe` má v sobě absolutní cestu z build
       stroje. Venv se `Scripts\\speechscope.exe` bereme jako zálohu.
    2. `speechscope` na PATH.
    """
    if getattr(sys, "frozen", False):
        lib = Path(sys.executable).parent / "speechscope-lib"
        python = lib / "python.exe"
        if python.is_file():
            # spouštěč od 20. 12. 2026: nativně přeložená knihovna (.pyd) přes `-m` nejde
            script = lib / LAUNCHER
            if script.is_file():
                return [str(python), str(script)]
            return [str(python), "-m", "speechscope.cli"]
        launcher = lib / "Scripts" / "speechscope.exe"
        if launcher.is_file():
            return [str(launcher)]
    exe = shutil.which("speechscope")
    if exe:
        return [exe]
    return None


def fake_command() -> list[str]:
    """Falešná knihovna pro vývoj bez modelů.

    V zabalené aplikaci je `sys.executable` samotné `SpeechScope.exe`
    a `-m` by spustilo další GUI, které zase volá knihovnu: proces se
    množí, dokud stroj nezamrzne (stalo se 10. 9. 2026). Proto exe
    umí režim `--fake-cli`, který bez okna spustí jen falešné CLI.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, "--fake-cli"]
    return [sys.executable, "-m", "speechscope_app.fake.cli"]


@dataclass(slots=True)
class FeatureInfo:
    name: str
    version: str
    tasks: list[str]
    requires: list[str]
    description: str | None
    outputs: dict[str, str]
    columns: list[str]
    optional_requires: list[str] = field(default_factory=list)  # jen při některém nastavení

    def required_providers(self, config: Mapping[str, Mapping[str, Any]]) -> list[str]:
        """Providery, které feature potřebuje s nastavením protokolu `config`."""
        params = config.get(self.name) or {}
        return self.requires + [
            p
            for p in self.optional_requires
            if contract.optional_provider_needed(self.name, p, params)
        ]

    @property
    def domain(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def group(self) -> str:
        return ".".join(self.name.split(".")[:2])

    @classmethod
    def from_json(cls, item: dict[str, Any]) -> FeatureInfo:
        return cls(
            name=item["name"],
            version=str(item.get("version", "")),
            tasks=list(item.get("tasks", [])),
            requires=list(item.get("requires", [])),
            description=item.get("description"),
            outputs=dict(item.get("outputs", {})),
            columns=list(item.get("columns", [])),
            optional_requires=list(item.get("optional_requires", [])),
        )


@dataclass(slots=True)
class ParamInfo:
    name: str
    default: Any
    type: str
    description: str
    choices: list[Any] | None = None
    bounds: dict[str, float] = field(default_factory=dict)  # gt, ge, lt, le

    @classmethod
    def from_json(cls, name: str, item: dict[str, Any]) -> ParamInfo:
        bounds = {k: item[k] for k in ("gt", "ge", "lt", "le") if k in item}
        return cls(
            name=name,
            default=item.get("default"),
            type=str(item.get("type", "str")),
            description=str(item.get("description", "")),
            choices=list(item["choices"]) if "choices" in item else None,
            bounds=bounds,
        )


@dataclass(slots=True)
class FeatureParams:
    """Parametry feature nebo providera (`kind` je "feature" nebo "provider")."""

    name: str
    kind: str
    vad_supported: bool
    vad_required: bool
    vad_default: dict[str, bool]
    params: list[ParamInfo]
    requires: list[str] = field(default_factory=list)  # providery, na kterých závisí

    @classmethod
    def from_json(cls, item: dict[str, Any]) -> FeatureParams:
        vad = item.get("vad", {})
        return cls(
            name=item["name"],
            kind=str(item.get("kind", "feature")),
            vad_supported=bool(vad.get("supported", False)),
            vad_required=bool(vad.get("required", False)),
            vad_default=dict(vad.get("default", {})),
            params=[ParamInfo.from_json(k, v) for k, v in item.get("params", {}).items()],
            requires=list(item.get("requires", [])),
        )


class Library:
    """Jedna nakonfigurovaná cesta ke knihovně."""

    def __init__(
        self, command: list[str], *, models_dir: Path | None = None, lang: str | None = None
    ) -> None:
        if not command:
            raise ValueError("prázdný příkaz knihovny")
        self.command = list(command)
        self.models_dir = models_dir
        self.lang = lang  # jazyk popisů z `list`; None = čeština knihovny
        self._features: dict[str | None, list[FeatureInfo]] = {}
        self._params: dict[str, FeatureParams] = {}
        self._providers: list[FeatureParams] | None = None

    def argv(self, args: list[str]) -> list[str]:
        return [*self.command, *args]

    # --- nízká úroveň ---------------------------------------------------------

    def run(self, args: list[str], *, timeout: float = 120) -> subprocess.CompletedProcess[str]:
        """Podproces knihovny; když týž dotaz běží napřed (`prefetch`), počká na něj."""
        argv = self.argv(args)
        future = _prefetched.pop(tuple(argv), None)
        try:
            if future is not None:
                return future.result(timeout=timeout)
            return _run_argv(argv, timeout)
        except FileNotFoundError as exc:
            raise LibraryError(f"knihovnu nejde spustit: {self.command[0]}") from exc
        except (subprocess.TimeoutExpired, TimeoutError) as exc:
            raise LibraryError(f"knihovna neodpověděla do {timeout:.0f} s") from exc

    def prefetch(self) -> None:
        """Pustí napřed a souběžně dotazy, které okno potřebuje při startu (katalog
        feature, providery, modely). Za sebou trvaly 3,7 s, souběžně asi jako nejdelší
        z nich, a běží i během importu GUI. Výsledky si vezmou `features`, `providers`
        a `models`, jako by je spustily samy; nic se neukládá mimo paměť."""
        global _executor
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="prefetch")
        for label, args in (
            ("lib_list", command.list_args(models_dir=self.models_dir, lang=self.lang)),
            ("lib_providers", command.providers_args(models_dir=self.models_dir, lang=self.lang)),
            ("lib_models", command.models_list_args(models_dir=self.models_dir, lang=self.lang)),
        ):
            argv = self.argv(args)
            if tuple(argv) not in _prefetched:
                _prefetched[tuple(argv)] = _executor.submit(_timed_run, label, argv, 120)

    def run_json(self, args: list[str], *, ok_codes: tuple[int, ...] = (0,)) -> Any:
        proc = self.run(args)
        if proc.returncode not in ok_codes:
            msg = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "bez hlášky"
            raise LibraryError(
                f"`{' '.join(args)}` skončil kódem {proc.returncode}: {msg}",
                returncode=proc.returncode,
                stderr=proc.stderr,
            )
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise LibraryError(
                f"`{' '.join(args)}` nevrátil JSON", returncode=proc.returncode, stderr=proc.stderr
            ) from exc

    # --- dotazy ---------------------------------------------------------------

    def version(self) -> str:
        proc = self.run(command.version_args())
        if proc.returncode != 0:
            raise LibraryError("`version` selhal", returncode=proc.returncode, stderr=proc.stderr)
        return proc.stdout.strip()

    def version_matches(self) -> bool:
        return self.version() == contract.KNOWN_LIBRARY_VERSION

    def doctor(self) -> dict[str, Any]:
        """`doctor --json`; kód 1 znamená jen "něco chybí", ne chybu."""
        return self.run_json(
            command.doctor_args(models_dir=self.models_dir, lang=self.lang), ok_codes=(0, 1)
        )

    def models(self) -> dict[str, Any]:
        return self.run_json(command.models_list_args(models_dir=self.models_dir, lang=self.lang))

    def features(self, task: str | None = None) -> list[FeatureInfo]:
        """Katalog feature; s úlohou jen ty, které ji mají v `tasks`.

        Volá se jediný `list --json` pro všechny úlohy a filtruje se tady:
        `list --task` dává totéž (hlídá `test_fake_cli`) a každý podproces
        navíc by v hlavním vlákně zdržoval (třeba před Spustit).
        """
        if None not in self._features:
            payload = self.run_json(command.list_args(models_dir=self.models_dir, lang=self.lang))
            self._features[None] = [FeatureInfo.from_json(item) for item in payload]
        found = [f for f in self._features[None] if task is None or task in f.tasks]
        if edition.is_free():  # Free: jen feature hodnocení pacienta (`free_features`)
            from . import free_features

            found = [f for f in found if free_features.allowed(f.name, task)]
        return found

    def params(self, name: str) -> FeatureParams:
        """Parametry feature nebo providera; jméno providera je `segments` apod."""
        if name not in self._params:
            payload = self.run_json(
                command.params_args(name, models_dir=self.models_dir, lang=self.lang)
            )
            self._params[name] = FeatureParams.from_json(payload)
        return self._params[name]

    def providers(self) -> list[FeatureParams]:
        """Všechny providery i s parametry, jedním dotazem."""
        if self._providers is None:
            payload = self.run_json(
                command.providers_args(models_dir=self.models_dir, lang=self.lang)
            )
            found = [FeatureParams.from_json({"kind": "provider", **item}) for item in payload]
            for fp in found:
                self._params.setdefault(fp.name, fp)
            self._providers = found
        return list(self._providers)

    def clear_cache(self) -> None:
        self._features.clear()
        self._params.clear()
        self._providers = None
