"""검수 후보 목록의 카드 모양. 모델과 표 위젯은 그대로 두고 한 열을 카드로 그린다.

카드에는 순번(지금 보이는 목록의 순서), 유형, 검수 상태, 시간, 자동 판정, 사유 두 줄이 들어간다.
영상에서 읽은 글자는 서식으로 해석되지 않는 순수 글자로 그린다.
"""

from __future__ import annotations

from PyQt6.QtCore import QModelIndex, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QTextLayout, QTextOption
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

CARD_HEIGHT = 92
_PAD = 10.0
_NUMBER = 22.0
_REASON_LINES = 2
_STATUS_TONES = {
    ReviewStatus.UNREVIEWED: "warn",
    ReviewStatus.CONFIRMED: "success",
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


def _wrapped_lines(text: str, font: QFont, width: float, limit: int) -> list[str]:
    """폭에 맞춰 나눈 줄. 넘치면 마지막 줄을 말줄임한다."""
    flat = " ".join(text.split())
    layout = QTextLayout(flat, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    lines: list[str] = []
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        start = line.textStart()
        if len(lines) == limit - 1:
            rest = flat[start:]
            lines.append(
                QFontMetricsF(font).elidedText(rest, Qt.TextElideMode.ElideRight, width)
            )
            break
        lines.append(flat[start : start + line.textLength()])
    layout.endLayout()
    return lines


def _badge(
    painter: QPainter, left: float, top: float, text: str, tone: str, verdict: Verdict | None
) -> float:
    """둥근 배지를 그리고 폭을 돌려준다."""
    metrics = QFontMetricsF(painter.font())
    shape = 13.0 if verdict is not None else 0.0
    width = float(metrics.horizontalAdvance(text)) + 14 + shape
    rect = QRectF(left, top, width, 18)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color(f"{tone}_bg"))
    painter.drawRoundedRect(rect, 6, 6)
    ink = _color(f"{tone}_fg")
    if verdict is not None:
        draw_verdict_shape(painter, QRectF(left + 7, top + 5, 8, 8), verdict, ink)
    painter.setPen(ink)
    painter.drawText(rect.adjusted(7 + shape, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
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
        card = QRectF(option.rect).adjusted(2, 3, -2, -3)
        painter.setPen(
            QPen(_color("primary"), 2) if selected else QPen(_color("border"), 1)
        )
        painter.setBrush(_color("primary_weak" if selected else "surface"))
        painter.drawRoundedRect(card, 10, 10)
        if not selected and option.state & QStyle.StateFlag.State_HasFocus:  # 키보드 초점
            painter.setPen(QPen(_color("primary"), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(card.adjusted(2, 2, -2, -2), 8, 8)

        base = painter.font()
        number = QRectF(card.left() + _PAD, card.top() + _PAD, _NUMBER, _NUMBER)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_color("primary" if selected else "neutral_bg"))
        painter.drawRoundedRect(number, 6, 6)
        painter.setFont(_font(base, 11, bold=True))
        painter.setPen(_color("surface" if selected else "neutral_fg"))
        painter.drawText(number, Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))

        left = number.right() + _PAD
        right = card.right() - _PAD
        # 첫 줄: 유형과 검수 상태
        status = REVIEW_STATUS_LABELS[issue.review_status]
        painter.setFont(_font(base, 11, bold=True))
        status_width = QFontMetricsF(painter.font()).horizontalAdvance(status) + 14
        _badge(
            painter, right - status_width, number.top() + 2, status,
            _STATUS_TONES[issue.review_status], None,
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
        # 둘째 줄: 시간과 자동 판정
        second = number.bottom() + 2
        times = f"{format_time(issue.start_s)} – {format_time(issue.end_s)}"
        painter.setFont(_font(base, 12))
        painter.setPen(_color("muted"))
        times_width = QFontMetricsF(painter.font()).horizontalAdvance(times)
        painter.drawText(
            QRectF(left, second, times_width + 2, 18), Qt.AlignmentFlag.AlignVCenter, times
        )
        painter.setFont(_font(base, 11, bold=True))
        _badge(
            painter, left + times_width + 10, second, VERDICT_LABELS[issue.verdict],
            _VERDICT_TONES[issue.verdict], issue.verdict,
        )
        # 사유 두 줄
        reason_font = _font(base, 12)
        painter.setFont(reason_font)
        painter.setPen(_color("muted"))
        for row, line in enumerate(
            _wrapped_lines(issue.reason, reason_font, right - left, _REASON_LINES)
        ):
            painter.drawText(QPointF(left, second + 33 + row * 15), line)
        painter.restore()
