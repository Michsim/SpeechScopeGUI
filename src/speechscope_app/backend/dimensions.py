"""Dimenze řeči (kvalita hlasu, artikulace, prozódie…) a jejich skóre proti normě.

Výchozí definice je v `assets/dimensions.yaml`, úpravy ze stránky Dimenze
(1. 11. 2026) jdou do dat aplikace (`settings.dimensions_file`, `load_effective`,
`save_dimensions`); vypnutá položka nebo dimenze (`enabled: false`) zůstává
v souboru, ale do výpočtu nejde (`active_dimensions`).
Dimenze → položky (sloupec, úlohy,
směr patologie `higher` / `lower` / `both`, logaritmus). Směr `both` = odchylka
na kteroukoli stranu je horší (tempo řeči: zrychlené i zpomalené); z-skóre se
bere v absolutní hodnotě, percentil mezi kontrolami podle |z|, a strana
odchylky zůstává ve `Score.signed_z`. Vyhodnocení dostane hodnoty vyšetření po
úlohách (jedna nebo víc nahrávek na úlohu, bere se průměr), normu a věk a
pohlaví pacienta, a vrátí pro každou dimenzi skóre, položky s čísly a důvod,
proč dimenze nebo položka chybí. Pavouk kreslí jen dimenze se skóre.

Skóre dimenze: průměr z-skóre položek otočených k patologii se ještě
standardizuje rozdělením téhož průměru u vybraných kontrol. Průměr víc
z-skóre má totiž SD menší než 1 (u nezávislých položek 1/√k), takže by
hranice 1 a 2 SD byly příliš mírné a dimenze s různým počtem položek
nesrovnatelné. Kontrola dostane skóre jen z položek, které má pacient;
kontroly bez některé z nich se do rozdělení neberou (když by jich zbylo
méně než `MIN_REFERENCE`, vezmou se i neúplné). Percentil dimenze je
pořadí pacienta mezi kontrolami.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from importlib import resources
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from .. import contract, i18n
from ..i18n import tr
from . import meta, tasks
from .norms import (
    BOTH,
    DEFAULT_WINDOW,
    HIGHER,
    LOWER,
    Norm,
    Score,
    Selection,
    band,
    is_feature_column,
)

DIMENSIONS_FORMAT = 1


@dataclass(slots=True)
class Item:
    column: str
    tasks: tuple[str, ...]
    direction: int = HIGHER  # HIGHER: vyšší = horší, LOWER: nižší = horší, BOTH: obojí
    log: bool = False
    enabled: bool = True  # vypnutá položka zůstává v definici, do výpočtu nejde

    @property
    def feature(self) -> str:
        """Jméno feature bez sloupce (`acoustic.quality.cpp.cpps` → `acoustic.quality.cpp`)."""
        parts = self.column.split(".")
        return ".".join(parts[:3]) if len(parts) > 3 else self.column


@dataclass(slots=True)
class Dimension:
    key: str
    name: str
    items: list[Item]
    names: dict[str, str] = field(default_factory=dict)
    enabled: bool = True  # vypnutá dimenze není v pavouku ani ve stromu

    @property
    def display_name(self) -> str:
        return self.names.get(i18n.language()) or self.name

    @property
    def tasks(self) -> list[str]:
        return sorted({t for item in self.items for t in item.tasks})


def _parse_item(data: dict[str, Any]) -> Item:
    direction = str(data.get("direction", "higher")).lower()
    directions = {"higher": HIGHER, "lower": LOWER, "both": BOTH}
    if direction not in directions:
        raise ValueError(f"položka {data.get('column')!r}: směr musí být higher, lower nebo both")
    tasks = data.get("tasks") or ([data["task"]] if data.get("task") else [])
    if not tasks:
        raise ValueError(f"položka {data.get('column')!r}: chybí úlohy")
    return Item(
        column=contract.canonical_column(str(data["column"])),  # dřívější jména feature
        tasks=tuple(contract.canonical_task(str(t)) for t in tasks),
        direction=directions[direction],
        log=bool(data.get("log", False)),
        enabled=bool(data.get("enabled", True)),
    )


def parse_dimensions(data: dict[str, Any]) -> list[Dimension]:
    if int(data.get("format", 1)) > DIMENSIONS_FORMAT:
        raise ValueError("definice dimenzí je z novější verze aplikace")
    out: list[Dimension] = []
    for entry in data.get("dimensions") or []:
        out.append(
            Dimension(
                key=str(entry["key"]),
                name=str(entry["name"]),
                items=[_parse_item(i) for i in entry.get("items") or []],
                names={
                    k[len("name_") :]: str(v)
                    for k, v in entry.items()
                    if k.startswith("name_") and isinstance(v, str)
                },
                enabled=bool(entry.get("enabled", True)),
            )
        )
    return out


def load_dimensions(path: Path | None = None) -> list[Dimension]:
    """Dimenze ze souboru, bez cesty ty přibalené."""
    if path is None:
        text = (resources.files("speechscope_app") / "assets" / "dimensions.yaml").read_text(
            encoding="utf-8"
        )
    else:
        text = path.read_text(encoding="utf-8")
    return parse_dimensions(yaml.safe_load(text) or {})


DIRECTION_NAMES = {HIGHER: "higher", LOWER: "lower", BOTH: "both"}


def load_effective(path: Path | None) -> tuple[list[Dimension], str]:
    """Dimenze, které platí: vlastní soubor ze stránky Dimenze, jinak přibalené.

    Vrátí i chybu čtení vlastního souboru (pak platí přibalené), aby ji stránka ukázala."""
    if path is not None and path.is_file():
        try:
            return load_dimensions(path), ""
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
            return load_dimensions(), str(exc)
    return load_dimensions(), ""


def active_dimensions(dimensions: list[Dimension]) -> list[Dimension]:
    """Jen zapnuté dimenze a v nich zapnuté položky (do výpočtu, pavouka a stromu)."""
    return [
        Dimension(d.key, d.name, [i for i in d.items if i.enabled], dict(d.names))
        for d in dimensions
        if d.enabled
    ]


def copy_dimensions(dimensions: list[Dimension]) -> list[Dimension]:
    return [
        Dimension(
            d.key,
            d.name,
            [Item(i.column, tuple(i.tasks), i.direction, i.log, i.enabled) for i in d.items],
            dict(d.names),
            d.enabled,
        )
        for d in dimensions
    ]


def dump_dimensions(dimensions: list[Dimension]) -> dict[str, Any]:
    """Tvar souboru `dimensions.yaml` (pro uložení a export)."""
    out: list[dict[str, Any]] = []
    for d in dimensions:
        entry: dict[str, Any] = {"key": d.key, "name": d.name}
        for lang, name in d.names.items():
            if name:
                entry[f"name_{lang}"] = name
        if not d.enabled:
            entry["enabled"] = False
        items = []
        for i in d.items:
            item: dict[str, Any] = {
                "column": i.column,
                "tasks": list(i.tasks),
                "direction": DIRECTION_NAMES[i.direction],
            }
            if i.log:
                item["log"] = True
            if not i.enabled:
                item["enabled"] = False
            items.append(item)
        entry["items"] = items
        out.append(entry)
    return {"format": DIMENSIONS_FORMAT, "dimensions": out}


def dumps_dimensions(dimensions: list[Dimension]) -> str:
    header = (
        "# Dimenze řeči pro srovnání s normou (SpeechScope, stránka Dimenze).\n"
        "# direction: higher = vyšší je horší, lower = nižší je horší, both = obojí.\n"
    )
    return header + yaml.safe_dump(dump_dimensions(dimensions), allow_unicode=True, sort_keys=False)


def save_dimensions(path: Path, dimensions: list[Dimension]) -> None:
    """Zapíše dimenze přes dočasný soubor (rozepsaný soubor nikdy nezůstane)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(dumps_dimensions(dimensions), encoding="utf-8")
    tmp.replace(path)


