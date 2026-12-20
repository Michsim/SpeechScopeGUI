"""Feature edice Free (rozhodnuto 20. 12. 2026): stejné jako v hodnocení pacienta.

Tedy feature položek přibalených dimenzí (`assets/dimensions.yaml`) a os úloh
(`assets/task_axes.yaml`), vždy jen u úlohy, ze které se v hodnocení berou; k tomu u fonace
jitter, shimmer a HNR (`acoustic.quality.perturbation`) a u všech úloh kontrola kvality
nahrávky. Seznam se tedy mění s přibalenými YAML, vlastní úpravy dimenzí ho nemění.

Zatím to hlídá jen GUI (`Library.features` ve Free vrací jen tyto feature a běh je posílá
knihovně jmenovitě); až bude edice v knihovně, tenhle modul nahradí její katalog.
"""

from __future__ import annotations

from functools import lru_cache

from .. import contract

EXTRA: dict[str, tuple[str, ...]] = {"phonation": ("acoustic.quality.perturbation",)}


@lru_cache(maxsize=1)
def by_task() -> dict[str, frozenset[str]]:
    """Úloha knihovny → jména feature, které Free u té úlohy počítá."""
    from . import dimensions, quality

    out: dict[str, set[str]] = {task: set() for task in contract.TASKS}
    for dimension in dimensions.load_dimensions():
        for item in dimension.items:
            for task in item.tasks:
                out.setdefault(task, set()).add(item.feature)
    for task, items in dimensions.load_task_items().items():
        for item in items:
            out.setdefault(task, set()).add(item.feature)
    for task, names in EXTRA.items():
        out.setdefault(task, set()).update(names)
    for task in list(out):
        out[task].update(quality.quality_features(task))
    return {task: frozenset(names) for task, names in out.items()}


def allowed(name: str, task: str | None = None) -> bool:
    """Je feature ve Free? S úlohou jen u ní, bez úlohy u kterékoli."""
    table = by_task()
    if task is not None:
        return name in table.get(task, frozenset())
    return any(name in names for names in table.values())
