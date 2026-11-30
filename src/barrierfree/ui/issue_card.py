"""검수 후보 목록의 행 모양. 모델과 표 위젯은 그대로 두고 한 열을 두 줄짜리 행으로 그린다.

행에는 순번(지금 보이는 목록의 순서), 유형, 시간, 검수 상태, 자동 판정이 들어간다. 긴 사유는 선택한
후보의 상세에서 보이며, 툴팁과 화면 읽기용 글에는 남는다. 글자는 서식으로 해석되지 않게 그린다.
"""

from __future__ import annotations

from PyQt6.QtCore import QModelIndex, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from barrierfree.models import (
    ISSUE_KIND_LABELS,
    REVIEW_STATUS_LABELS,
    VERDICT_LABELS,
    Issue,
    ReviewStatus,
    Verdict,
)
from barrierfree.ui import theme
from barrierfree.ui.issue_model import ISSUE_ROLE, format_time
from barrierfree.ui.shapes import draw_verdict_shape

CARD_HEIGHT = 56
_PAD = 8.0
_NUMBER = 20.0
_STATUS_TONES = {
    ReviewStatus.UNREVIEWED: "warn",
    ReviewStatus.CONFIRMED: "info",
    ReviewStatus.DISMISSED: "neutral",
}
_VERDICT_TONES = {
    Verdict.ERROR: "danger",
    Verdict.REVIEW_REQUIRED: "warn",
    Verdict.UNDETERMINED: "neutral",
}


def _color(name: str) -> QColor:
    return QColor(theme.COLORS[name])


def _font(base: QFont, pixels: int, *, bold: bool = False) -> QFont:
    font = QFont(base)
    font.setPixelSize(pixels)
    font.setBold(bold)
    return font


def _badge(painter: QPainter, right: float, top: float, text: str, tone: str) -> float:
    """오른쪽 끝을 맞춘 둥근 배지를 그리고 폭을 돌려준다."""
    width = float(QFontMetricsF(painter.font()).horizontalAdvance(text)) + 14
    rect = QRectF(right - width, top, width, 18)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color(f"{tone}_bg"))
    painter.drawRoundedRect(rect, 6, 6)
    painter.setPen(_color(f"{tone}_fg"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    return width


class IssueCardDelegate(QStyledItemDelegate):
    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        return QSize(200, CARD_HEIGHT)

    def paint(
        self, painter: QPainter | None, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        issue = index.data(ISSUE_ROLE)
        if painter is None or not isinstance(issue, Issue):
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        card = QRectF(option.rect).adjusted(1, 2, -1, -2)
        # 선택은 옅은 바탕과 얇은 외곽선으로 알린다. 검수 상태는 오른쪽의 글자로 따로 보인다
        painter.setPen(
            QPen(_color("primary"), 1.5) if selected else QPen(_color("border"), 1)
        )
        painter.setBrush(_color("primary_weak" if selected else "surface"))
        painter.drawRoundedRect(card, 8, 8)
        if not selected and option.state & QStyle.StateFlag.State_HasFocus:  # 키보드 초점
            painter.setPen(QPen(_color("primary"), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(card.adjusted(2, 2, -2, -2), 6, 6)

        base = painter.font()
        number = QRectF(card.left() + _PAD, card.top() + 6, _NUMBER, _NUMBER)
        painter.setFont(_font(base, 12, bold=selected))
        painter.setPen(_color("primary" if selected else "muted"))
        painter.drawText(number, Qt.AlignmentFlag.AlignCenter, f"{index.row() + 1:02d}")

        left = number.right() + 6
        right = card.right() - _PAD
        # 첫 줄: 유형과 검수 상태
        painter.setFont(_font(base, 11, bold=True))
        status_width = _badge(
            painter, right, number.top() + 1, REVIEW_STATUS_LABELS[issue.review_status],
            _STATUS_TONES[issue.review_status],
        )
        painter.setFont(_font(base, 13, bold=True))
        title_width = max(0.0, right - status_width - 8 - left)
        painter.setPen(_color("text"))
        painter.drawText(
            QRectF(left, number.top(), title_width, _NUMBER),
            Qt.AlignmentFlag.AlignVCenter,
            QFontMetricsF(painter.font()).elidedText(
                ISSUE_KIND_LABELS[issue.kind], Qt.TextElideMode.ElideRight, title_width
            ),
        )
        # 둘째 줄: 시간과 자동 판정(도형과 글자)
        second = number.bottom() + 2
        times = f"{format_time(issue.start_s)}–{format_time(issue.end_s)}"
        painter.setFont(_font(base, 12))
        painter.setPen(_color("muted"))
        times_width = QFontMetricsF(painter.font()).horizontalAdvance(times)
        painter.drawText(
            QRectF(left, second, times_width + 2, 18), Qt.AlignmentFlag.AlignVCenter, times
        )
        tone = _VERDICT_TONES[issue.verdict]
        mark = QRectF(left + times_width + 12, second + 5, 8, 8)
        draw_verdict_shape(painter, mark, issue.verdict, _color(f"{tone}_fg"))
        verdict_left = mark.right() + 5
        painter.setPen(_color(f"{tone}_fg"))
        painter.drawText(
            QRectF(verdict_left, second, max(0.0, right - verdict_left), 18),
            Qt.AlignmentFlag.AlignVCenter,
            VERDICT_LABELS[issue.verdict],
        )
        painter.restore()