def problems(dimensions: list[Dimension]) -> list[str]:
    """Co brání uložení: prázdný název, zapnutá dimenze bez zapnuté položky, položka
    bez úlohy, dvakrát tentýž klíč."""
    out: list[str] = []
    keys: set[str] = set()
    for d in dimensions:
        name = d.name.strip() or d.key
        if not d.name.strip():
            out.append(tr("Dimenze bez názvu."))
        if d.key in keys:
            out.append(tr("Dvě dimenze se stejným klíčem {key}.").format(key=d.key))
        keys.add(d.key)
        if d.enabled and not any(i.enabled for i in d.items):
            out.append(tr("{name}: žádná zapnutá položka.").format(name=name))
        for i in d.items:
            if not i.tasks:
                out.append(
                    tr("{name}: položka {column} nemá úlohu.").format(name=name, column=i.column)
                )
    return out


def new_key(name: str, existing: set[str]) -> str:
    """Klíč nové dimenze ze jména (slug), jedinečný."""
    base = tasks.slug(name) or "dimenze"
    key, n = base, 2
    while key in existing:
        key, n = f"{base}-{n}", n + 1
    return key


# --- vyšetření ------------------------------------------------------------------


def visit_values(rows_by_task: dict[str, pd.DataFrame]) -> dict[str, dict[str, float]]:
    """Hodnoty feature po úlohách; víc nahrávek téže úlohy = průměr po sloupcích."""
    out: dict[str, dict[str, float]] = {}
    for task, frame in rows_by_task.items():
        values: dict[str, float] = {}
        for column in frame.columns:
            if not is_feature_column(str(column)):
                continue
            nums = pd.to_numeric(frame[column], errors="coerce").dropna()
            if len(nums):
                values[str(column)] = float(nums.mean())
        out[contract.canonical_task(task)] = values
    return out


