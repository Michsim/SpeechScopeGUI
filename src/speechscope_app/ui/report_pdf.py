"""PDF zpráva z hodnocení: kreslení na A4 (20. 12. 2026).

`write_pdf(report, path)` nakreslí `backend.report.Report` přes QPainter do
QPdfWriter (vektorově, text jde v PDF označit). Jednotka je typografický bod
(rozlišení 72 dpi, A4 = 595 × 842), písmo Segoe UI bez hintingu, aby šířky
seděly. Podoba podle mockupu https://claude.ai/artifact/8tsahpopFEQ3pfJvZnmjnC:
strana 1 pavouk, shrnutí větou, tabulka dimenzí, norma a kvalita nahrávek;
strana 2 (podrobná) položky dimenzí, nahrávky, metoda a upozornění; volitelně
vývoj v čase. Bez normy jen hodnoty položek. Tabulky tečou přes strany, záhlaví
a zápatí má každá strana; počet stran se zjistí prvním průchodem naprázdno.

Pavouk, osa odchylky i malé grafy se kreslí tady znovu v tiskové podobě (menší
písmo, tenké čáry); widgety stránky Pacienti se netisknou, protože jejich
velikost a písmo závisí na okně a nastavení.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPageLayout,
    QPageSize,
    QPainter,
    QPainterPath,
    QPdfWriter,
    QPen,
    QPolygonF,
    QTextDocument,
    QTextOption,
)

from ..backend.report import (
    ItemGroup,
    Report,
    TrendLine,
    band_label,
    format_change,
    format_score,
    side_arrow,
    summary_parts,
)
from ..i18n import tr
from . import theme

PAGE_W, PAGE_H = 595.0, 842.0
LEFT, RIGHT, TOP, BOTTOM = 44.0, 44.0, 38.0, 34.0
WIDTH = PAGE_W - LEFT - RIGHT
FOOT_H = 34.0
FAMILY = "Segoe UI"
INK = "#111827"
MUTED = "#5b6472"
LINE = "#c9d0d9"
SOFT_LINE = "#e6e9ee"
GROUP_BG = "#f3f5f8"
BAND = {"ok": theme.OK, "warn": theme.WARN, "bad": theme.MISSING}
MIN_SD, MAX_SD = -2.0, 3.0
ROW_H = 16.0
LEFT_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT_ALIGN = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter


def _font(size: float, *, bold: bool = False, italic: bool = False) -> QFont:
    font = QFont(FAMILY)
    font.setPointSizeF(size)
    font.setBold(bold)
    font.setItalic(italic)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _fraction(score: float) -> float:
    return (min(max(score, MIN_SD), MAX_SD) - MIN_SD) / (MAX_SD - MIN_SD)


@dataclass(slots=True)
class Cell:
    text: str = ""
    color: str = INK
    bold: bool = False
    kind: str = "text"  # text | pill | axis
    score: float | None = None  # pro osu
    band: str = ""


@dataclass(slots=True)
class Column:
    title: str
    width: float  # 0 = zbytek šířky
    right: bool = False


class _Renderer:
    def __init__(self, report: Report, writer: QPdfWriter, total: int) -> None:
        self.report = report
        self.writer = writer
        self.total = total  # počet stran z prvního průchodu; 0 = ještě neznámý
        self.painter = QPainter(writer)
        self.painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.page = 0
        self.y = TOP
        self.subtitle = ""

    # --- strana ---------------------------------------------------------------------

    @property
    def bottom(self) -> float:
        return PAGE_H - BOTTOM - FOOT_H

    def start_page(self, subtitle: str) -> None:
        if self.page:
            self.writer.newPage()
        self.page += 1
        self.subtitle = subtitle
        self.y = TOP
        self._header()
        self._patient()
        self._footer()

    def ensure(self, height: float) -> bool:
        """Místo na `height`; když není, nová strana se stejným podtitulem. True = zalomilo se."""
        if self.y + height <= self.bottom:
            return False
        self.start_page(self.subtitle)
        return True

    def _header(self) -> None:
        p, r = self.painter, self.report
        self.line_text(LEFT, self.y, WIDTH * 0.6, 20, tr("Zpráva z vyšetření řeči"), 15, bold=True)
        self.line_text(LEFT, self.y + 20, WIDTH * 0.6, 12, self.subtitle, 8.5, color=MUTED)
        lines = [r.options.workplace.strip()] if r.options.workplace.strip() else []
        if r.options.examiner.strip():
            lines.append(tr("Vyšetřil(a): {name}").format(name=r.options.examiner.strip()))
        lines.append(tr("vytvořeno {date}").format(date=r.created))
        y = self.y + 32 - 11 * len(lines)
        for text in lines:
            self.line_text(
                LEFT + WIDTH * 0.5, y, WIDTH * 0.5, 11, text, 8, color=MUTED, align=RIGHT_ALIGN
            )
            y += 11
        self.y += 36
        p.setPen(QPen(QColor(INK), 1.4))
        p.drawLine(QPointF(LEFT, self.y), QPointF(LEFT + WIDTH, self.y))
        self.y += 9

    def _patient(self) -> None:
        r = self.report
        trend = self.subtitle_is_trend and r.trend is not None
        fields: list[tuple[str, str]] = []
        if r.options.show_patient and r.subject:
            fields.append((tr("Pacient"), r.subject))
        person = r.person
        if trend and r.trend.ages:
            person = " · ".join(x for x in (r.person.split(" · ")[0], r.trend.ages) if x)
        fields.append((tr("Pohlaví · věk"), person or "–"))
        if trend:
            fields.append((tr("Období"), r.trend.period))
        else:
            fields.append((tr("Datum vyšetření"), r.date or "–"))
            if r.note:
                fields.append((tr("Poznámka"), r.note))
        width = WIDTH / 4
        for i, (label, value) in enumerate(fields):
            x = LEFT + i * width
            # poslední údaj (období, poznámka) smí až k okraji strany
            room = (LEFT + WIDTH - x if i == len(fields) - 1 else width) - 8
            self.line_text(x, self.y, room, 9, label.upper(), 6.5, color=MUTED)
            self.line_text(x, self.y + 9, room, 14, value, 10, bold=True)
        self.y += 32

    subtitle_is_trend = False

    def _footer(self) -> None:
        p, r = self.painter, self.report
        top = PAGE_H - BOTTOM - FOOT_H + 8
        p.setPen(QPen(QColor(LINE), 0.8))
        p.drawLine(QPointF(LEFT, top), QPointF(LEFT + WIDTH, top))
        parts = [  # upozornění je ve zprávě vždy, bez volby (rozhodnuto 20. 12. 2026)
            tr(
                "Automatické akustické a jazykové měření řeči srovnané se zdravými "
                "kontrolami. Výsledek není diagnóza a nenahrazuje klinické vyšetření."
            ),
            r.versions,
        ]
        self.paragraph(LEFT, top + 4, WIDTH * 0.72, html.escape(" ".join(parts)), 7, color=MUTED)
        who = [r.subject] if r.options.show_patient and r.subject else []
        if r.date:
            who.append(r.date)
        page = (
            tr("strana {page} z {total}").format(page=self.page, total=self.total)
            if self.total
            else tr("strana {page}").format(page=self.page)
        )
        self.line_text(
            LEFT + WIDTH * 0.72,
            top + 4,
            WIDTH * 0.28,
            10,
            " · ".join([*who, page]),
            7,
            color=MUTED,
            align=RIGHT_ALIGN,
        )

    # --- text -----------------------------------------------------------------------

    def metrics(self, font: QFont) -> QFontMetricsF:
        """Rozměry písma v bodech PDF; bez zařízení by je Qt měřil pro obrazovku (větší)."""
        return QFontMetricsF(font, self.writer)

    def line_text(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        text: str,
        size: float,
        *,
        color: str = INK,
        bold: bool = False,
        italic: bool = False,
        align: Qt.AlignmentFlag = LEFT_ALIGN,
    ) -> None:
        """Jeden řádek; co se nevejde, zkrátí se výpustkou."""
        font = _font(size, bold=bold, italic=italic)
        metrics = self.metrics(font)
        if metrics.horizontalAdvance(text) > w:
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, w)
        self.painter.setFont(font)
        self.painter.setPen(QColor(color))
        self.painter.drawText(QRectF(x, y, w, h), int(align), text)

    def _document(self, body: str, width: float, size: float, color: str) -> QTextDocument:
        doc = QTextDocument()
        doc.documentLayout().setPaintDevice(self.writer)  # body písma podle rozlišení PDF
        doc.setDocumentMargin(0)
        doc.setDefaultFont(_font(size))
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WordWrap)
        doc.setDefaultTextOption(option)
        doc.setTextWidth(width)
        doc.setHtml(f'<div style="color:{color}">{body}</div>')
        return doc

    def paragraph(
        self, x: float, y: float, width: float, body: str, size: float, *, color: str = INK
    ) -> float:
        """Zalomený odstavec (HTML: <b>, <br>, barvy); vrátí výšku."""
        doc = self._document(body, width, size, color)
        self.painter.save()
        self.painter.translate(x, y)
        doc.drawContents(self.painter)
        self.painter.restore()
        return doc.size().height()

    def paragraph_height(self, width: float, body: str, size: float) -> float:
        return self._document(body, width, size, INK).size().height()

    def flow(self, body: str, size: float = 8.5, *, color: str = INK, gap: float = 6) -> None:
        """Odstavec přes celou šířku v toku strany."""
        self.ensure(self.paragraph_height(WIDTH, body, size))
        self.y += self.paragraph(LEFT, self.y, WIDTH, body, size, color=color) + gap

    def heading(self, text: str, x: float = LEFT, width: float = WIDTH) -> None:
        self.line_text(x, self.y, width, 11, text.upper(), 7, color="#3f4a5a", bold=True)
        self.painter.setPen(QPen(QColor(LINE), 0.8))
        self.painter.drawLine(QPointF(x, self.y + 12.5), QPointF(x + width, self.y + 12.5))
        self.y += 17

    # --- tabulka --------------------------------------------------------------------

    def _widths(self, columns: list[Column], width: float) -> list[float]:
        fixed = sum(c.width for c in columns)
        flexible = sum(1 for c in columns if not c.width) or 1
        rest = max(40.0, (width - fixed) / flexible)
        return [c.width or rest for c in columns]

    def _table_header(self, columns: list[Column], widths: list[float], x: float) -> None:
        for col, w in zip(columns, widths, strict=True):
            self.line_text(
                x + 3,
                self.y,
                w - 6,
                12,
                col.title.upper(),
                6.5,
                color=MUTED,
                bold=True,
                align=RIGHT_ALIGN if col.right else LEFT_ALIGN,
            )
            x += w
        total = sum(widths)
        self.painter.setPen(QPen(QColor("#9aa3b2"), 0.8))
        self.painter.drawLine(QPointF(x - total, self.y + 13), QPointF(x, self.y + 13))
        self.y += 14

    def table(
        self,
        columns: list[Column],
        rows: list[list[Cell] | str],
        *,
        x: float = LEFT,
        width: float = WIDTH,
        title: str = "",
    ) -> None:
        """Řádek je seznam buněk, nebo text = nadpis skupiny přes celou šířku."""
        widths = self._widths(columns, width)
        # nadpis, záhlaví a první řádek drží pohromadě
        self.ensure((17 if title else 0) + 14 + ROW_H * min(2, max(1, len(rows))))
        if title:
            self.heading(title, x, width)
        self._table_header(columns, widths, x)
        for index, row in enumerate(rows):
            # nadpis skupiny nesmí zůstat na konci strany sám
            need = ROW_H * 2 if isinstance(row, str) and index + 1 < len(rows) else ROW_H
            if self.ensure(need):
                self._table_header(columns, widths, x)
            if isinstance(row, str):
                self.painter.fillRect(QRectF(x, self.y, width, ROW_H), QColor(GROUP_BG))
                self.line_text(x + 3, self.y, width - 6, ROW_H, row, 8.5, bold=True)
            else:
                cx = x
                for cell, col, w in zip(row, columns, widths, strict=True):
                    self._cell(cell, QRectF(cx, self.y, w, ROW_H), col.right)
                    cx += w
            self.painter.setPen(QPen(QColor(SOFT_LINE), 0.6))
            self.painter.drawLine(QPointF(x, self.y + ROW_H), QPointF(x + width, self.y + ROW_H))
            self.y += ROW_H
        self.y += 6

    def _cell(self, cell: Cell, rect: QRectF, right: bool) -> None:
        if cell.kind == "axis":
            if cell.score is not None:
                self.axis(rect.adjusted(4, 0, -4, 0), cell.score, cell.band)
            return
        inner = rect.adjusted(3, 0, -3, 0)
        if cell.kind == "pill" and cell.text:
            font = _font(7, bold=True)
            w = self.metrics(font).horizontalAdvance(cell.text) + 10
            box = QRectF(inner.left(), rect.center().y() - 5.5, min(w, inner.width()), 11)
            self.painter.setPen(QPen(QColor(cell.color), 0.7))
            self.painter.setBrush(Qt.BrushStyle.NoBrush)
            self.painter.drawRoundedRect(box, 5.5, 5.5)
            self.painter.setFont(font)
            self.painter.drawText(box, int(CENTER), cell.text)
            return
        self.line_text(
            inner.left(),
            inner.top(),
            inner.width(),
            inner.height(),
            cell.text,
            8.5,
            color=cell.color,
            bold=cell.bold,
            align=RIGHT_ALIGN if right else LEFT_ALIGN,
        )

    # --- grafika --------------------------------------------------------------------

    def axis(self, rect: QRectF, score: float, band: str) -> None:
        """Bod na ose −2 až +3 SD se zeleným pásem ±1 a nožičkou od nuly."""
        p = self.painter
        mid = rect.center().y()

        def x_of(value: float) -> float:
            return rect.left() + rect.width() * _fraction(value)

        p.fillRect(QRectF(x_of(-1), mid - 4.5, x_of(1) - x_of(-1), 9), QColor(theme.OK_SOFT))
        p.setPen(QPen(QColor(LINE), 0.6))
        p.drawLine(QPointF(rect.left(), mid), QPointF(rect.right(), mid))
        p.setPen(QPen(QColor(MUTED), 0.6, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x_of(2), mid - 4.5), QPointF(x_of(2), mid + 4.5))
        p.setPen(QPen(QColor(INK), 0.7))
        p.drawLine(QPointF(x_of(0), mid - 5.5), QPointF(x_of(0), mid + 5.5))
        color = QColor(BAND.get(band, MUTED))
        p.setPen(QPen(color, 1.6))
        p.drawLine(QPointF(x_of(0), mid), QPointF(x_of(score), mid))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(x_of(score), mid), 2.8, 2.8)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def spider(self, rect: QRectF) -> None:
        """Pavouk dimenzí jako na stránce Pacienti: patologie ven, střed −2 SD, okraj +3 SD."""
        p = self.painter
        rows = self.report.dimensions
        label_font, small = _font(8, bold=True), _font(7.5)
        metrics = self.metrics(label_font)
        label_w = max(metrics.horizontalAdvance(r.name + side_arrow(r.side)) for r in rows) + 4
        line_h = metrics.height()
        radius = max(30.0, min(rect.width() / 2 - label_w - 10, rect.height() / 2 - 2 * line_h - 8))
        center = rect.center()
        n = len(rows)
        step = 2 * math.pi / n

        def ring(value: float) -> float:
            return radius * _fraction(value)

        def point(i: int, value: float) -> QPointF:
            angle = -math.pi / 2 + i * step
            return QPointF(
                center.x() + ring(value) * math.cos(angle),
                center.y() + ring(value) * math.sin(angle),
            )

        band_path = QPainterPath()
        band_path.addEllipse(center, ring(1), ring(1))
        band_path.addEllipse(center, ring(-1), ring(-1))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.OK_SOFT))
        p.drawPath(band_path)  # lichý-sudý: prstenec mezi −1 a +1 SD
        p.setBrush(Qt.BrushStyle.NoBrush)
        for limit, color, width, dashed in (
            (MAX_SD, LINE, 0.7, False),
            (2.0, MUTED, 0.6, True),
            (1.0, theme.OK, 0.8, False),
            (-1.0, theme.OK, 0.8, False),
            (0.0, INK, 0.7, True),
        ):
            pen = QPen(QColor(color), width)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawEllipse(center, ring(limit), ring(limit))
        p.setPen(QPen(QColor(SOFT_LINE), 0.6))
        for i in range(n):
            p.drawLine(center, point(i, MAX_SD))
        # popisky kružnic podél první osy
        p.setFont(_font(6.5))
        p.setPen(QColor(MUTED))
        for value, text in ((0.0, "0"), (1.0, "+1 SD"), (2.0, "+2"), (3.0, "+3")):
            p.drawText(QPointF(center.x() + 2.5, center.y() - ring(value) - 1.5), text)
        fill = QColor(INK)
        fill.setAlphaF(0.07)
        p.setBrush(fill)
        p.setPen(QPen(QColor(INK), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))  # fmt: skip
        p.drawPolygon(QPolygonF([point(i, r.score) for i, r in enumerate(rows)]))
        for i, row in enumerate(rows):
            p.setPen(QPen(QColor("#ffffff"), 0.8))
            p.setBrush(QColor(BAND.get(row.band, MUTED)))
            p.drawEllipse(point(i, row.score), 3.2, 3.2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i, row in enumerate(rows):
            angle = -math.pi / 2 + i * step
            cos, sin = math.cos(angle), math.sin(angle)
            tip = QPointF(center.x() + (radius + 7) * cos, center.y() + (radius + 7) * sin)
            if cos > 0.3:
                x, align = tip.x(), Qt.AlignmentFlag.AlignLeft
            elif cos < -0.3:
                x, align = tip.x() - label_w, Qt.AlignmentFlag.AlignRight
            else:
                x, align = tip.x() - label_w / 2, Qt.AlignmentFlag.AlignHCenter
            if sin < -0.3:
                y = tip.y() - 2 * line_h
            elif sin > 0.3:
                y = tip.y()
            else:
                y = tip.y() - line_h
            color = QColor(BAND.get(row.band, INK))
            p.setPen(color)
            p.setFont(label_font)
            flags = int(align | Qt.AlignmentFlag.AlignVCenter)
            p.drawText(QRectF(x, y, label_w, line_h), flags, row.name + side_arrow(row.side))
            p.setFont(small)
            p.drawText(
                QRectF(x, y + line_h - 1, label_w, line_h), flags, format_score(row.score) + " SD"
            )

    def trend_chart(self, rect: QRectF, line: TrendLine, labels: list[str]) -> None:
        p = self.painter
        last_band = next((b for s, b in zip(reversed(line.scores), reversed(line.bands),
                                            strict=True) if s is not None), "")  # fmt: skip
        self.line_text(
            rect.left(), rect.top(), rect.width(), 12, line.name, 8.5,
            color=BAND.get(last_band, INK), bold=True,
        )  # fmt: skip
        plot = QRectF(rect.left() + 24, rect.top() + 18, rect.width() - 32, rect.height() - 34)

        def y_of(score: float) -> float:
            return plot.top() + (1.0 - _fraction(score)) * plot.height()

        p.fillRect(
            QRectF(plot.left(), y_of(1), plot.width(), y_of(-1) - y_of(1)), QColor(theme.OK_SOFT)
        )
        p.setPen(QPen(QColor(INK), 0.6, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(plot.left(), y_of(0)), QPointF(plot.right(), y_of(0)))
        p.setPen(QPen(QColor(MUTED), 0.5, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(plot.left(), y_of(2)), QPointF(plot.right(), y_of(2)))
        for value in (-2, 0, 2, 3):
            text = f"{value:+d}".replace("-", "−") if value else "0"
            self.line_text(
                rect.left(), y_of(value) - 5, 20, 10, text, 6.5, color=MUTED, align=RIGHT_ALIGN
            )
        count = len(line.scores)
        pad = 22.0

        def x_of(i: int) -> float:
            if count == 1:
                return plot.center().x()
            return plot.left() + pad + i * (plot.width() - 2 * pad) / (count - 1)

        points = [(i, s) for i, s in enumerate(line.scores) if s is not None]
        if len(points) > 1:
            p.setPen(QPen(QColor(INK), 1.1))
            p.drawPolyline(QPolygonF([QPointF(x_of(i), y_of(s)) for i, s in points]))
        for i, score in points:
            color = BAND.get(line.bands[i], MUTED)
            p.setPen(QPen(QColor("#ffffff"), 0.8))
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(x_of(i), y_of(score)), 3.0, 3.0)
            p.setBrush(Qt.BrushStyle.NoBrush)
            # bílý podklad: hodnota bývá přes čárkovanou čáru +2 SD
            p.fillRect(QRectF(x_of(i) - 9, y_of(score) - 14, 18, 9), QColor("#ffffff"))
            self.line_text(
                x_of(i) - 20, y_of(score) - 15, 40, 10, format_score(score), 7,
                color=color, align=CENTER,
            )  # fmt: skip
        for i, text in enumerate(labels):
            self.line_text(
                x_of(i) - 30, plot.bottom() + 3, 60, 10, text, 6.5, color=MUTED, align=CENTER
            )

    # --- strany ---------------------------------------------------------------------

    def render(self) -> int:
        report = self.report
        self.start_page(
            (
                tr("Srovnání s normou po úlohách")
                if report.by_tasks
                else tr("Srovnání s normou po dimenzích řeči")
            )
            if report.has_norm
            else tr("Hodnoty položek bez srovnání s normou")
        )
        if report.has_norm:
            self._summary_page()
        else:
            self._values_page()
        if report.options.detailed:
            self.subtitle = tr("Položky, nahrávky a metoda")
            if report.has_norm:
                self.start_page(self.subtitle)
                self._items()
            self._recordings()
            self._method()
        if report.trend is not None:
            self.subtitle_is_trend = True
            self.start_page(tr("Vývoj v čase, {n} vyšetření").format(n=len(report.trend.dates)))
            self._trend()
        self.painter.end()
        return self.page

    def _summary_page(self) -> None:
        report = self.report
        rows = report.dimensions
        if not rows:
            self.flow(html.escape(tr("Proti této normě se nedá nic spočítat.")))
        top = self.y
        if len(rows) >= 3:
            chart = QRectF(LEFT, top, 320, 232)
            self.spider(chart)
            x, w = LEFT + 336, WIDTH - 336
        else:
            chart = QRectF(LEFT, top, 0, 0)
            x, w = LEFT, WIDTH
        # shrnutí větou z pásem vedle pavouka
        if rows:
            self.heading(tr("Shrnutí"), x, w)
        for band, title, names in summary_parts(rows):
            body = f'<b style="color:{BAND[band]}">{html.escape(title)}:</b> {html.escape(names)}'
            self.y += self.paragraph(x, self.y, w, body, 9) + 5
        if len(rows) >= 3:
            self.y += 4
            self.y += self.paragraph(
                x,
                self.y,
                w,
                html.escape(
                    tr(
                        "Graf: dál od středu = horší. Čárkovaná kružnice 0 je průměr kontrol, "
                        "zelený pás je ±1 SD, okraj +3 SD."
                    )
                ),
                7.5,
                color=MUTED,
            )
        self.y = max(self.y, chart.bottom()) + 10
        columns = [
            Column(tr("Úloha") if report.by_tasks else tr("Dimenze"), 0),
            Column(tr("Pásmo"), 74),
            Column("SD", 44, right=True),
            Column(tr("Percentil"), 56, right=True),
            Column("−2 … +3 SD", 150),
        ]
        table_rows: list[list[Cell] | str] = [
            [
                Cell(row.name + side_arrow(row.side), bold=True),
                Cell(band_label(row.band), BAND.get(row.band, INK), kind="pill"),
                Cell(format_score(row.score), BAND.get(row.band, INK), bold=True),
                Cell(row.percentile),
                Cell(kind="axis", score=row.score, band=row.band),
            ]
            for row in rows
        ]
        if table_rows:
            self.table(
                columns, table_rows, title=tr("Úlohy") if report.by_tasks else tr("Dimenze řeči")
            )
            notes = [
                tr(
                    "SD = odchylka od průměru kontrol, kladná je horší. Percentil = pořadí "
                    "mezi kontrolami. Pásma: do 1 SD v normě, 1–2 SD hraniční, nad 2 SD "
                    "mimo normu."
                )
            ]
            if any(r.side for r in rows):
                notes.append(tr("▲▼ = strana odchylky tam, kde vadí obě."))
            self.flow(html.escape(" ".join(notes)), 7.5, color=MUTED)
        if report.missing:
            self._missing_note()
        self._norm_and_quality()

    def _missing_note(self) -> None:
        names = html.escape("; ".join(self.report.missing))
        self.flow("<b>" + html.escape(tr("Bez dat:")) + "</b> " + names, 8, color=MUTED)

    def _norm_and_quality(self) -> None:
        report = self.report
        gap = 18.0
        w = (WIDTH - gap) / 2
        quality = self._quality_html()
        norm = html.escape(report.norm_text).replace("\n", "<br>")
        height = 17 + max(
            self.paragraph_height(w, norm, 8) if norm else 0,
            self.paragraph_height(w, quality, 8),
        )
        self.ensure(height)
        top = self.y
        if norm:
            self.heading(tr("Norma"), LEFT, w)
            left_bottom = self.y + self.paragraph(LEFT, self.y, w, norm, 8)
            x = LEFT + w + gap
        else:
            left_bottom, x, w = top, LEFT, WIDTH
        self.y = top
        self.heading(tr("Úlohy a kvalita nahrávek"), x, w)
        right_bottom = self.y + self.paragraph(x, self.y, w, quality, 8)
        self.y = max(left_bottom, right_bottom) + 10

    def _quality_html(self) -> str:
        report = self.report
        lines = [html.escape(tr("Nahrávek po úlohách: {tasks}.").format(tasks=report.tasks_text))]
        flagged = report.flagged_recordings
        if flagged:
            for rec in flagged:
                color = theme.MISSING if rec.level == "bad" else theme.WARN
                lines.append(
                    f'<span style="color:{color}">{html.escape(rec.task)} '
                    f"{html.escape(rec.file)}: {html.escape(rec.quality)}</span>"
                )
        elif any(r.quality for r in report.recordings):
            lines.append(html.escape(tr("Kontrolou kvality prošly všechny nahrávky.")))
        return "<br>".join(lines)

    def _item_rows(self, groups: list[ItemGroup], norm: bool) -> list[list[Cell] | str]:
        rows: list[list[Cell] | str] = []
        for group in groups:
            rows.append(group.name)
            for item in group.rows:
                label = item.label + side_arrow(item.side) + (" ⚠" if item.flagged else "")
                if not norm:
                    rows.append([Cell(label), Cell(item.task, MUTED), Cell(item.value)])
                    continue
                color = BAND.get(item.band, MUTED)
                rows.append(
                    [
                        Cell(label),
                        Cell(item.task, MUTED),
                        Cell(item.value),
                        Cell(item.control or item.reason, MUTED),
                        Cell(format_score(item.z) if item.z is not None else "", color, bold=True),
                        Cell(item.percentile),
                        Cell(kind="axis", score=item.z, band=item.band),
                    ]
                )
        return rows

    def _items(self) -> None:
        report = self.report
        columns = [
            Column(tr("Položka"), 0),
            Column(tr("Dimenze") if report.by_tasks else tr("Úloha"), 78),
            Column(tr("Pacient"), 62, right=True),
            Column(tr("Kontroly (průměr ± SD)"), 104, right=True),
            Column("SD", 34, right=True),
            Column(tr("Percentil"), 44, right=True),
            Column("−2 … +3 SD", 86),
        ]
        if report.by_tasks:
            title = (
                tr("Položky úloh")
                if report.options.all_items
                else tr("Položky úloh mimo normu a hraničních")
            )
        else:
            title = (
                tr("Položky dimenzí")
                if report.options.all_items
                else tr("Položky dimenzí mimo normu a hraničních")
            )
        rows = self._item_rows(report.groups, norm=True)
        if not report.dimensions:
            return  # nic se nespočítalo: důvody jsou na první straně
        if rows:
            self.table(columns, rows, title=title)
        else:
            self.heading(title)
            self.flow(html.escape(tr("Vše je v normě.")), 8.5)
        notes = []
        if report.hidden_groups:
            notes.append(
                tr("V normě: {names}; jejich položky jsou jen s volbou „všechny položky“.").format(
                    names=", ".join(report.hidden_groups)
                )
            )
        if any(i.side for g in report.groups for i in g.rows):
            notes.append(tr("▲▼ = pacient nad, nebo pod průměrem kontrol (vadí obě strany)."))
        if any(i.flagged for g in report.groups for i in g.rows):
            notes.append(tr("⚠ = viz Upozornění k výpočtu nebo kvalita nahrávky."))
        if notes:
            self.flow(html.escape(" ".join(notes)), 7.5, color=MUTED)

    def _values_page(self) -> None:
        report = self.report
        self.flow(
            html.escape(
                tr(
                    "Vyšetření není srovnané s normou: zpráva uvádí jen naměřené hodnoty "
                    "v jednotkách feature, bez odchylek a pásem."
                )
            ),
            8.5,
            color=MUTED,
        )
        columns = [
            Column(tr("Položka"), 0),
            Column(tr("Úloha"), 120),
            Column(tr("Hodnota"), 110, right=True),
        ]
        rows = self._item_rows(report.groups, norm=False)
        if rows:
            self.table(columns, rows, title=tr("Položky dimenzí"))
        if report.missing:
            self._missing_note()
        self._norm_and_quality()

    def _recordings(self) -> None:
        report = self.report
        if not report.recordings:
            return
        columns = [
            Column(tr("Úloha"), 84),
            Column(tr("Nahrávka"), 0),
            Column(tr("Délka"), 46, right=True),
            Column("SNR", 64, right=True),
            Column(tr("Kvalita"), 190),
        ]
        rows: list[list[Cell] | str] = []
        last = ""
        for rec in report.recordings:
            color = {"bad": theme.MISSING, "warn": theme.WARN}.get(rec.level, theme.OK)
            rows.append(
                [
                    Cell(rec.task if rec.task != last else ""),
                    Cell(rec.file),
                    Cell(rec.duration),
                    Cell(rec.snr, INK if rec.snr.endswith("dB") else MUTED),
                    Cell(rec.quality, color),
                ]
            )
            last = rec.task
        self.table(columns, rows, title=tr("Nahrávky"))
        self.flow(
            html.escape(tr("Víc nahrávek jedné úlohy se před srovnáním průměruje.")),
            7.5,
            color=MUTED,
        )

    def _method(self) -> None:
        report = self.report
        gap = 18.0
        w = (WIDTH - gap) / 2
        method = "<br>".join(html.escape(line) for line in report.method)
        warnings = (
            "<br>".join(html.escape(line) for line in report.warnings)
            if report.warnings
            else html.escape(tr("Bez upozornění."))
        )
        self.ensure(
            17 + max(self.paragraph_height(w, method, 8), self.paragraph_height(w, warnings, 8))
        )
        top = self.y
        self.heading(tr("Metoda"), LEFT, w)
        left_bottom = self.y + self.paragraph(LEFT, self.y, w, method, 8)
        self.y = top
        self.heading(tr("Upozornění k výpočtu"), LEFT + w + gap, w)
        right_bottom = self.y + self.paragraph(
            LEFT + w + gap, self.y, w, warnings, 8, color=theme.WARN if report.warnings else MUTED
        )
        self.y = max(left_bottom, right_bottom) + 10

    def _trend(self) -> None:
        trend = self.report.trend
        assert trend is not None
        count = len(trend.dates)
        date_w = min(78.0, (WIDTH - 110 - 96) / count)
        columns = [
            Column(tr("Dimenze"), 0),
            *[Column(d + (" ⚠" if f else ""), date_w, right=True)
              for d, f in zip(trend.dates, trend.flagged, strict=True)],
            Column(tr("Změna za období"), 96, right=True),
        ]  # fmt: skip
        rows: list[list[Cell] | str] = []
        for line in trend.rows:
            cells = [Cell(line.name, bold=True)]
            for score, band in zip(line.scores, line.bands, strict=True):
                cells.append(
                    Cell(format_score(score), BAND.get(band, INK)) if score is not None
                    else Cell("–", MUTED)
                )  # fmt: skip
            cells.append(Cell(format_change(line.change)))
            rows.append(cells)
        self.table(columns, rows, title=tr("Dimenze v SD proti normě"))
        notes = [
            tr(
                "Kontroly se vybírají podle věku pacienta při každém vyšetření. Změna je "
                "rozdíl mezi prvním a posledním vyšetřením, bez testu významnosti."
            )
        ]
        if trend.total > count:
            notes.append(
                tr("Zobrazeno posledních {n} z {total} vyšetření.").format(
                    n=count, total=trend.total
                )
            )
        if any(trend.flagged):
            notes.append(tr("⚠ = vyšetření počítané jinou verzí feature nebo jiným protokolem."))
        self.flow(html.escape(" ".join(notes)), 7.5, color=MUTED)
        charts = [line for line in trend.rows if line.abnormal]
        if not charts:
            return
        self.ensure(17 + 104)
        self.heading(tr("Průběh dimenzí, které byly aspoň jednou mimo zelený pás"))
        labels = [d.split(" · ")[0] for d in trend.dates]
        if count > 4:  # celé datum se pod body nevejde
            labels = [".".join(x.strip() for x in d.split(".")[1:]) if "." in d else d[2:7]
                      for d in labels]  # fmt: skip
        gap = 18.0
        w, h = (WIDTH - gap) / 2, 98.0
        for index in range(0, len(charts), 2):
            if self.ensure(h + 6):
                self.heading(tr("Průběh dimenzí, které byly aspoň jednou mimo zelený pás"))
            for offset, line in enumerate(charts[index : index + 2]):
                self.trend_chart(QRectF(LEFT + offset * (w + gap), self.y, w, h), line, labels)
            self.y += h + 6


def _writer(device: QIODevice | str, title: str) -> QPdfWriter:
    writer = QPdfWriter(device)
    writer.setResolution(72)
    writer.setPageLayout(
        QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4),
            QPageLayout.Orientation.Portrait,
            QMarginsF(0, 0, 0, 0),
        )
    )
    writer.setTitle(title)
    writer.setCreator("SpeechScope App")
    return writer


def write_pdf(report: Report, path: Path) -> int:
    """Zapíše zprávu do `path`; vrátí počet stran. Volat v jazyce zprávy (`i18n.using`).

    Soubor otevřený v prohlížeči PDF nejde přepsat: pak OSError.
    """
    title = tr("Zpráva z vyšetření řeči")
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    total = _Renderer(report, _writer(buffer, title), 0).render()  # naprázdno: počet stran
    buffer.close()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    _Renderer(report, _writer(buffer, title), total).render()
    buffer.close()
    path.write_bytes(bytes(buffer.data()))
    return total


__all__ = ["write_pdf"]
