"""Uživatelské nastavení aplikace přes QSettings.

Na Windows končí v registru pod HKCU\\Software\\SAMI\\SpeechScopeApp.
Protokoly se drží jako soubory zvlášť (viz `protocol.py`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, QStandardPaths

from .. import i18n
from . import library

ORG = "SAMI"
APP = "SpeechScopeApp"


def documents_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return Path(base or Path.home())


def app_data_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(base or (Path.home() / ".speechscope-app"))


def install_dir() -> Path | None:
    """Složka, kam je zabalená aplikace nainstalovaná (vedle SpeechScope.exe).

    Instalátor ji dává do `%LOCALAPPDATA%\\Programs\\SpeechScope`, takže je
    zapisovatelná bez správce. Při vývoji (nezabaleno) `None`.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return None


def default_models_dir() -> Path:
    """Návrh složky modelů: vedle nainstalované aplikace (`models`), aby ji
    uživatel viděl a mohl přesunout; při vývoji v AppData. Starší instalace
    s modely už v AppData je používá dál, dokud si uživatel nevybere jinak."""
    legacy = app_data_dir() / "models"
    base = install_dir()
    if base is None:
        return legacy
    proposed = base / "models"
    if legacy.is_dir() and any(legacy.iterdir()) and not proposed.is_dir():
        return legacy
    return proposed