@dataclass(slots=True)
class ItemResult:
    item: Item
    task: str
    value: float | None
    score: Score | None
    reason: str = ""  # proč bez skóre; prázdné = v pořádku
    # (verze feature u pacienta, u kontrol normy), když se liší; jinak None
    versions: tuple[str, str] | None = None
    group: str = ""  # název dimenze, ze které položka je (štítek ve stromu podle úloh)

    @property
    def band(self) -> str:
        return self.score.band if self.score else ""


MIN_REFERENCE = 5  # pod tolik úplných kontrol se rozdělení dimenze bere i z neúplných


@dataclass(slots=True)
class DimensionResult:
    dimension: Dimension
    score: float | None  # SD od kontrol (kladné = horší), viz docstring modulu; None = bez dat
    items: list[ItemResult]
    reason: str = ""  # proč dimenze chybí; prázdné = má skóre
    raw: float | None = None  # prostý průměr z-skóre položek před standardizací
    percentile: float | None = None  # podíl kontrol, které jsou na tom lépe nebo stejně
    control_sd: float | None = None  # SD prostého průměru u kontrol; None = nešlo spočítat
    n_controls: int = 0  # kolik kontrol rozdělení dimenze dalo

    @property
    def band(self) -> str:
        return band(self.score) if self.score is not None else ""

    @property
    def scored(self) -> list[ItemResult]:
        return [i for i in self.items if i.score is not None]

    @property
    def side(self) -> int:
        """Strana odchylky u dimenze ze samých položek `both`: 1 nad kontrolami,
        -1 pod nimi, 0 když se položky neshodnou nebo směr není `both`."""
        scored = self.scored
        if not scored or any(i.item.direction != BOTH for i in scored):
            return 0
        signs = {1 if i.score.signed_z >= 0 else -1 for i in scored}
        return signs.pop() if len(signs) == 1 else 0

    @property
    def shown(self) -> bool:
        return self.score is not None


@dataclass(slots=True)
class Evaluation:
    results: list[DimensionResult]
    selections: dict[str, Selection]  # úloha → vybrané kontroly

    @property
    def shown(self) -> list[DimensionResult]:
        return [r for r in self.results if r.shown]

    @property
    def missing(self) -> list[DimensionResult]:
        return [r for r in self.results if not r.shown]

    @property
    def version_changes(self) -> dict[tuple[str, str], tuple[str, str]]:
        """(úloha, feature) -> (verze u pacienta, v normě) u položek s jinou verzí."""
        return {
            (i.task, i.item.feature): i.versions
            for r in self.results
            for i in r.items
            if i.versions is not None
        }


