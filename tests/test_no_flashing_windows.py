"""Žádná stránka nesmí při zobrazení probliknout samostatným oknem.

`setVisible(True)` nebo `show()` u widgetu, který ještě nemá rodiče, z něj na okamžik
udělá okno; pak se vloží do stránky a zmizí. Uživatel to vidí jako blikající okna
(20. 12. 2026: Dimenze a Normy). Okno je pryč dřív, než volání skončí, takže se hlídají
události Show u oken a k nálezu se zapíše místo v kódu.
"""

from __future__ import annotations

import traceback
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot
from test_norms import controls_frame

from speechscope_app.backend import norms as norms_mod
from speechscope_app.backend.norms import Norm, NormInfo
from speechscope_app.backend.settings import AppSettings
from speechscope_app.ui.main_window import MainWindow


class ShowWatch(QObject):
    """Zapíše každé zobrazení okna, které není v `allowed`, s místem v kódu aplikace."""

    def __init__(self, allowed: set[int]) -> None:
        super().__init__()
        self.allowed = allowed
        self.shown: list[str] = []

    def eventFilter(self, obj, event) -> bool:  # noqa: ANN001, N802
        if (
            event.type() == QEvent.Type.Show
            and isinstance(obj, QWidget)
            and obj.isWindow()
            and id(obj) not in self.allowed
        ):
            frames = [
                f"{Path(f.filename).name}:{f.lineno}"
                for f in traceback.extract_stack()
                if "speechscope_app" in f.filename
            ]
            self.shown.append(f"{type(obj).__name__} @ {' > '.join(frames[-3:])}")
        return False


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppSettings:
    monkeypatch.setattr(
        "speechscope_app.backend.settings.app_data_dir", lambda: tmp_path / "appdata"
    )
    s = AppSettings(tmp_path / "settings.ini")
    s.use_fake_library = True
    s.models_dir = tmp_path / "models"
    s.work_root = tmp_path / "work"
    s.advanced = True
    return s


def test_pages_do_not_flash_windows(qtbot: QtBot, settings: AppSettings) -> None:
    frame = controls_frame()
    frame["acoustic.recording.duration.total"] = frame["task"].map(
        {"phonation": 8.0, "reading": 40.0}
    )
    frame.loc[0, "acoustic.recording.duration.total"] = 1.5  # kontrola s vadou kvality
    for name in ("kontroly-a", "kontroly-b"):
        path = settings.norms_dir() / name
        Norm(NormInfo(name=name), norms_mod.normalize_controls(frame)).save(path)
        (path / "plan.json").write_text("{}", encoding="utf-8")

    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.show()
    qtbot.wait(50)
    watch = ShowWatch({id(w) for w in QApplication.topLevelWidgets()})
    QApplication.instance().installEventFilter(watch)
    try:
        for row in range(window.nav.count()):
            window.nav.setCurrentRow(row)
            qtbot.wait(20)
        norms = window.norms_page
        for row in range(norms.count()):
            norms.select_row(row) if hasattr(norms, "select_row") else None
            qtbot.wait(10)
        dims = window.dimensions_page
        for mode in ("dimensions", "tasks"):
            dims.set_mode(mode)
            for dim in list(dims.dimensions()):
                dims.select_dimension(dim.key)
    finally:
        QApplication.instance().removeEventFilter(watch)
    assert watch.shown == []
