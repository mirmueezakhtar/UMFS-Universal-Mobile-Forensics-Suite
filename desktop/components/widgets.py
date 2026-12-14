"""Reusable UI building blocks."""
from __future__ import annotations

from typing import Any, Callable, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSizePolicy, QTableView, QVBoxLayout, QWidget)

from desktop.ui import theme


class RowsModel(QAbstractTableModel):
    """Simple read-only table model. Each row may carry a payload (e.g. a database id)."""

    def __init__(self, headers: Sequence[str], parent=None):
        super().__init__(parent)
        self.headers = list(headers)
        self.rows: list[list[Any]] = []
        self.payloads: list[Any] = []
        self.status_column: int | None = None

    def set_rows(self, rows: list[list[Any]], payloads: list[Any] | None = None) -> None:
        self.beginResetModel()
        self.rows = rows
        self.payloads = payloads if payloads is not None else [None] * len(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        v = self.rows[index.row()][index.column()]
        if role == Qt.DisplayRole:
            return "" if v is None else str(v)
        if role == Qt.UserRole:  # sort key
            return v if isinstance(v, (int, float)) else ("" if v is None else str(v))
        if role == Qt.ToolTipRole and isinstance(v, str) and len(v) > 40:
            return v[:2000]
        if role == Qt.ForegroundRole and index.column() == self.status_column:
            return QColor(theme.STATUS_COLORS.get(str(v), theme.TEXT))
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]
        return None


class DataTable(QTableView):
    activated_payload = Signal(object)

    def __init__(self, headers: Sequence[str], status_column: int | None = None, parent=None):
        super().__init__(parent)
        self.model_ = RowsModel(headers, self)
        self.model_.status_column = status_column
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model_)
        self.proxy.setSortRole(Qt.UserRole)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.setModel(self.proxy)
        self.setSortingEnabled(True)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(30)
        self.setShowGrid(False)
        self.setWordWrap(False)
        h = self.horizontalHeader()
        h.setStretchLastSection(True)
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setDefaultSectionSize(140)
        self.doubleClicked.connect(lambda idx: self.activated_payload.emit(self.payload_at(idx)))

    def set_rows(self, rows, payloads=None, resize: bool = True) -> None:
        self.setSortingEnabled(False)
        self.model_.set_rows(rows, payloads)
        self.setSortingEnabled(True)
        if resize and len(rows) < 2000:
            self.resizeColumnsToContents()
            for c in range(self.model_.columnCount()):
                if self.columnWidth(c) > 360:
                    self.setColumnWidth(c, 360)

    def payload_at(self, proxy_index) -> Any:
        if not proxy_index.isValid():
            return None
        return self.model_.payloads[self.proxy.mapToSource(proxy_index).row()]

    def selected_payloads(self) -> list[Any]:
        rows = {self.proxy.mapToSource(i).row() for i in self.selectionModel().selectedRows()}
        return [self.model_.payloads[r] for r in sorted(rows)]

    def current_payload(self) -> Any:
        return self.payload_at(self.currentIndex())

    def set_filter_text(self, text: str) -> None:
        self.proxy.setFilterFixedString(text)


def card(parent=None, margins: int = 16, spacing: int = 10) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame(parent)
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(margins, margins, margins, margins)
    lay.setSpacing(spacing)
    return f, lay


def label(text: str = "", obj: str | None = None, wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if obj:
        l.setObjectName(obj)
    l.setWordWrap(wrap)
    l.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return l


def button(text: str, slot: Callable | None = None, primary: bool = False, icon: str | None = None,
           obj: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    elif obj:
        b.setObjectName(obj)
    if icon:
        b.setIcon(theme.glyph_icon(icon, "#FFFFFF" if primary else theme.TEXT, 16))
    if slot:
        b.clicked.connect(slot)
    b.setCursor(Qt.PointingHandCursor)
    return b


class StatTile(QFrame):
    def __init__(self, title: str, icon: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        ic = QLabel()
        ic.setPixmap(theme.glyph_icon(icon, theme.ACCENT, 26).pixmap(30, 30))
        ic.setFixedSize(40, 40)
        ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("background: rgba(47,123,255,0.12); border-radius: 10px;")
        col = QVBoxLayout()
        col.setSpacing(0)
        self.value = QLabel("—")
        self.value.setObjectName("statValue")
        t = QLabel(title.upper())
        t.setObjectName("statLabel")
        col.addWidget(self.value)
        col.addWidget(t)
        lay.addWidget(ic)
        lay.addSpacing(8)
        lay.addLayout(col)
        lay.addStretch()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, v) -> None:
        self.value.setText(str(v))


def banner(text: str, kind: str = "warn") -> QFrame:
    f = QFrame()
    f.setObjectName("banner" if kind == "warn" else "infoBanner")
    lay = QHBoxLayout(f)
    lay.setContentsMargins(12, 10, 12, 10)
    l = QLabel(text)
    l.setWordWrap(True)
    l.setTextFormat(Qt.RichText)
    lay.addWidget(l)
    f.text_label = l  # type: ignore[attr-defined]
    return f


class BasePage(QWidget):
    """Page skeleton: title, subtitle, optional search, content layout."""
    title = ""
    subtitle = ""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(14)
        head = QHBoxLayout()
        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        t = QLabel(self.title)
        t.setObjectName("pageTitle")
        s = QLabel(self.subtitle)
        s.setObjectName("pageSubtitle")
        s.setWordWrap(True)
        tcol.addWidget(t)
        tcol.addWidget(s)
        head.addLayout(tcol, 1)
        self.header_actions = QHBoxLayout()
        self.header_actions.setSpacing(8)
        head.addLayout(self.header_actions)
        outer.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(14)
        outer.addLayout(self.body, 1)

    def refresh(self) -> None:  # overridden by pages
        pass

    def require_case(self) -> bool:
        if self.ctx.case_id is None:
            QMessageBox.information(self, "No active case", "Select or create an investigation first.")
            return False
        return True

    def error(self, msg: str) -> None:
        QMessageBox.critical(self, "UMFS", msg)

    def info(self, msg: str) -> None:
        QMessageBox.information(self, "UMFS", msg)


def search_box(placeholder: str, on_change: Callable[[str], None]) -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    e.setClearButtonEnabled(True)
    e.addAction(theme.glyph_icon("search", theme.MUTED, 14), QLineEdit.LeadingPosition)
    e.textChanged.connect(on_change)
    e.setMinimumWidth(260)
    return e


def human_size(n: int | None) -> str:
    if n is None:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def h2(text: str) -> QLabel:
    return label(text, "h2")


def hline() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet(f"color: {theme.BORDER};")
    return f


def empty_hint(text: str) -> QLabel:
    l = QLabel(text)
    l.setObjectName("muted")
    l.setAlignment(Qt.AlignCenter)
    l.setWordWrap(True)
    l.setMinimumHeight(60)
    return l


def vbox(*widgets, spacing: int = 8) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for x in widgets:
        lay.addWidget(x)
    return w