def _task_label(task: str) -> str:
    return tasks.label(task)


def _item_tasks(item: Item, values: dict[str, dict[str, float | None]]) -> list[str]:
    """Úlohy vyšetření, ze kterých položka bere hodnotu: úlohy knihovny v pořadí položky,
    pak vlastní úlohy, které se počítají jako některá z nich."""
    present = [t for t in item.tasks if t in values]
    custom = sorted(
        (t for t in values if tasks.is_custom(t) and tasks.base_task(t) in item.tasks),
        key=tasks.task_order,
    )
    return present + custom


def _reference(items: list[ItemResult], selections: dict[str, Selection]) -> pd.Series:
    """Prostý průměr z-skóre týchž položek u každé kontroly (index = osoba)."""
    columns = {
        f"{i.task}:{i.item.column}": selections[i.task].control_z(
            i.item.column, direction=i.item.direction, log=i.item.log
        )
        for i in items
        if i.score is not None
    }
    table = pd.DataFrame(columns)
    if table.empty:
        return pd.Series(dtype=float)
    complete = table.dropna()
    if len(complete) >= MIN_REFERENCE:
        return complete.mean(axis=1)
    return table.dropna(how="all").mean(axis=1)


def _changed(
    item: Item, task: str, versions: dict[str, dict[str, str]] | None, norm: Norm
) -> tuple[str, str] | None:
    """(verze u pacienta, v normě), když se feature položky počítala jinou verzí."""
    if not versions:
        return None
    patient = versions.get(task, {}).get(item.feature)
    control = norm.info.feature_versions.get(task, {}).get(item.feature)
    if patient and control and patient != control:
        return patient, control
    return None


def _dimension_result(
    dim: Dimension, items: list[ItemResult], reference: pd.Series
) -> DimensionResult:
    zs = [i.score.z for i in items if i.score is not None]
    raw = sum(zs) / len(zs)
    result = DimensionResult(dim, raw, items, raw=raw)
    if len(reference) < 2:
        return result
    sd = float(reference.std(ddof=1))
    if not sd > 0:
        return result
    result.score = (raw - float(reference.mean())) / sd
    result.percentile = 100.0 * float((reference <= raw).mean())
    result.control_sd = sd
    result.n_controls = int(len(reference))
    return result


def evaluate(
    dimensions: list[Dimension],
    rows_by_task: dict[str, pd.DataFrame],
    norm: Norm,
    *,
    age: float | None = None,
    sex: str = "",
    window: int | None = DEFAULT_WINDOW,
    same_sex: bool = False,
    versions: dict[str, dict[str, str]] | None = None,
) -> Evaluation:
    """Skóre dimenzí jednoho vyšetření proti normě.

    `window` None = bez věkového omezení. Položka úlohy, kterou vyšetření
    nemá, se vynechá bez výčitek; položka, kterou nemá norma, dostane důvod.
    `versions` jsou verze feature běhů pacienta po úlohách (`Visit.versions_by_task`);
    položka s jinou verzí než u kontrol normy dostane `ItemResult.versions`,
    skóre se počítá dál.
    """
    values = visit_values(rows_by_task)
    sex = meta.parse_sex(sex) if sex else ""
    selections: dict[str, Selection] = {}
    needed = {t for d in dimensions for t in d.tasks}
    for task in sorted(values, key=tasks.task_order):
        if (task in needed or tasks.base_task(task) in needed) and task in norm.tasks:
            selections[task] = norm.select(task, age=age, sex=sex, window=window, same_sex=same_sex)

    results: list[DimensionResult] = []
    for dim in dimensions:
        items: list[ItemResult] = []
        for item in dim.items:
            for task in _item_tasks(item, values):
                value = values[task].get(item.column)
                if task not in selections:
                    items.append(
                        ItemResult(
                            item,
                            task,
                            value,
                            None,
                            tr("norma nemá úlohu {task}").format(task=_task_label(task)),
                        )
                    )
                    continue
                if value is None or not math.isfinite(value):
                    items.append(ItemResult(item, task, None, None, tr("hodnota chybí")))
                    continue
                score = selections[task].score(
                    item.column, value, direction=item.direction, log=item.log
                )
                reason = "" if score else tr("norma nemá pro tento sloupec dost kontrol")
                items.append(
                    ItemResult(
                        item, task, value, score, reason, _changed(item, task, versions, norm)
                    )
                )
        for found in items:
            found.group = dim.display_name
        if any(i.score is not None for i in items):
            results.append(_dimension_result(dim, items, _reference(items, selections)))
            continue
        if items:
            # vyšetření úlohu má, ale norma nebo tabulka ne: důvod z položky
            if all(i.reason == tr("hodnota chybí") for i in items):
                reason = tr("v tabulce chybí hodnoty")  # jiný protokol než dimenze čeká
            else:
                reason = items[0].reason or tr("bez dat")
        else:
            needed = [t for t in dim.tasks if t not in values]
            reason = (
                tr("potřebuje úlohu {tasks}").format(
                    tasks=tr(" nebo ").join(_task_label(t) for t in needed)
                )
                if needed
                else tr("bez dat")
            )
        results.append(DimensionResult(dim, None, items, reason))
    return Evaluation(results, selections)


