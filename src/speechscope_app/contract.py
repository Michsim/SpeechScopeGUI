"""Smlouva mezi GUI a knihovnou SpeechScope.

Všechno, co GUI o knihovně ví napevno, je tady. Zbytek (feature a providery,
jejich parametry, stav modelů) si GUI tahá za běhu přes `list --json`,
`list --providers --json`, `list --params NAME --json` a `doctor --json`.

Tvar událostí `--progress-json` je smlouva knihovny (viz její `_progress.py`):
``start`` -> pro každou nahrávku ``begin``, ``stage`` (provider: running, pak
done/cached/error) a ``file`` -> ``done`` -> ``saved``. Při změně tvaru
knihovna zvedne `protocol` v události `start`. Verze 1 (bez ``begin``
a ``stage``) se stále přijímá, jen GUI neukáže průběh uvnitř nahrávky.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .backend import edition
from .i18n import N_, Labels, tr

# Verze smlouvy událostí, kterou GUI umí. Porovnává se s polem `protocol`
# v události `start`. Starší verze v `SUPPORTED_PROTOCOLS` GUI také přijme.
PROTOCOL_VERSION = 2
SUPPORTED_PROTOCOLS: tuple[int, ...] = (1, 2)

# Verze knihovny, proti které bylo GUI naposledy ověřené (`speechscope version`).
KNOWN_LIBRARY_VERSION = "0.4.0"

TASKS: tuple[str, ...] = ("phonation", "ddk", "spontaneous", "reading")

# Knihovna 0.4.0 sloučila story a monologue do spontaneous; stará jména bere
# jako aliasy s varováním. GUI je převádí hned při čtení protokolu a manifestu.
TASK_ALIASES: dict[str, str] = {"story": "spontaneous", "monologue": "spontaneous"}


def canonical_task(task: str) -> str:
    """Dnešní jméno úlohy: aliasy ze starších protokolů a manifestů na dnešní."""
    return TASK_ALIASES.get(task, task)


# Knihovna 0.4.0 (2. 11. 2026) dala pauzám vlastní skupinu, algoritmus beze
# změny (její `registry.FEATURE_ALIASES`). Stará jména bere jen na vstupu,
# výstupní sloupce nesou nové. GUI je převádí při čtení protokolů, dimenzí,
# tabulek starších běhů a norem, aby se staré a nové hodnoty potkaly.
FEATURE_ALIASES: dict[str, str] = {
    "acoustic.timing.pauses": "acoustic.pauses.all",
    "acoustic.timing.silences": "acoustic.pauses.silent",
    "acoustic.timing.breaths": "acoustic.pauses.breath",
}

# Verze, kterou knihovna zvedla jen kvůli přejmenování: staré jméno + verze
# znamená tytéž hodnoty jako nové jméno s novou verzí.
RENAMED_VERSIONS: dict[str, tuple[str, str]] = {
    "acoustic.timing.pauses": ("1.2", "1.3"),
    "acoustic.timing.silences": ("1.0", "1.1"),
    "acoustic.timing.breaths": ("1.0", "1.1"),
}


def canonical_feature(name: str) -> str:
    """Dnešní jméno feature; jiné jméno (i vzor s hvězdičkou) projde beze změny."""
    return FEATURE_ALIASES.get(name, name)


def canonical_column(column: str) -> str:
    """Dnešní jméno sloupce `feature.sloupec` (nebo parametru `feature.param`)."""
    for old, new in FEATURE_ALIASES.items():
        if column.startswith(old + "."):
            return new + column[len(old) :]
    return column


def canonical_versions(versions: dict[str, str]) -> dict[str, str]:
    """Verze feature pod dnešními jmény; přejmenování samo verzi nemění."""
    out: dict[str, str] = {}
    for name, version in versions.items():
        new = canonical_feature(name)
        if new != name:
            old_version, new_version = RENAMED_VERSIONS.get(name, ("", ""))
            if version == old_version:
                version = new_version
            out.setdefault(new, version)
        else:
            out[name] = version
    return out


def canonical_row(data: dict) -> dict:
    """Řádek tabulky se sloupci pod dnešními jmény (nový sloupec má přednost)."""
    if not any(canonical_column(str(k)) != k for k in data):
        return data
    out = {k: v for k, v in data.items() if canonical_column(str(k)) == k}
    for k, v in data.items():
        out.setdefault(canonical_column(str(k)), v)
    return out


def canonical_frame(frame):  # noqa: ANN001, ANN201 (pandas jen tady, bez importu)
    """Tabulka se sloupci pod dnešními jmény; sloupec, který už existuje, vyhrává."""
    rename = {c: canonical_column(str(c)) for c in frame.columns}
    rename = {c: n for c, n in rename.items() if n != c}
    if not rename:
        return frame
    drop = [c for c, n in rename.items() if n in frame.columns]
    frame = frame.drop(columns=drop)
    return frame.rename(columns={c: n for c, n in rename.items() if c not in drop})


TASK_LABELS = Labels(
    {
        "phonation": N_("Fonace (prodloužená samohláska)"),
        "ddk": N_("Diadochokineze (pa-ta-ka)"),
        "spontaneous": N_("Spontánní řeč (pohádka, monolog)"),
        "reading": N_("Čtený text"),
    }
)

# Jazyk nahrávek: nabídka se bere z `doctor --json` (models.stanza.languages),
# tohle je záloha pro starší knihovnu a popisky.
DEFAULT_LANGUAGES: tuple[str, ...] = ("cs", "en")
LANGUAGE_LABELS = Labels(
    {
        "cs": N_("čeština"),
        "en": N_("angličtina"),
        "sk": N_("slovenština"),
        "de": N_("němčina"),
        "it": N_("italština"),
        "es": N_("španělština"),
        "fr": N_("francouzština"),
        "pl": N_("polština"),
    }
)


def language_label(code: str) -> str:
    return LANGUAGE_LABELS.get(code) or code


TASK_SHORT = Labels(
    {
        "phonation": N_("Fonace"),
        "ddk": N_("DDK"),
        "spontaneous": N_("Spontánní řeč"),
        "reading": N_("Čtení"),
    }
)

DOMAINS: tuple[str, ...] = ("acoustic", "linguistic")


class EditionLabels(Labels):
    """Popisky, které má edice Free jiné (bez technických slov): `free` přebije základní."""

    def __init__(self, base: dict[str, str], free: dict[str, str]) -> None:
        super().__init__(base)
        self._free = Labels(free)

    def __getitem__(self, key):  # noqa: ANN001, ANN204
        if edition.is_free() and key in self._free:
            return self._free[key]
        return super().__getitem__(key)

    def values(self):  # noqa: ANN201
        return [self[k] for k in self]

    def items(self):  # noqa: ANN201
        return [(k, self[k]) for k in self]


DOMAIN_LABELS = EditionLabels(
    {
        "acoustic": N_("Akustika"),
        "linguistic": N_("Lingvistika"),
    },
    {
        "acoustic": N_("Hlas a řeč"),
        "linguistic": N_("Jazyk"),
    },
)

# Skupina = doména a druhá část jména feature (`acoustic.pauses.all`).
# Neznámá skupina se v UI ukáže surově, nikdy nespadne.
GROUP_LABELS = EditionLabels(
    {
        "acoustic.articulation": N_("Akustika · artikulace"),
        "acoustic.ddk": N_("Akustika · DDK"),
        "acoustic.intensity": N_("Akustika · intenzita"),
        "acoustic.pauses": N_("Akustika · pauzy"),
        "acoustic.pitch": N_("Akustika · pitch"),
        "acoustic.quality": N_("Akustika · kvalita hlasu"),
        "acoustic.recording": N_("Akustika · nahrávka"),
        "acoustic.respiration": N_("Akustika · dýchání"),
        "acoustic.spectral": N_("Akustika · spektrum"),
        "acoustic.timing": N_("Akustika · časování"),
        "linguistic.lexical": N_("Lingvistika · lexikum"),
        "linguistic.syntactic": N_("Lingvistika · syntax"),
    },
    {
        "acoustic.articulation": N_("Artikulace"),
        "acoustic.ddk": N_("Diadochokineze"),
        "acoustic.intensity": N_("Hlasitost"),
        "acoustic.pauses": N_("Pauzy"),
        "acoustic.pitch": N_("Výška hlasu"),
        "acoustic.quality": N_("Kvalita hlasu"),
        "acoustic.recording": N_("Kvalita nahrávky"),
        "acoustic.respiration": N_("Dýchání"),
        "acoustic.spectral": N_("Barva hlasu"),
        "acoustic.timing": N_("Tempo a rytmus"),
        "linguistic.lexical": N_("Slovní zásoba"),
        "linguistic.syntactic": N_("Stavba vět"),
    },
)

# Stejné jako `speechscope.signal.AUDIO_SUFFIXES`.
AUDIO_SUFFIXES: tuple[str, ...] = (".wav", ".flac", ".ogg", ".mp3", ".m4a")

# Ruční vstupy vedle nahrávky, které knihovna bere přednostně před modelem.
LABELS_SUFFIX = ".labels.txt"
TRANSCRIPT_SUFFIX = ".txt"

# Balík modelů z `speechscope models pack`: zip s `manifest.json`. Instaluje
# ho `models unpack`; kód 1 = některý model selhal, kód 2 = není to balík.
MODELS_BUNDLE_FILTER = N_("Balík modelů SpeechScope (*.zip)")

# Pořadí = pořadí, v jakém providery v běhu přicházejí na řadu.
# Modely segmentace, které samostatný běh (Jen segmentace) umí spočítat.
# `auto` chybí schválně: vezme hotovou segmentaci od kteréhokoli modelu a bez ní
# spočítá conformer, takže by tu byl jen druhý název pro conformer.
SEGMENT_MODELS: tuple[str, ...] = ("conformer", "pyannote", "labels")
SEGMENT_MODEL_LABELS = Labels(
    {
        "conformer": N_("conformer (ONNX, doporučený)"),
        "pyannote": N_("pyannote (potřebuje torch a model pyannote)"),
        "labels": N_("jen ruční labely vedle nahrávek"),
    }
)

# Režimy běhu na Analýze (rozšířený režim): výpočet feature, nebo jen
# mezivýsledek do pracovní složky. Přepis má smysl jen u souvislé řeči.
RUN_MODES: tuple[str, ...] = ("extract", "segments", "transcript")
RUN_MODE_LABELS = Labels(
    {
        "extract": N_("Výpočet feature"),
        "segments": N_("Jen segmentace"),
        "transcript": N_("Jen přepis"),
    }
)
TRANSCRIPT_TASKS: tuple[str, ...] = ("spontaneous", "reading")
# Samostatná segmentace: u DDK ji žádná feature nepotřebuje (slabiky hledá ddk_events).
SEGMENT_TASKS: tuple[str, ...] = ("phonation", "spontaneous", "reading")

PROVIDER_LABELS = EditionLabels(
    {
        "segments": N_("Segmentace řeči"),
        "phonemes": N_("Fonémy (phnrec)"),
        "transcript": N_("Přepis (Whisper)"),
        "nlp": N_("Jazykový rozbor (Stanza)"),
        "ddk_events": N_("Slabiky DDK (detektor v ONNX)"),
        "phonation_f0": N_("Analýza fonace (F0 a subharmonické)"),
    },
    {
        "segments": N_("Rozpoznání řeči"),
        "phonemes": N_("Rozpoznání hlásek"),
        "transcript": N_("Přepis řeči"),
        "nlp": N_("Rozbor jazyka"),
        "ddk_events": N_("Rozpoznání slabik"),
        "phonation_f0": N_("Analýza hlasu"),
    },
)

# Providery, které jen počítají a žádný model nepotřebují: `doctor` je nehlásí,
# na Prostředí nemají kartu a protokol jen s nimi je pořád „bez modelů“.
MODELLESS_PROVIDERS: frozenset[str] = frozenset({"phonation_f0"})


def needs_models(providers: Iterable[str]) -> bool:
    """Potřebuje některý z providerů model (tedy stav z `doctor`)?"""
    return any(p not in MODELLESS_PROVIDERS for p in providers)


# Providery z `optional_requires`: feature je chce jen při některém nastavení.
# Knihovna v `list --json` hlásí jen jména, podmínku má v kódu; tady je
# (feature, provider) -> (parametr, hodnota, se kterou provider nepotřebuje, výchozí
# hodnota parametru v knihovně). Tempo 1.3 (22. 12. 2026) má výchozí `pauses`, tedy
# segmentaci chce, dokud protokol výslovně neřekne `words` (do 1.2 to bylo naopak).
OPTIONAL_REQUIRES: dict[tuple[str, str], tuple[str, str, str]] = {
    ("acoustic.timing.speech_rate", "segments"): ("speech_time", "words", "pauses"),
}


def optional_provider_needed(feature: str, provider: str, params: Mapping[str, Any]) -> bool:
    """Potřebuje feature s parametry protokolu `params` volitelný provider?

    Dvojice, kterou GUI nezná, se bere jako potřebná, jakmile má feature v protokolu
    nějaký parametr: radši zbytečný dotaz na model než tichý výpadek sloupců.
    """
    rule = OPTIONAL_REQUIRES.get((feature, provider))
    if rule is None:
        return bool(params)
    param, without, default = rule
    return str(params.get(param, default)) != without


# Krátké popisky do tabulek.
PROVIDER_SHORT = EditionLabels(
    {
        "segments": N_("segmentace"),
        "transcript": N_("přepis"),
        "nlp": N_("jaz. rozbor"),
        "phonemes": N_("fonémy"),
        "ddk_events": N_("slabiky DDK"),
        "phonation_f0": N_("analýza fonace"),
    },
    {
        "segments": N_("rozpoznání řeči"),
        "phonemes": N_("rozpoznání hlásek"),
        "transcript": N_("přepis řeči"),
        "nlp": N_("rozbor jazyka"),
        "ddk_events": N_("rozpoznání slabik"),
        "phonation_f0": N_("analýza hlasu"),
    },
)

# Orientační cena běhu podle nejdražšího provideru, dokud není změřená.
# Pořadí od nejdražšího.
PROVIDER_COST: tuple[tuple[str, str], ...] = (
    ("transcript", N_("minuty na nahrávku")),
    ("nlp", N_("minuty na nahrávku")),
    ("segments", N_("desítky sekund na nahrávku")),
    ("phonemes", N_("sekundy na nahrávku")),
    ("ddk_events", N_("sekundy na nahrávku")),
    ("phonation_f0", N_("sekundy na nahrávku")),
)
NO_MODELS_COST = N_("sekundy na nahrávku")

# --- události --progress-json -------------------------------------------------


@dataclass(frozen=True, slots=True)
class StartEvent:
    total: int
    task: str | None
    features: list[str]
    providers: list[str]
    protocol: int = PROTOCOL_VERSION


@dataclass(frozen=True, slots=True)
class BeginEvent:
    """Nahrávka se začíná zpracovávat (smlouva 2)."""

    index: int
    path: str


STAGE_STATUSES: tuple[str, ...] = ("running", "done", "cached", "error")


@dataclass(frozen=True, slots=True)
class StageEvent:
    """Provider nad jednou nahrávkou (smlouva 2)."""

    index: int
    provider: str
    status: str  # "running" | "done" | "cached" | "error"
    seconds: float | None = None
    msg: str | None = None

    @property
    def running(self) -> bool:
        return self.status == "running"


@dataclass(frozen=True, slots=True)
class FileEvent:
    index: int
    path: str
    status: str  # "ok" | "error"
    msg: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass(frozen=True, slots=True)
class DoneEvent:
    n_ok: int


@dataclass(frozen=True, slots=True)
class SavedEvent:
    out: str


Event = StartEvent | BeginEvent | StageEvent | FileEvent | DoneEvent | SavedEvent


class ContractError(ValueError):
    """Řádek na stdout, kterému GUI nerozumí."""


def parse_event(line: str) -> Event | None:
    """Přeloží jeden řádek stdout na událost.

    Prázdné řádky vrací `None`. Řádek, který není JSON objekt s polem
    `event`, je porušení smlouvy: stdout má být při `--progress-json`
    čistý.
    """
    text = line.strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ContractError(tr("stdout není JSON: {text!r}").format(text=text[:200])) from exc
    if not isinstance(payload, dict) or "event" not in payload:
        raise ContractError(tr("chybí pole event: {text!r}").format(text=text[:200]))

    kind = payload["event"]
    try:
        if kind == "start":
            protocol = int(payload.get("protocol", 1))
            if protocol not in SUPPORTED_PROTOCOLS:
                raise ContractError(
                    f"knihovna mluví smlouvou {protocol}, GUI umí {PROTOCOL_VERSION}"
                )
            return StartEvent(
                total=int(payload["total"]),
                task=payload.get("task"),
                features=list(payload.get("features", [])),
                providers=list(payload.get("providers", [])),
                protocol=protocol,
            )
        if kind == "begin":
            return BeginEvent(index=int(payload["index"]), path=str(payload["path"]))
        if kind == "stage":
            status = str(payload["status"])
            if status not in STAGE_STATUSES:
                raise ContractError(f"neznámý stav stage {status!r}")
            seconds = payload.get("seconds")
            return StageEvent(
                index=int(payload["index"]),
                provider=str(payload["provider"]),
                status=status,
                seconds=float(seconds) if seconds is not None else None,
                msg=payload.get("msg"),
            )
        if kind == "file":
            return FileEvent(
                index=int(payload["index"]),
                path=str(payload["path"]),
                status=str(payload["status"]),
                msg=payload.get("msg"),
            )
        if kind == "done":
            return DoneEvent(n_ok=int(payload["n_ok"]))
        if kind == "saved":
            return SavedEvent(out=str(payload["out"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ContractError(f"událost {kind!r} má špatný tvar: {text[:200]!r}") from exc
    raise ContractError(f"neznámá událost {kind!r}")


def dump_event(event: Event) -> str:
    """Událost zpět jako JSON řádek ve tvaru smlouvy, pro záznam běhu."""
    match event:
        case StartEvent():
            payload: dict = {
                "event": "start",
                "protocol": event.protocol,
                "total": event.total,
                "task": event.task,
                "features": list(event.features),
                "providers": list(event.providers),
            }
        case BeginEvent():
            payload = {"event": "begin", "index": event.index, "path": event.path}
        case StageEvent():
            payload = {
                "event": "stage",
                "index": event.index,
                "provider": event.provider,
                "status": event.status,
            }
            if event.seconds is not None:
                payload["seconds"] = event.seconds
            if event.msg:
                payload["msg"] = event.msg
        case FileEvent():
            payload = {
                "event": "file",
                "index": event.index,
                "path": event.path,
                "status": event.status,
            }
            if event.msg:
                payload["msg"] = event.msg
        case DoneEvent():
            payload = {"event": "done", "n_ok": event.n_ok}
        case SavedEvent():
            payload = {"event": "saved", "out": event.out}
        case _:
            raise TypeError(f"neznámá událost {event!r}")
    return json.dumps(payload, ensure_ascii=False)


@dataclass(slots=True)
class BatchState:
    """Souhrn průběhu jedné dávky, skládaný z událostí."""

    total: int = 0
    task: str | None = None
    features: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    protocol: int = PROTOCOL_VERSION
    files: list[FileEvent] = field(default_factory=list)
    # Nahrávka, která se právě zpracovává (mezi `begin` a `file`).
    current: BeginEvent | None = None
    # index nahrávky -> provider -> poslední `stage`
    stages: dict[int, dict[str, StageEvent]] = field(default_factory=dict)
    n_ok: int | None = None
    out: str | None = None

    @property
    def processed(self) -> int:
        return len(self.files)

    @property
    def detailed(self) -> bool:
        """Knihovna posílá `begin` a `stage` (smlouva 2)."""
        return self.protocol >= 2

    def running_stage(self) -> StageEvent | None:
        """Provider, který právě běží nad aktuální nahrávkou."""
        if self.current is None:
            return None
        for stage in self.stages.get(self.current.index, {}).values():
            if stage.running:
                return stage
        return None

    @property
    def errors(self) -> list[FileEvent]:
        return [f for f in self.files if not f.ok]

    @property
    def finished(self) -> bool:
        return self.out is not None

    def apply(self, event: Event) -> None:
        match event:
            case StartEvent():
                self.total = event.total
                self.task = event.task
                self.features = list(event.features)
                self.providers = list(event.providers)
                self.protocol = event.protocol
                self.files.clear()
                self.current = None
                self.stages.clear()
                self.n_ok = None
                self.out = None
            case BeginEvent():
                self.current = event
            case StageEvent():
                self.stages.setdefault(event.index, {})[event.provider] = event
            case FileEvent():
                self.files.append(event)
                self.current = None
            case DoneEvent():
                self.n_ok = event.n_ok
            case SavedEvent():
                self.out = event.out
