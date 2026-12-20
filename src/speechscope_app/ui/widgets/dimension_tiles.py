"""Dlaždice dimenzí na stránce pacienta (podoba D, 20. 12. 2026).

Mockup https://claude.ai/artifact/CTvi3L22uFugaW2xNUvt1Z (D · dlaždice dimenzí): každá
dimenze je dlaždice s názvem, velkým skóre v SD, slovem pásma a malou osou odchylky;
klik dlaždici vybere a stránka pod dlaždicemi ukáže její položky.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import theme
from .dimension_tree import BAND_STRONG, DeviationAxis
from .elided_label import ElidedLabel
from .spider_chart import BAND_COLORS

TILE_MIN = 150  # pod touto šířkou dlaždice jdou dlaždice po dvou místo po čtyřech
TILE_HEIGHT = 104


@dataclass(frozen=True)
class TileInfo:
    key: str
    name: str
    score: float | None  # None = dimenze bez dat
    band: str = ""
    word: str = ""  # „mimo normu“, u dimenze bez dat „bez dat“
    score_text: str = ""
    tooltip: str = ""
    # vývoj v čase: skóre po vyšetřeních místo osy a změna za období pod nimi
    spark: tuple[float | None, ...] = ()
    spark_bands: tuple[str, ...] = ()
    change: str = ""
    change_side: int = 0  # 1 horší (červeně), -1 lepší (zeleně), 0 šedě


class TileSpark(QWidget):
    """Malý průběh skóre dimenze přes vyšetření: pás normy ±1 SD, body barvou pásma."""

    LO, HI = -2.0, 3.4

    def __init__(self, values: tuple[float | None, ...], bands: tuple[str, ...]) -> None:
        super().__init__()
        self.values = values
        self.bands = bands
        self.setFixedHeight(40)
        self.setMinimumWidth(40)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(6, 5, -6, -5)

        def y_of(score: float) -> float:
            clipped = max(self.LO, min(self.HI, score))
            return area.bottom() - (clipped - self.LO) / (self.HI - self.LO) * area.height()

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.OK_SOFT))
        painter.drawRect(QRectF(0, y_of(1.0), self.width(), y_of(-1.0) - y_of(1.0)))
        pen = QPen(QColor(theme.MUTED))
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(0, y_of(0.0)), QPointF(self.width(), y_of(0.0)))
        count = len(self.values)
        step = area.width() / max(1, count - 1)
        points = [
            (QPointF(area.left() + i * step, y_of(v)), self.bands[i] if i < len(self.bands) else "")
            for i, v in enumerate(self.values)
            if v is not None
        ]
        painter.setPen(QPen(QColor(theme.TEXT), 1.5))
        for (a, _ba), (b, _bb) in zip(points, points[1:], strict=False):
            painter.drawLine(a, b)
        painter.setPen(Qt.PenStyle.NoPen)
        for index, (point, band) in enumerate(points):
            painter.setBrush(QColor(BAND_COLORS.get(band, theme.NEUTRAL)))
            radius = 4.5 if index == len(points) - 1 else 3.5
            painter.drawEllipse(point, radius, radius)
        painter.end()


class DimensionTile(QPushButton):
    """Jedna dimenze: název, skóre a pásmo, osa odchylky. Zaškrtnutá = vybraná."""

    def __init__(self, info: TileInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.info = info
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(TILE_HEIGHT + (48 if info.spark else 0))
        self.setToolTip(info.tooltip)
        self.setAccessibleName(f"{info.name} {info.score_text} {info.word}".strip())
        self.setStyleSheet(
            f"DimensionTile {{ background: {theme.CARD}; border: 1px solid {theme.BORDER};"
            " border-radius: 10px; text-align: left; }"
            f"DimensionTile:hover {{ border-color: {theme.ACCENT}; }}"
            f"DimensionTile:checked {{ border: 2px solid {theme.ACCENT};"
            f" background: {theme.CARD}; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        color = BAND_STRONG.get(info.band, theme.MUTED)
        self.name = ElidedLabel(info.name)
        self.name.setStyleSheet("font-weight: 600; background: transparent;")
        layout.addWidget(self.name)
        self.score = QLabel(info.score_text or "–")
        self.score.setStyleSheet(
            f"font-size: 17pt; font-weight: 700; color: {color}; background: transparent;"
        )
        layout.addWidget(self.score)
        self.word = ElidedLabel(info.word)
        self.word.setStyleSheet(f"color: {color}; background: transparent;")
        if info.score is not None:
            # skóre a slovo vedle sebe, pod nimi osa
            row = QWidget()
            row.setStyleSheet("background: transparent;")
            grid = QGridLayout(row)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(8)
            grid.addWidget(self.score, 0, 0)
            grid.addWidget(self.word, 0, 1, Qt.AlignmentFlag.AlignBottom)
            grid.setColumnStretch(1, 1)
            layout.addWidget(row)
            self.axis: DeviationAxis | None = None
            if info.spark:
                self.spark = TileSpark(info.spark, info.spark_bands)
                layout.addWidget(self.spark)
                self.change = ElidedLabel(info.change)
                side = {1: theme.MISSING, -1: theme.OK}.get(info.change_side, theme.MUTED)
                self.change.setStyleSheet(f"color: {side}; background: transparent;")
                layout.addWidget(self.change)
            else:
                self.axis = DeviationAxis(info.score, info.band)
                self.axis.setMinimumWidth(40)
                self.axis.setFixedHeight(18)
                layout.addWidget(self.axis)
        else:
            self.axis = None
            layout.addWidget(self.word)
        for child in self.findChildren(QWidget):  # klik patří dlaždici, ne popiskům
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


class DimensionTiles(QWidget):
    """Mřížka dlaždic; `selected(key)` po kliknutí, `select(key)` bez signálu."""

    selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(10)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.tiles: list[DimensionTile] = []
        self._columns = 4

    def set_tiles(self, infos: list[TileInfo], current: str = "") -> None:
        for tile in self.tiles:
            self._grid.removeWidget(tile)
            self._group.removeButton(tile)
            tile.hide()  # Qt ho maže až z fronty událostí
            tile.setParent(None)
            tile.deleteLater()
        self.tiles = []
        for info in infos:
            tile = DimensionTile(info, self)
            tile.clicked.connect(lambda _checked=False, key=info.key: self.selected.emit(key))
            self._group.addButton(tile)
            self.tiles.append(tile)
        self._place()
        self.select(current)

    def keys(self) -> list[str]:
        return [tile.info.key for tile in self.tiles]

    def current(self) -> str:
        return next((t.info.key for t in self.tiles if t.isChecked()), "")

    def select(self, key: str) -> None:
        self._group.setExclusive(False)  # výlučná skupina nedovolí nemít vybranou žádnou
        for tile in self.tiles:
            tile.setChecked(tile.info.key == key)
        self._group.setExclusive(True)

    def tile(self, key: str) -> DimensionTile | None:
        return next((t for t in self.tiles if t.info.key == key), None)

    def columns(self) -> int:
        return self._columns

    def _place(self) -> None:
        for index, tile in enumerate(self.tiles):
            self._grid.addWidget(tile, index // self._columns, index % self._columns)
        for col in range(4):
            self._grid.setColumnStretch(col, 1 if col < self._columns else 0)

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        super().resizeEvent(event)
        columns = 4 if self.width() >= 4 * TILE_MIN + 3 * self._grid.spacing() else 2
        if columns != self._columns:
            self._columns = columns
            self._place()


@dataclass(frozen=True)
class ItemRowInfo:
    name: str  # klinická zkratka (F0 SD, DPI…)
    text: str  # co položka znamená
    value: str  # hodnota pacienta s jednotkou
    norm: str = ""  # „2,63 ± 0,42“
    score: float | None = None  # z-skóre; None = bez hodnoty
    band: str = ""
    score_text: str = ""  # „+2,8 SD“
    note: str = ""  # proč bez skóre
    tooltip: str = ""
    score_tooltip: str = ""
    key: object = None  # stránka si podle něj najde nahrávku (dvojklik)


class ItemRow(QFrame):
    """Položka na dva řádky (podoba E1): název a význam, pod tím hodnota, norma, osa a SD."""

    activated = Signal(object)

    def __init__(self, info: ItemRowInfo, first: bool = False) -> None:
        super().__init__()
        self.info = info
        self.setObjectName("itemRow")
        border = "none" if first else f"1px solid {theme.BORDER}"
        self.setStyleSheet(
            f"#itemRow {{ border: none; border-top: {border}; }}"
            " #itemRow QLabel { background: transparent; }"
        )
        self.setToolTip(info.tooltip)
        color = BAND_STRONG.get(info.band, theme.MUTED)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 12, 4, 12)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.name = QLabel(info.name)
        self.name.setStyleSheet(f"font-size: 13pt; font-weight: 700; color: {color};")
        top.addWidget(self.name)
        self.text = ElidedLabel(info.text)
        self.text.setStyleSheet(f"font-size: 11pt; color: {theme.MUTED};")
        top.addWidget(self.text, 1)
        layout.addLayout(top)
        bottom = QHBoxLayout()
        bottom.setSpacing(18)
        self.value = QLabel(info.value)
        self.value.setStyleSheet("font-size: 12pt; font-weight: 600;")
        bottom.addWidget(self.value)
        self.norm = QLabel(info.norm)
        self.norm.setStyleSheet(f"font-size: 11pt; color: {theme.MUTED};")
        bottom.addWidget(self.norm)
        bottom.addStretch(1)
        if info.score is not None:
            self.axis: DeviationAxis | None = DeviationAxis(info.score, info.band)
            self.axis.setFixedSize(280, 24)
            bottom.addWidget(self.axis)
            self.score = QLabel(info.score_text)
            self.score.setStyleSheet(f"font-size: 13pt; font-weight: 700; color: {color};")
            self.score.setToolTip(info.score_tooltip)
        else:
            self.axis = None
            self.score = QLabel(info.note)
            self.score.setStyleSheet(f"font-size: 11pt; font-style: italic; color: {theme.MUTED};")
        self.score.setMinimumWidth(96)
        self.score.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bottom.addWidget(self.score)
        layout.addLayout(bottom)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: ANN001, N802
        self.activated.emit(self.info.key)


class ItemRows(QWidget):
    """Položky vybrané dimenze pod sebou; `activated(key)` po dvojkliku."""

    activated = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self.rows: list[ItemRow] = []

    def set_rows(self, infos: list[ItemRowInfo]) -> None:
        for row in self.rows:
            self._layout.removeWidget(row)
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        for index, info in enumerate(infos):
            row = ItemRow(info, first=index == 0)
            row.activated.connect(self.activated)
            self._layout.addWidget(row)
            self.rows.append(row)
