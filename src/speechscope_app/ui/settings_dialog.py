"""Dialog Nastavení: cesta ke knihovně, modely, pracovní složka, režim."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QWidget,
)

from .. import i18n
from ..backend import edition, library
from ..backend.settings import AppSettings
from ..i18n import tr


def _path_row(edit: QLineEdit, on_browse) -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    btn = QPushButton("…")
    btn.setFixedWidth(32)
    btn.clicked.connect(on_browse)
    layout.addWidget(edit, 1)
    layout.addWidget(btn)
    return row


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Nastavení"))
        self.settings = settings

        form = QFormLayout(self)
        self.library = QLineEdit(" ".join(settings.library_command or []))
        self.library.setPlaceholderText(tr("speechscope.exe z prostředí knihovny"))
        form.addRow(tr("Knihovna SpeechScope"), _path_row(self.library, self._browse_library))

        self.models = QLineEdit(str(settings.models_dir))
        form.addRow(tr("Složka s modely"), _path_row(self.models, self._browse_models))

        self.work = QLineEdit(str(settings.work_root))
        form.addRow(tr("Výstupy a mezivýsledky"), _path_row(self.work, self._browse_work))

        self.advanced = QCheckBox(tr("rozšířený režim (výběr feature a parametrů)"))
        self.advanced.setChecked(settings.advanced)
        if edition.allows_advanced():  # Free rozšířený režim nemá, volba se neukáže
            form.addRow("", self.advanced)
        else:
            self.advanced.hide()

        self.language = QComboBox()
        self.language.addItem(tr("podle systému"), "")
        for code in i18n.available():
            self.language.addItem(i18n.LANGUAGE_NAMES.get(code, code), code)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.ui_language)))
        self.language.setToolTip(tr("Po uložení se aplikace nabídne restartovat."))
        form.addRow(tr("Jazyk aplikace"), self.language)

        self.font_scale = QComboBox()
        for key, label in (
            ("small", tr("malé")),
            ("normal", tr("normální")),
            ("large", tr("větší")),
            ("largest", tr("největší")),
        ):
            self.font_scale.addItem(label, key)
        self.font_scale.setCurrentIndex(max(0, self.font_scale.findData(settings.font_scale)))
        self.font_scale.setToolTip(tr("Platí hned po uložení, bez restartu."))
        form.addRow(tr("Velikost písma"), self.font_scale)

        # prahy kontroly kvality: vlastní dialog, uloží se hned (nezávisle na OK/Storno)
        self.quality_edited = False
        self.quality_btn = QPushButton(tr("Upravit prahy…"))
        self.quality_btn.setToolTip(
            tr("Od kdy je nahrávka podezřelá nebo nepoužitelná (délka, šum, přebuzení).")
        )
        self.quality_btn.clicked.connect(lambda: self._edit_quality())
        form.addRow(tr("Kontrola kvality"), self.quality_btn)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _edit_quality(self) -> None:
        from .quality_dialog import QualityThresholdsDialog

        if QualityThresholdsDialog(self).exec():
            self.quality_edited = True

    def _browse_library(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self, tr("Spustitelný soubor knihovny"), "", tr("speechscope (speechscope*.exe *.py *)")
        )
        if chosen:
            if chosen.endswith(".py"):
                self.library.setText(f"{sys.executable} {chosen}")
            else:
                self.library.setText(chosen)

    def _browse_models(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, tr("Složka s modely"), self.models.text())
        if chosen:
            self.models.setText(chosen)

    def _browse_work(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, tr("Pracovní složka"), self.work.text())
        if chosen:
            self.work.setText(chosen)

    def accept(self) -> None:
        text = self.library.text().strip()
        # výchozí příkaz se neukládá: po přeinstalaci by zůstal starý tvar
        default = " ".join(library.find_default_command() or [])
        self.settings.library_command = text.split() if text and text != default else None
        self.settings.models_dir = Path(self.models.text().strip())
        self.settings.work_root = Path(self.work.text().strip())
        if edition.allows_advanced():  # ve Free se uložená volba nepřepisuje
            self.settings.advanced = self.advanced.isChecked()
        self.settings.ui_language = str(self.language.currentData() or "")
        self.settings.font_scale = str(self.font_scale.currentData() or "normal")
        super().accept()
