"""Dialog Zpráva PDF: podoba zprávy, co přidat, jazyk, pracoviště (20. 12. 2026).

Otevírá se z hlavičky pacienta na stránce Pacienti. Volby se pamatují pro příště
(`AppSettings.report_options`); soubor a jeho umístění vybere až Uložit PDF….
Mockup https://claude.ai/artifact/8tsahpopFEQ3pfJvZnmjnC.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from .. import i18n
from ..backend.report import ReportOptions
from ..i18n import tr
from . import theme
from .widgets.inputs import Segmented


class ReportDialog(QDialog):
    def __init__(
        self,
        options: ReportOptions,
        *,
        title: str = "",
        has_norm: bool = True,
        visits: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        """`visits` = vyšetření pacienta s datem (vývoj v čase jde od dvou a jen s normou)."""
        super().__init__(parent)
        self.setWindowTitle(
            tr("Zpráva PDF · {title}").format(title=title) if title else tr("Zpráva PDF")
        )
        self.setMinimumWidth(520)
        self._options = options
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)

        self._forms = {tr("Podrobná"): True, tr("Stručná (1 strana)"): False}
        self.form_switch = Segmented(list(self._forms))
        self.form_switch.set_current(
            next(text for text, value in self._forms.items() if value == options.detailed)
        )
        self.form_switch.currentChanged.connect(lambda _value: self._update())
        form.addRow(tr("Podoba"), self.form_switch)

        self._groups = {tr("dimenzí řeči"): "dimensions", tr("úloh"): "tasks"}
        self.group_switch = Segmented(list(self._groups))
        self.group_switch.set_current(
            next(
                text
                for text, value in self._groups.items()
                if value == (options.group if has_norm else "dimensions")
            )
        )
        self.group_switch.setEnabled(has_norm)
        if not has_norm:
            self.group_switch.setToolTip(tr("Bez normy je zpráva vždy po dimenzích řeči."))
        form.addRow(tr("Zpráva podle"), self.group_switch)

        add = QVBoxLayout()
        add.setSpacing(6)
        self.all_items = QCheckBox(tr("všechny položky, i v normě"))
        self.all_items.setChecked(options.all_items)
        add.addWidget(self.all_items)
        self.trend = QCheckBox(tr("vývoj v čase"))
        self._trend_possible = has_norm and visits >= 2
        if self._trend_possible:
            self.trend.setText(tr("vývoj v čase (pacient má {n} vyšetření)").format(n=visits))
            self.trend.setChecked(options.trend)
        else:
            self.trend.setEnabled(False)
            self.trend.setToolTip(tr("Vývoj v čase potřebuje normu a aspoň dvě vyšetření s datem."))
        add.addWidget(self.trend)
        form.addRow(tr("Přidat"), add)

        self._patient = {tr("označení z aplikace"): True, tr("bez označení"): False}
        self.patient_switch = Segmented(list(self._patient))
        self.patient_switch.set_current(
            next(text for text, value in self._patient.items() if value == options.show_patient)
        )
        form.addRow(tr("Pacient ve zprávě"), self.patient_switch)

        self._languages = {i18n.LANGUAGE_NAMES.get(code, code): code for code in i18n.available()}
        chosen = options.language or i18n.language()
        self.language_switch = Segmented(list(self._languages))
        self.language_switch.set_current(
            next(
                (text for text, code in self._languages.items() if code == chosen),
                next(iter(self._languages)),
            )
        )
        form.addRow(tr("Jazyk zprávy"), self.language_switch)

        self.workplace = QLineEdit(options.workplace)
        self.workplace.setPlaceholderText(tr("název pracoviště do hlavičky"))
        form.addRow(tr("Pracoviště"), self.workplace)
        self.examiner = QLineEdit(options.examiner)
        form.addRow(tr("Vyšetřil(a)"), self.examiner)
        layout.addLayout(form)

        self.hint = QLabel("")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        if not has_norm:
            self.hint.setText(
                tr("Bez normy bude ve zprávě jen tabulka hodnot položek, bez pavouka a pásem.")
            )
        self.hint.setVisible(bool(self.hint.text()))
        layout.addWidget(self.hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_btn.setText(tr("Uložit PDF…"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Storno"))
        theme.set_role(self.save_btn, "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._has_norm = has_norm
        self._update()

    def _update(self) -> None:
        """Položky dimenzí v normě jsou jen v podrobné zprávě s normou."""
        detailed = self._forms[self.form_switch.current()]
        self.all_items.setEnabled(detailed and self._has_norm)

    def options(self) -> ReportOptions:
        """Volby z dialogu; vývoj v čase, který teď nejde, si drží dřívější volbu."""
        return ReportOptions(
            detailed=self._forms[self.form_switch.current()],
            all_items=self.all_items.isChecked(),
            group=self._groups[self.group_switch.current()]
            if self._has_norm
            else self._options.group,
            trend=self.trend.isChecked() if self._trend_possible else self._options.trend,
            show_patient=self._patient[self.patient_switch.current()],
            language=self._languages[self.language_switch.current()],
            workplace=self.workplace.text().strip(),
            examiner=self.examiner.text().strip(),
        )


__all__ = ["ReportDialog"]