LANGUAGE_PREFIX = "linguistic."  # doména jazykových feature; monolog má pro ně vlastní osu
SPLIT_TASK = "spontaneous"


def task_axis(task: str, column: str) -> tuple[str, str]:
    """Osa pavouka podle úloh: (klíč, název). Spontánní řeč (i vlastní úloha nad ní) se dělí
    na akustiku a jazyk podle domény feature, ostatní úlohy mají jednu osu."""
    label = tasks.label(task)
    if tasks.base_task(task) != SPLIT_TASK:
        return f"task:{task}", label
    if column.startswith(LANGUAGE_PREFIX):
        return f"task:{task}:language", tr("{task} · jazyk").format(task=label)
    return f"task:{task}:acoustic", tr("{task} · akustika").format(task=label)


TaskItems = dict[str, list[Item]]  # úloha knihovny → položky její osy


def parse_task_items(data: dict[str, Any]) -> TaskItems:
    if int(data.get("format", 1)) > DIMENSIONS_FORMAT:
        raise ValueError("definice os podle úloh je z novější verze aplikace")
    out: TaskItems = {}
    for entry in data.get("tasks") or []:
        task = str(entry["task"])
        out[task] = [_parse_item({**i, "tasks": [task]}) for i in entry.get("items") or []]
    return out


def load_task_items(path: Path | None = None) -> TaskItems:
    """Položky os pavouka podle úloh; bez cesty přibalené `assets/task_axes.yaml`."""
    if path is None:
        text = (resources.files("speechscope_app") / "assets" / "task_axes.yaml").read_text(
            encoding="utf-8"
        )
    else:
        text = path.read_text(encoding="utf-8")
    return parse_task_items(yaml.safe_load(text) or {})


def load_effective_task_items(path: Path | None) -> tuple[TaskItems, str]:
    """Vlastní soubor v datech aplikace (ruční úprava), jinak přibalené; s chybou čtení."""
    if path is not None and path.is_file():
        try:
            return load_task_items(path), ""
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
            return load_task_items(), str(exc)
    return load_task_items(), ""


def task_items_from_dimensions(dimensions: list[Dimension]) -> TaskItems:
    """Osy podle úloh odvozené z dimenzí: každá položka jde do os svých úloh, jednou.

    Tak se osy skládaly do 20. 12. 2026; slouží jako záloha a testům."""
    out: TaskItems = {}
    for dim in dimensions:
        for item in dim.items:
            if not item.enabled:
                continue
            for task in item.tasks:
                rows = out.setdefault(task, [])
                if all(i.column != item.column for i in rows):
                    rows.append(replace(item, tasks=(task,)))
    return out


