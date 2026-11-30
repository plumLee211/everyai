"""검수 화면 위쪽의 분석 안내. 높이를 제한해 검수 영역을 밀어내지 않되, 안내를 버리지 않는다.

넘치면 상자 안에서 스크롤할 수 있고 [전체 보기]로 모두 읽을 수 있다. 첫 줄(점검하지 못한 구간이
있다는 알림)은 접힌 상태에서도 보인다.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QWidget

from barrierfree.ui import theme

_MAX_LINES = 2  # 접힌 상태에서 보이는 줄 수
MORE_TEXT = "분석 안내 전체 보기"


class _Box(QScrollArea):
    resized = pyqtSignal()

    def resizeEvent(self, event: QResizeEvent | None) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.resized.emit()


class NoticeBar(QWidget):
    open_requested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        theme.shrinkable(self.label)
        self.box = _Box()
        self.box.setObjectName("NoticeBox")
        self.box.setWidgetResizable(True)
        self.box.setFrameShape(QFrame.Shape.NoFrame)
        self.box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        viewport = self.box.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
        self.box.setWidget(self.label)
        self.label.setAutoFillBackground(False)
        self.more_button = QPushButton(MORE_TEXT)
        theme.compact(self.more_button)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.box, 1)
        layout.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignTop)
        self.more_button.clicked.connect(lambda: self.open_requested.emit(self.label.text()))
        self.box.resized.connect(self._fit)
        self.set_text("")

    def set_text(self, text: str) -> None:
        self.label.setText(text)
        self.setHidden(not text)
        self._fit()

    def _fit(self) -> None:
        viewport = self.box.viewport()
        width = viewport.width() if viewport is not None else self.box.width()
        needed = max(0, self.label.heightForWidth(max(1, width)))
        # 글꼴(OS마다 다르다)의 줄 높이에 맞춰, 접힌 상태에서 줄이 반쯤 잘리지 않게 한다
        limit = self.label.fontMetrics().lineSpacing() * _MAX_LINES
        height = min(needed, limit)
        if height != self.box.height() or self.box.maximumHeight() != height:
            self.box.setFixedHeight(height)
        overflowing = needed > limit
        self.setMaximumHeight(
            max(height, self.more_button.sizeHint().height()) if overflowing else height
        )
        self.more_button.setHidden(not overflowing)
