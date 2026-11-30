"""상세 영역의 '수정 방향 제안' 상자. 근거를 보이고, 후보 문구를 고쳐 복사할 수 있게 한다.

고친 문구는 입력이 멈추면 저장하고, 다른 후보를 고르거나 화면을 떠날 때도 저장한다(`flush`).
저장 실패는 상자 안에 알린다(입력 중에 대화상자를 반복해 띄우지 않는다).
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from barrierfree.analysis.suggestions import Suggestion
from barrierfree.review_state import SaveError
from barrierfree.ui import theme

TITLE = "수정 방향 제안"
_SAVE_DELAY_MS = 600
_EDIT_HEIGHT = 44
_BODY_MIN_HEIGHT = 64
_BODY_MAX_HEIGHT = 120

SaveText = Callable[[str, "str | None"], None]  # (후보 id, 고친 문구 또는 None)


class SuggestionPanel(QFrame):
    activity = pyqtSignal()  # 문구를 고치거나 복사했다(검수 시간 측정)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("compare", "suggestion")
        self._issue_id: str | None = None
        self._candidate = ""
        self._save: SaveText | None = None
        self._dirty = False

        self.title_label = theme.role(QLabel(TITLE), "caption")
        self.guidance_label = QLabel("")
        self.evidence_label = theme.role(QLabel(""), "caption")
        self.editor = QPlainTextEdit()
        self.editor.setFixedHeight(_EDIT_HEIGHT)
        self.editor.setTabChangesFocus(True)
        self.editor.setAccessibleName("제안 문구")
        self.caution_label = theme.role(QLabel(""), "caption")
        self.error_label = QLabel("")
        self.copy_button = QPushButton("복사")
        self.restore_button = QPushButton("자동 후보로 되돌리기")
        for label in (self.guidance_label, self.evidence_label, self.caution_label,
                      self.error_label):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)  # 영상에서 읽은 글자가 섞인다

        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self.title_label, 1)
        head.addWidget(self.restore_button)
        head.addWidget(self.copy_button)
        # 본문은 길어질 수 있으므로 스크롤한다. 상세 영역이 영상과 목록을 밀어내지 않게 한다.
        body = QWidget()
        body.setObjectName("SuggestionBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 4, 0)
        body_layout.setSpacing(4)
        for widget in (self.guidance_label, self.editor, self.caution_label, self.evidence_label):
            body_layout.addWidget(widget)
        body_layout.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(_BODY_MIN_HEIGHT)
        self.scroll.setMaximumHeight(_BODY_MAX_HEIGHT)
        self.scroll.setStyleSheet(
            "QScrollArea, #SuggestionBody { background: transparent; }"
        )
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(body)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(4)
        layout.addLayout(head)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.error_label)  # 저장 실패는 스크롤에 가려지지 않게 밖에 둔다

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_SAVE_DELAY_MS)
        self._timer.timeout.connect(self.flush)
        self.editor.textChanged.connect(self._on_edited)
        self.copy_button.clicked.connect(self._copy)
        self.restore_button.clicked.connect(self._restore)
        self.show_suggestion(None)

    def show_suggestion(
        self,
        suggestion: Suggestion | None,
        *,
        issue_id: str | None = None,
        edited: str | None = None,
        save: SaveText | None = None,
        error: str = "",
    ) -> None:
        """다른 후보를 보이기 전에 고치던 문구를 먼저 저장한다."""
        self.flush()
        self._dirty = False  # 저장에 실패한 글은 검수 상태가 보관한다. 다음 후보로 넘기지 않는다
        self._issue_id = issue_id if suggestion is not None else None
        self._save = save
        candidate = suggestion.candidate if suggestion is not None else None
        self._candidate = candidate or ""
        has_text = candidate is not None
        self.title_label.setText(f"{TITLE} · {suggestion.kind}" if suggestion else TITLE)
        self.guidance_label.setText(suggestion.guidance if suggestion else "")
        self.evidence_label.setText("\n".join(suggestion.evidence) if suggestion else "")
        self.caution_label.setText(suggestion.caution if suggestion else "")
        self.error_label.setText(error)
        self.editor.blockSignals(True)
        self.editor.setPlainText((edited if edited is not None else self._candidate)
                                 if has_text else "")
        self.editor.blockSignals(False)
        for widget in (self.editor, self.copy_button, self.restore_button):
            widget.setHidden(not has_text)
        for label in (self.guidance_label, self.evidence_label, self.caution_label,
                      self.error_label):
            label.setHidden(not label.text())
        bar = self.scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(0)
        self.restore_button.setEnabled(has_text and edited is not None)

    def flush(self) -> None:
        """고치던 문구를 저장한다. 자동 후보와 같으면 고친 것으로 남기지 않는다."""
        self._timer.stop()
        if not self._dirty or self._issue_id is None or self._save is None:
            self._dirty = False
            return
        text = self.editor.toPlainText()
        try:
            self._save(self._issue_id, None if text == self._candidate else text)
        except SaveError as exc:
            self.error_label.setText(str(exc))
            self.error_label.setHidden(False)
            return
        self._dirty = False
        self.error_label.setText("")
        self.error_label.setHidden(True)

    def _on_edited(self) -> None:
        self._dirty = True
        self.restore_button.setEnabled(self.editor.toPlainText() != self._candidate)
        self._timer.start()
        self.activity.emit()

    def _copy(self) -> None:
        self.activity.emit()
        self.flush()
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.editor.toPlainText())

    def _restore(self) -> None:
        self.editor.setPlainText(self._candidate)
        self.flush()