def evaluate_tasks(
    task_items: TaskItems,
    rows_by_task: dict[str, pd.DataFrame],
    norm: Norm,
    *,
    dimensions: list[Dimension] | None = None,
    age: float | None = None,
    sex: str = "",
    window: int | None = DEFAULT_WINDOW,
    same_sex: bool = False,
    versions: dict[str, dict[str, str]] | None = None,
) -> Evaluation:
    """Skóre os pavouka podle úloh (od 20. 12. 2026 z vlastního seznamu feature úlohy).

    Osa je úloha vyšetření (`task_axis`: spontánní řeč má dvě, akustiku a jazyk; vlastní
    úloha bere položky své základní úlohy a má vlastní osu), skóre osy se počítá stejně
    jako u dimenze. `dimensions` jen doplní položce štítek dimenze, ve které také je
    (`ItemResult.group`), pro strom.
    """
    axes: dict[str, Dimension] = {}
    for task in sorted(rows_by_task, key=tasks.task_order):
        for item in task_items.get(tasks.base_task(task), []):
            if not item.enabled:
                continue
            key, name = task_axis(task, item.column)
            axes.setdefault(key, Dimension(key, name, [])).items.append(
                replace(item, tasks=(task,))
            )
    ordered = sorted(axes.values(), key=lambda d: int(d.key.endswith(":language")))
    ordered.sort(key=lambda d: tasks.task_order(d.items[0].tasks[0]))
    evaluation = evaluate(
        ordered,
        rows_by_task,
        norm,
        age=age,
        sex=sex,
        window=window,
        same_sex=same_sex,
        versions=versions,
    )
    labels: dict[tuple[str, str], str] = {}
    for dim in dimensions or []:
        for item in dim.items:
            for task in item.tasks:
                labels.setdefault((task, item.column), dim.display_name)
    for result in evaluation.results:
        for found in result.items:
            found.group = labels.get((tasks.base_task(found.task), found.item.column), "")
    return evaluation


# --- osy podle úloh v editoru (stránka Dimenze, přepínač Úlohy) --------------------------------


def task_items_to_dimensions(task_items: TaskItems) -> list[Dimension]:
    """Osy podle úloh jako seznam „dimenzí“ pro editor: jedna na úlohu knihovny (i prázdná),
    klíč = úloha, název = její popisek."""
    order = sorted({*contract.TASKS, *task_items}, key=tasks.task_order)  # jako osy pavouka
    return [
        Dimension(
            task,
            tasks.label(task),
            [
                Item(i.column, (task,), i.direction, i.log, i.enabled)
                for i in task_items.get(task, [])
            ],
        )
        for task in order
    ]


def dimensions_to_task_items(dimensions: list[Dimension]) -> TaskItems:
    return {
        d.key: [Item(i.column, (d.key,), i.direction, i.log, i.enabled) for i in d.items]
        for d in dimensions
    }


def dump_task_items(task_items: TaskItems) -> dict[str, Any]:
    """Tvar souboru `task_axes.yaml`."""
    out: list[dict[str, Any]] = []
    for task, rows in task_items.items():
        items = []
        for i in rows:
            item: dict[str, Any] = {"column": i.column, "direction": DIRECTION_NAMES[i.direction]}
            if i.log:
                item["log"] = True
            if not i.enabled:
                item["enabled"] = False
            items.append(item)
        out.append({"task": task, "items": items})
    return {"format": DIMENSIONS_FORMAT, "tasks": out}


def dumps_task_items(task_items: TaskItems) -> str:
    header = (
        "# Položky os pavouka podle úloh (SpeechScope, stránka Dimenze › Úlohy).\n"
        "# direction: higher = vyšší je horší, lower = nižší je horší, both = obojí.\n"
    )
    return header + yaml.safe_dump(dump_task_items(task_items), allow_unicode=True, sort_keys=False)


def save_task_items(path: Path, task_items: TaskItems) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(dumps_task_items(task_items), encoding="utf-8")
    tmp.replace(path)


def task_axis_names(task_items: TaskItems) -> list[str]:
    """Názvy os pavouka podle úloh, které ze seznamu vzniknou (zapnuté položky)."""
    names: list[str] = []
    for task in sorted(task_items, key=tasks.task_order):
        for item in task_items[task]:
            if item.enabled:
                name = task_axis(task, item.column)[1]
                if name not in names:
                    names.append(name)
    return names
