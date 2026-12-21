"""Nadpis stránky s nápovědou (21. 12. 2026, mockup jednotny-vzhled).

Vysvětlující věta, která dřív stála pod nadpisem (Protokoly, Normy, Prostředí),
je jen v nápovědě: nadpis má za sebou šedé ⓘ a větu ukáže po najetí myší.
Pod nadpisem tak zůstává nejvýš jeden řádek s fakty.
"""

from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from .. import theme

HELP_MARK = "ⓘ"


def page_title(text: str, help_text: str = "") -> QLabel:
    """Nadpis stránky; s `help_text` má za sebou ⓘ a větu v tooltipu."""
    label = QLabel()
    label.setObjectName("page_title")
    set_page_title(label, text, help_text)
    return label


def set_page_title(label: QLabel, text: str, help_text: str = "") -> None:
    if not help_text:
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setToolTip("")
        return
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText(
        f"{html.escape(text)}&nbsp;"
        f'<span style="color: {theme.MUTED}; font-size: 11pt; font-weight: 400">{HELP_MARK}</span>'
    )
    # odstavec v <qt> se v tooltipu zalamuje, holý text ne
    label.setToolTip(f"<qt>{html.escape(help_text)}</qt>")
