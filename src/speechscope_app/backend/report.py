"""PDF zpráva z hodnocení: co ve zprávě je (20. 12. 2026).

Zpráva nic nepočítá. Bere hotové vyhodnocení vyšetření (`dimensions.Evaluation`),
nahrávky a vývoj v čase (`longitudinal.Timeline`) a skládá z nich řádky tabulek
a věty; kreslení na papír je v `ui/report_pdf.py`, texty kolem (norma, metoda,
upozornění) dodá stránka Pacienti. Mockup https://claude.ai/artifact/8tsahpopFEQ3pfJvZnmjnC
(`docs/mockups/pdf-zprava/` mimo git).

Rozhodnuto 20. 12. 2026: výchozí je podrobná zpráva (druhá strana s položkami,
nahrávkami a metodou), shrnutí je strojová věta z pásem bez výkladu, závěr klinika
ve zprávě není, pacient jen označením z aplikace (nebo bez něj), bez normy zpráva
jen s hodnotami položek, v hlavičce jen text pracoviště.

Texty vznikají přes `tr` v jazyce, který je právě zapnutý; stránka zprávu staví
uvnitř `i18n.using(jazyk zprávy)`.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

import pandas as pd

from .. import i18n
from ..i18n import tr
from . import quality, tasks
from .assessments import Assessment
from .dimensions import Dimension, Evaluation, ItemResult
from .longitudinal import Timeline, build_value_timeline
from .norms import BOTH
from .visits import Recording

MAX_TREND_VISITS = 6  # tolik posledních vyšetření se vejde do tabulky vývoje na šířku A4

LabelOf = Callable[[str], tuple[str, str]]  # sloupec → (název položky, jednotka)


@dataclass(slots=True)
class ReportOptions:
    detailed: bool = True  # druhá strana: položky, nahrávky, metoda
    all_items: bool = False  # položky i u dimenzí v normě
    group: str = "dimensions"  # zpráva po dimenzích řeči, nebo po úlohách (tasks); jen s normou
    trend: bool = False  # strana s vývojem v čase (od dvou vyšetření s datem a s normou)
    show_patient: bool = True  # označení pacienta z aplikace; jinak zpráva bez označení
    language: str = ""  # jazyk zprávy; prázdné = jazyk aplikace
    workplace: str = ""
    examiner: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> ReportOptions:
        out = cls()
        for key, value in (data or {}).items():
            if not hasattr(out, key):
                continue
            default = getattr(out, key)
            if isinstance(default, bool):
                setattr(out, key, bool(value))
            elif isinstance(value, str):
                setattr(out, key, value)
        if out.group not in ("dimensions", "tasks"):
            out.group = "dimensions"
        return out


@dataclass(slots=True)
class DimensionRow:
    name: str
    band: str  # ok | warn | bad
    score: float
    percentile: str
    side: int = 0  # u dimenze z položek „obojí“: 1 nad kontrolami, -1 pod nimi


@dataclass(slots=True)
class ItemRow:
    label: str
    task: str
    value: str  # hodnota pacienta s jednotkou
    control: str = ""  # průměr ± SD kontrol
    z: float | None = None
    percentile: str = ""
    band: str = ""
    side: int = 0
    flagged: bool = False  # jiná verze feature než norma, nebo podezřelá nahrávka
    reason: str = ""  # proč bez skóre


@dataclass(slots=True)
class ItemGroup:
    name: str
    band: str
    rows: list[ItemRow]


@dataclass(slots=True)
class RecordingRow:
    task: str
    file: str
    duration: str
    snr: str
    quality: str
    level: str  # "" | warn | bad


@dataclass(slots=True)
class TrendLine:
    name: str
    scores: list[float | None]
    bands: list[str]

    @property
    def change(self) -> float | None:
        known = [s for s in self.scores if s is not None]
        return known[-1] - known[0] if len(known) >= 2 else None

    @property
    def abnormal(self) -> bool:
        """Aspoň jednou mimo zelený pás."""
        return any(s is not None and abs(s) >= 1.0 for s in self.scores)


@dataclass(slots=True)
class TrendTable:
    dates: list[str]  # už naformátovaná, s poznámkou vyšetření
    rows: list[TrendLine]
    flagged: list[bool]  # vyšetření s jinou verzí feature nebo protokolem
    total: int = 0  # kolik vyšetření pacient má (tabulka ukáže posledních MAX_TREND_VISITS)
    ages: str = ""  # „63–64 let“
    period: str = ""  # „12. 3. – 14. 10. 2026“


@dataclass(slots=True)
class Report:
    options: ReportOptions
    subject: str = ""
    person: str = ""  # „muž · 64 let“
    date: str = ""
    note: str = ""
    created: str = ""
    has_norm: bool = False
    by_tasks: bool = False  # osy jsou úlohy; u položky je pak místo úlohy její dimenze
    dimensions: list[DimensionRow] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # „Respirace: norma nemá úlohu…“
    groups: list[ItemGroup] = field(default_factory=list)
    hidden_groups: list[str] = field(default_factory=list)  # dimenze v normě bez výpisu položek
    recordings: list[RecordingRow] = field(default_factory=list)
    norm_text: str = ""
    tasks_text: str = ""
    method: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    versions: str = ""  # „SpeechScope App 0.4.0 · knihovna 0.4.0 · norma …“
    trend: TrendTable | None = None

    @property
    def pages(self) -> list[str]:
        """Části zprávy v pořadí: summary, detail, trend."""
        out = ["summary"]
        if self.options.detailed:
            out.append("detail")
        if self.trend is not None:
            out.append("trend")
        return out

    @property
    def flagged_recordings(self) -> list[RecordingRow]:
        return [r for r in self.recordings if r.level]


# --- formátování ------------------------------------------------------------------------


def _local(text: str) -> str:
    """Desetinná čárka česky, tečka v ostatních jazycích zprávy."""
    return text.replace(".", ",") if i18n.language() == "cs" else text


def format_number(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "–"
    if abs(value) >= 100:
        return _local(f"{value:.0f}")
    if abs(value) >= 10:
        return _local(f"{value:.1f}")
    return _local(f"{value:.2f}")


def format_score(score: float) -> str:
    """„+2,3“ se znaménkem a pravým minusem; nula bez znaménka."""
    text = f"{score:+.1f}"
    if text in ("+0.0", "-0.0"):
        text = "0.0"
    return _local(text.replace("-", "−"))


def format_date(iso: str) -> str:
    """ISO datum jako „14. 10. 2026“ (česky), jinak ISO; cokoli jiného beze změny."""
    try:
        date = dt.date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    if i18n.language() == "cs":
        return f"{date.day}. {date.month}. {date.year}"
    return date.isoformat()


def band_label(band: str) -> str:
    return {"ok": tr("v normě"), "warn": tr("hraniční"), "bad": tr("mimo normu")}.get(band, "")


def side_arrow(side: int) -> str:
    return {1: " ▲", -1: " ▼"}.get(side, "")


def person_text(sex: str, age: float | None) -> str:
    parts = []
    if sex in ("f", "m"):
        parts.append(tr("žena") if sex == "f" else tr("muž"))
    if age is not None:
        parts.append(tr("{age} let").format(age=int(round(age))))
    return " · ".join(parts)


# --- s normou ---------------------------------------------------------------------------


def _percentile(result) -> str:  # noqa: ANN001
    if result.percentile is not None:
        return f"{result.percentile:.0f}."
    scored = result.scored
    if not scored:
        return ""
    return f"{sum(i.score.percentile for i in scored) / len(scored):.0f}."


def dimension_rows(evaluation: Evaluation) -> list[DimensionRow]:
    return [
        DimensionRow(r.dimension.display_name, r.band, float(r.score), _percentile(r), r.side)
        for r in evaluation.shown
    ]


def missing_dimensions(evaluation: Evaluation) -> list[str]:
    return [f"{r.dimension.display_name}: {r.reason}" for r in evaluation.missing if r.reason]


def summary_parts(rows: list[DimensionRow]) -> list[tuple[str, str, str]]:
    """Strojové shrnutí z pásem: (pásmo, nadpis, vyjmenované dimenze); prázdné pásmo vynechá."""
    out: list[tuple[str, str, str]] = []
    for band, title in (
        ("bad", tr("Mimo normu")),
        ("warn", tr("Hraniční")),
        ("ok", tr("V normě")),
    ):
        names = [r.name + side_arrow(r.side) for r in rows if r.band == band]
        if names:
            out.append((band, title, ", ".join(names)))
    return out


def _item_row(
    item: ItemResult, label_of: LabelOf, flagged_tasks: set[str], by_tasks: bool = False
) -> ItemRow:
    label, unit = label_of(item.item.column)
    value = format_number(item.value)
    if unit and item.value is not None:
        value += f" {unit}"
    row = ItemRow(
        label,
        item.group if by_tasks else tasks.label(item.task),
        value,
        flagged=item.versions is not None or item.task in flagged_tasks,
        reason=item.reason,
    )
    score = item.score
    if score is not None:
        row.control = f"{format_number(score.mean)} ± {format_number(score.sd)}"
        row.z = float(score.z)
        row.percentile = f"{score.percentile:.0f}."
        row.band = item.band
        if item.item.direction == BOTH:
            row.side = 1 if score.signed_z >= 0 else -1
    return row


def item_groups(
    evaluation: Evaluation,
    label_of: LabelOf,
    *,
    all_items: bool = False,
    flagged_tasks: set[str] | None = None,
    by_tasks: bool = False,
) -> tuple[list[ItemGroup], list[str]]:
    """Položky po dimenzích: mimo normu a hraniční vždy, v normě jen s `all_items`.

    Vrací i názvy dimenzí, jejichž položky se nevypsaly (poznámka pod tabulkou).
    """
    groups: list[ItemGroup] = []
    hidden: list[str] = []
    flagged = flagged_tasks or set()
    for result in evaluation.shown:
        if result.band == "ok" and not all_items:
            hidden.append(result.dimension.display_name)
            continue
        rows = [_item_row(i, label_of, flagged, by_tasks) for i in result.items]
        name = result.dimension.display_name + side_arrow(result.side)
        groups.append(ItemGroup(name, result.band, rows))
    return groups, hidden


# --- bez normy --------------------------------------------------------------------------


def value_groups(
    dimensions: list[Dimension],
    rows_by_task: dict[str, pd.DataFrame],
    versions: dict[str, dict[str, str]],
    label_of: LabelOf,
) -> list[ItemGroup]:
    """Bez normy: položky dimenzí jen s hodnotou v jednotkách feature."""
    probe = Assessment("", "", date="2000-01-01")  # datum jen kvůli řazení
    timeline = build_value_timeline(dimensions, [(probe, rows_by_task, versions)])
    groups: list[ItemGroup] = []
    for dim, rows in timeline.groups():
        out: list[ItemRow] = []
        for row in rows:
            label, unit = label_of(row.item.column)
            value = format_number(row.last)
            out.append(ItemRow(label, tasks.label(row.task), f"{value} {unit}" if unit else value))
        groups.append(ItemGroup(dim.display_name, "", out))
    return groups


# --- nahrávky ---------------------------------------------------------------------------


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    text = f"{seconds:.1f}" if seconds < 20 else f"{seconds:.0f}"
    return _local(text) + " s"


def recording_rows(recordings: list[Recording]) -> list[RecordingRow]:
    out: list[RecordingRow] = []
    ordered = sorted(recordings, key=lambda r: (tasks.task_order(r.task), r.file))
    for rec in ordered:
        issues = quality.assess(rec.data, rec.task)
        level = quality.level_of(issues)
        snr = _float(rec.data.get(quality.SNR_COLUMN))
        if snr is not None:
            snr_text = f"{snr:.0f} dB"
        elif quality.snr_unmeasured(rec.data.get("notes")):
            snr_text = tr("nelze změřit")
        else:
            snr_text = ""
        if level:
            text = "⚠ " + quality.summary(issues)
        elif quality.COLUMN_TOTAL in rec.data:
            text = tr("v pořádku")
        else:
            text = ""  # starší běh bez feature kvality: nic netvrdit
        out.append(
            RecordingRow(
                tasks.label(rec.task),
                rec.file,
                format_duration(_float(rec.data.get(quality.COLUMN_TOTAL))),
                snr_text,
                text,
                level,
            )
        )
    return out


def tasks_text(recordings: list[Recording]) -> str:
    """„Fonace 2 nahrávky · DDK 1 nahrávka“."""
    counts: dict[str, int] = {}
    for rec in recordings:
        counts[rec.task] = counts.get(rec.task, 0) + 1
    return " · ".join(
        f"{tasks.label(task)} {counts[task]}" for task in sorted(counts, key=tasks.task_order)
    )


# --- vývoj v čase -----------------------------------------------------------------------


def trend_table(timeline: Timeline) -> TrendTable | None:
    """Tabulka dimenze × vyšetření; při víc vyšetřeních posledních `MAX_TREND_VISITS`."""
    if not timeline.enough:
        return None
    start = max(0, len(timeline.visits) - MAX_TREND_VISITS)
    visits = timeline.visits[start:]
    dates = [format_date(v.date) + (f" · {v.note}" if v.note else "") for v in visits]
    rows = [
        TrendLine(r.dimension.display_name, list(r.scores[start:]), list(r.bands[start:]))
        for r in timeline.shown_rows()
    ]
    rows = [r for r in rows if any(s is not None for s in r.scores)]
    ages = sorted({int(round(v.age)) for v in visits if v.age is not None})
    age_text = ""
    if ages:
        span = str(ages[0]) if len(ages) == 1 else f"{ages[0]}–{ages[-1]}"
        age_text = tr("{age} let").format(age=span)
    period = f"{format_date(visits[0].date)} – {format_date(visits[-1].date)}"
    return TrendTable(
        dates, rows, [v.flagged for v in visits], len(timeline.visits), age_text, period
    )


def format_change(delta: float | None) -> str:
    """„▲ 0,9 SD horší“, „▼ 0,3 SD lepší“, „beze změny“; bez hodnoty „–“."""
    if delta is None:
        return "–"
    if abs(delta) < 0.05:
        return tr("beze změny")
    size = _local(f"{abs(delta):.1f}")
    if delta > 0:
        return tr("▲ {size} SD horší").format(size=size)
    return tr("▼ {size} SD lepší").format(size=size)


__all__ = [
    "MAX_TREND_VISITS",
    "DimensionRow",
    "ItemGroup",
    "ItemRow",
    "RecordingRow",
    "Report",
    "ReportOptions",
    "TrendLine",
    "TrendTable",
    "band_label",
    "dimension_rows",
    "format_change",
    "format_date",
    "format_number",
    "format_score",
    "item_groups",
    "missing_dimensions",
    "person_text",
    "recording_rows",
    "side_arrow",
    "summary_parts",
    "tasks_text",
    "trend_table",
    "value_groups",
]