class AppSettings:
    def __init__(self, path: Path | None = None) -> None:
        """Bez `path` registr uživatele; s `path` INI soubor (testy, snímky).

        `QSettings.setDefaultFormat` na konstruktor `QSettings(org, app)`
        nepůsobí, proto explicitní soubor: jinak testy přepisují skutečné
        nastavení uživatele.
        """
        if path is None:
            self._q = QSettings(ORG, APP)
        else:
            self._q = QSettings(str(path), QSettings.Format.IniFormat)
        #: Přepínač `--fake` platí jen pro tento běh; do nastavení se neukládá,
        #: aby po kouřovém testu zabalené aplikace nezůstala falešná knihovna
        #: zapnutá natrvalo.
        self.fake_override: bool | None = None

    # --- knihovna -------------------------------------------------------------

    @property
    def library_command(self) -> list[str] | None:
        raw = self._q.value("library/command", "")
        if raw:
            try:
                value = json.loads(raw)
                if isinstance(value, list) and value:
                    return library.with_launcher([str(v) for v in value])
            except json.JSONDecodeError:
                pass
        return library.find_default_command()

    @library_command.setter
    def library_command(self, value: list[str] | None) -> None:
        self._q.setValue("library/command", json.dumps(value) if value else "")

    @property
    def use_fake_library(self) -> bool:
        from . import edition

        if edition.packaged() == edition.FREE:
            return False  # instalace Free falešnou knihovnu ani její fixtury neobsahuje
        if self.fake_override is not None:
            return self.fake_override
        return self._q.value("library/use_fake", False, type=bool)

    @use_fake_library.setter
    def use_fake_library(self, value: bool) -> None:
        self._q.setValue("library/use_fake", bool(value))

    def effective_command(self) -> list[str] | None:
        if self.use_fake_library:
            return library.fake_command()
        return self.library_command

    @property
    def models_dir(self) -> Path:
        raw = self._q.value("library/models_dir", "")
        return Path(raw) if raw else default_models_dir()

    @models_dir.setter
    def models_dir(self, value: Path) -> None:
        self._q.setValue("library/models_dir", str(value))

    # --- práce ----------------------------------------------------------------

    @property
    def work_root(self) -> Path:
        """Kam jdou výstupy a mezivýsledky. Do složky s nahrávkami nikdy."""
        raw = self._q.value("work/root", "")
        return Path(raw) if raw else documents_dir() / "SpeechScope"

    @work_root.setter
    def work_root(self, value: Path) -> None:
        self._q.setValue("work/root", str(value))

    @property
    def last_input_dir(self) -> Path | None:
        raw = self._q.value("work/last_input", "")
        return Path(raw) if raw else None

    @last_input_dir.setter
    def last_input_dir(self, value: Path) -> None:
        self._q.setValue("work/last_input", str(value))

    @property
    def last_language(self) -> str:
        return str(self._q.value("work/last_language", "cs"))

    @last_language.setter
    def last_language(self, value: str) -> None:
        self._q.setValue("work/last_language", value)

    @property
    def last_protocol(self) -> str:
        return str(self._q.value("work/last_protocol", ""))

    @last_protocol.setter
    def last_protocol(self, value: str) -> None:
        self._q.setValue("work/last_protocol", value)

    # --- UI -------------------------------------------------------------------

    @property
    def ui_language(self) -> str:
        """Jazyk aplikace: kód (`cs`, `en`), prázdné = podle systému.

        Bez uložené volby angličtina: klinika mimo Česko ji čeká a Čech
        si češtinu přepne v Nastavení jednou.
        """
        raw = self._q.value("ui/language", None)
        return "en" if raw is None else str(raw)

    @ui_language.setter
    def ui_language(self, value: str) -> None:
        self._q.setValue("ui/language", value)

    @property
    def font_scale(self) -> str:
        """Velikost písma: `small`, `normal`, `large`, `largest` (násobky v `theme.FONT_SCALES`)."""
        raw = str(self._q.value("ui/font_scale", "normal") or "normal")
        return raw if raw in ("small", "normal", "large", "largest") else "normal"

    @font_scale.setter
    def font_scale(self, value: str) -> None:
        self._q.setValue("ui/font_scale", value)

    @property
    def advanced(self) -> bool:
        """Rozšířený režim pro výzkumníky: strom feature a všechny parametry.
        Ve Free edici neexistuje (`edition.allows_advanced`), uložená volba se nepoužije."""
        from . import edition

        return edition.allows_advanced() and self._q.value("ui/advanced", False, type=bool)

    @advanced.setter
    def advanced(self, value: bool) -> None:
        self._q.setValue("ui/advanced", bool(value))

    @property
    def history_filter(self) -> str:
        """Skupina v historii Výpočtu a Výsledků: analysis (výchozí), assessment, norm."""
        raw = str(self._q.value("ui/history_filter", "analysis") or "analysis")
        return raw if raw in ("analysis", "assessment", "norm") else "analysis"

    @history_filter.setter
    def history_filter(self, value: str) -> None:
        self._q.setValue("ui/history_filter", value)

    @property
    def spider_orientation(self) -> str:
        """Pavouk na Hodnocení: outward (patologie ven, výchozí od 29. 10. 2026) nebo inward."""
        raw = str(self._q.value("ui/spider_orientation", "outward") or "outward")
        return raw if raw in ("inward", "outward") else "outward"

    @spider_orientation.setter
    def spider_orientation(self, value: str) -> None:
        self._q.setValue("ui/spider_orientation", value)

    @property
    def trend_scale(self) -> str:
        """Měřítko Vývoje v čase na Pacientech: sd (proti normě, výchozí) nebo values."""
        raw = str(self._q.value("ui/trend_scale", "sd") or "sd")
        return raw if raw in ("sd", "values") else "sd"

    @trend_scale.setter
    def trend_scale(self, value: str) -> None:
        self._q.setValue("ui/trend_scale", value)

    @property
    def spider_group(self) -> str:
        """Pavouk a strom vyšetření na Pacientech: dimensions (výchozí) nebo tasks."""
        raw = str(self._q.value("ui/spider_group", "dimensions") or "dimensions")
        return raw if raw in ("dimensions", "tasks") else "dimensions"

    @spider_group.setter
    def spider_group(self, value: str) -> None:
        self._q.setValue("ui/spider_group", value)

    @property
    def compare_sort(self) -> str:
        """Řazení tabulky Porovnání: effect (podle rozdílu, výchozí) nebo feature."""
        raw = str(self._q.value("ui/compare_sort", "effect") or "effect")
        return raw if raw in ("effect", "feature") else "effect"

    @compare_sort.setter
    def compare_sort(self, value: str) -> None:
        self._q.setValue("ui/compare_sort", value)

    @property
    def trend_form(self) -> str:
        """Podoba Vývoje v čase: charts (výchozí, přehled + grafy) nebo spider (překryv)."""
        raw = str(self._q.value("ui/trend_form", "charts") or "charts")
        return raw if raw in ("spider", "charts") else "charts"

    @trend_form.setter
    def trend_form(self, value: str) -> None:
        self._q.setValue("ui/trend_form", value)

    @property
    def sidebar_collapsed(self) -> bool:
        """Levá lišta sbalená na ikony (Ctrl+B)."""
        return str(self._q.value("ui/sidebar_collapsed", "false")).lower() in ("true", "1")

    @sidebar_collapsed.setter
    def sidebar_collapsed(self, value: bool) -> None:
        self._q.setValue("ui/sidebar_collapsed", "true" if value else "false")

    def _json_list(self, key: str) -> list[str] | None:
        raw = self._q.value(key, "")
        if not raw:
            return None
        try:
            data = json.loads(str(raw))
        except ValueError:
            return None
        return [str(x) for x in data] if isinstance(data, list) else None

    @property
    def trend_dims(self) -> list[str] | None:
        """Dimenze s grafem ve Vývoji (SD); None = výchozí (hraniční a mimo normu)."""
        return self._json_list("ui/trend_dims")

    @trend_dims.setter
    def trend_dims(self, value: list[str] | None) -> None:
        self._q.setValue("ui/trend_dims", json.dumps(value) if value is not None else "")

    @property
    def trend_items(self) -> list[str] | None:
        """Položky s grafem ve Vývoji (Hodnoty); None = výchozí (největší změna)."""
        return self._json_list("ui/trend_items")

    @trend_items.setter
    def trend_items(self, value: list[str] | None) -> None:
        self._q.setValue("ui/trend_items", json.dumps(value) if value is not None else "")

    @property
    def report_options(self) -> dict[str, Any]:
        """Volby PDF zprávy z hodnocení (`backend.report.ReportOptions.to_dict`)."""
        try:
            data = json.loads(str(self._q.value("ui/report_options", "") or "{}"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @report_options.setter
    def report_options(self, value: dict[str, Any]) -> None:
        self._q.setValue("ui/report_options", json.dumps(value))

    @property
    def norm_choice(self) -> str:
        """Norma na Pacientech: cesta ke složce normy, „none“ = žádná, prázdné = první."""
        return str(self._q.value("ui/norm", "") or "")

    @norm_choice.setter
    def norm_choice(self, value: str) -> None:
        self._q.setValue("ui/norm", value)

    @property
    def eval_window(self) -> int:
        """Výchozí věkové okno kontrol na Pacientech: ±n let, 0 = bez omezení."""
        try:
            return int(self._q.value("ui/eval_window", 5))
        except (TypeError, ValueError):
            return 5

    @eval_window.setter
    def eval_window(self, value: int) -> None:
        self._q.setValue("ui/eval_window", int(value))

    @property
    def eval_same_sex(self) -> bool:
        raw = self._q.value("ui/eval_same_sex", True)
        return str(raw).lower() in ("true", "1")

    @eval_same_sex.setter
    def eval_same_sex(self, value: bool) -> None:
        self._q.setValue("ui/eval_same_sex", bool(value))

    def protocols_dir(self) -> Path:
        return app_data_dir() / "protocols"

    def norms_dir(self) -> Path:
        """Vlastní normy zdravých kontrol (složka na normu), vedle protokolů."""
        return app_data_dir() / "norms"

    def assessments_dir(self) -> Path:
        """Plány rozpracovaných hodnocení a starší JSONy hodnocení (před katalogem)."""
        return app_data_dir() / "assessments"

    def catalog_path(self) -> Path:
        """Katalog SQLite: pacienti, hodnocení a index běhů (`backend/catalog.py`)."""
        return app_data_dir() / "catalog.sqlite"

    def quality_file(self) -> Path:
        """Vlastní prahy kontroly kvality (`backend/quality.py`); bez souboru platí přibalené."""
        return app_data_dir() / "quality.yaml"

    def startup_log(self) -> Path:
        """Časy startu aplikace (`backend/startup_log.py`), jde i do diagnostiky."""
        return app_data_dir() / "startup.log"

    def error_log(self) -> Path:
        """Neošetřené chyby aplikace (`backend/error_log.py`), jde i do diagnostiky."""
        return app_data_dir() / "errors.log"

    def dimensions_file(self) -> Path:
        """Vlastní dimenze ze stránky Dimenze; bez souboru platí přibalené."""
        return app_data_dir() / "dimensions.yaml"

    def task_axes_file(self) -> Path:
        """Vlastní položky os pavouka podle úloh (ruční úprava); bez souboru přibalené."""
        return app_data_dir() / "task_axes.yaml"

    def tasks_file(self) -> Path:
        """Vlastní úlohy uživatele (`backend/tasks.py`), vedle protokolů a norem."""
        return app_data_dir() / "tasks.json"

    # --- statistika běhů --------------------------------------------------------

    def seconds_per_file(self, protocol_slug: str) -> float | None:
        """Střední doba na nahrávku z posledního běhu protokolu, pro odhad času."""
        raw = self._q.value(f"stats/{protocol_slug}/seconds_per_file", "")
        try:
            value = float(raw) if raw not in ("", None) else None
        except (TypeError, ValueError):
            return None
        return value if value and value > 0 else None

    def set_seconds_per_file(self, protocol_slug: str, seconds: float) -> None:
        self._q.setValue(f"stats/{protocol_slug}/seconds_per_file", f"{seconds:.3f}")

    def seconds_per_audio_minute(self, protocol_slug: str) -> float | None:
        """Doba výpočtu na minutu zvuku z posledního běhu; přesnější než na nahrávku,
        když jsou nahrávky různě dlouhé (fonace 5 s, monolog 3 minuty)."""
        raw = self._q.value(f"stats/{protocol_slug}/seconds_per_audio_minute", "")
        try:
            value = float(raw) if raw not in ("", None) else None
        except (TypeError, ValueError):
            return None
        return value if value and value > 0 else None

    def set_seconds_per_audio_minute(self, protocol_slug: str, seconds: float) -> None:
        self._q.setValue(f"stats/{protocol_slug}/seconds_per_audio_minute", f"{seconds:.3f}")

    def make_library(self) -> library.Library | None:
        cmd = self.effective_command()
        if not cmd:
            return None
        return library.Library(cmd, models_dir=self.models_dir, lang=i18n.language())
