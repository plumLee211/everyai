"""검수 화면의 분석 타임라인. 영상 전체 길이를 한 폭에 놓고 트랙별 구간과 재생 위치를 그린다.

자동 판정은 모양(■ ▲ ○)으로, 검수 상태는 테두리(굵게=확정, 점선=기각)로 나타내 색에만 기대지
않는다. 누르면 이동만 하고 재생하지 않는다.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFontMetrics,
    QHelpEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import QLabel, QToolTip, QVBoxLayout, QWidget

from barrierfree.analysis.timeline_tracks import Span, Track, TrackId
from barrierfree.models import ReviewStatus, Verdict
from barrierfree.ui import theme

CAPTION = (
    "■ 문제 의심 ▲ 검수 필요 ○ 판단 불가 · 굵은 테두리 확정, 점선 기각.\n"
    "빈 곳은 말·글자가 없었다는 뜻이 아닙니다. 겹쳐도 내용이 같거나 전달된 것은 아닙니다."
)
_LABEL_W = 84.0
_RIGHT_PAD = 6.0
_ROW_H = 17.0
_PAD_Y = 3.0
_MIN_W = 2.0  # 아주 짧은 구간도 보이게
_MIN_MARK_W = 13.0  # 후보는 누를 수 있고 모양이 보여야 한다
_SHAPE = 9.0
_FILLS = {
    TrackId.SPEECH: "#5B7FD9",
    TrackId.SCREEN: "#4E9A7A",
    TrackId.SUBTITLE: "#8A77C9",
    TrackId.GAP: "#9AA0AA",
}
_MARK_FILLS = {
    Verdict.ERROR: "#F6C9C5",
    Verdict.REVIEW_REQUIRED: "#FBE3A3",
    Verdict.UNDETERMINED: "#E1E4EA",
}
_INK = "#30343B"
_FADED_INK = "#7A808A"


class _Canvas(QWidget):
    seek_requested = pyqtSignal(float)
    issue_requested = pyqtSignal(str)
    activity = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks: list[Track] = []
        self.duration_s = 0.0
        self.position_s = 0.0
        self.selected: str | None = None
        self.setMinimumWidth(240)
        self.setFixedHeight(int(_PAD_Y * 2 + _ROW_H * len(TrackId)))

    # ----- 좌표 -----

    def _scale_width(self) -> float:
        return float(max(1.0, self.width() - _LABEL_W - _RIGHT_PAD))

    def x_for(self, seconds: float) -> float:
        if self.duration_s <= 0:
            return _LABEL_W
        ratio = min(1.0, max(0.0, seconds / self.duration_s))
        return _LABEL_W + ratio * self._scale_width()

    def seconds_at(self, x: float) -> float:
        ratio = min(1.0, max(0.0, (x - _LABEL_W) / self._scale_width()))
        return ratio * self.duration_s

    def row_center_y(self, track_id: TrackId) -> float:
        index = next(i for i, t in enumerate(self.tracks) if t.id is track_id)
        return _PAD_Y + _ROW_H * index + _ROW_H / 2

    def span_rect(self, row: int, span: Span) -> QRectF:
        left = self.x_for(span.start_s)
        minimum = _MIN_MARK_W if span.issue_id else _MIN_W
        width = max(minimum, self.x_for(span.end_s) - left)
        left = min(left, self.width() - _RIGHT_PAD - width)  # 끝의 구간이 밖으로 나가지 않게
        return QRectF(left, _PAD_Y + _ROW_H * row + 2, width, _ROW_H - 4)

    def spans_at(self, point: QPointF) -> list[tuple[Track, Span]]:
        row = int((point.y() - _PAD_Y) // _ROW_H)
        if point.y() < _PAD_Y or not 0 <= row < len(self.tracks):
            return []
        track = self.tracks[row]
        return [
            (track, span) for span in track.spans if self.span_rect(row, span).contains(point)
        ]

    def tooltip_at(self, point: QPointF) -> str:
        return "\n".join(span.tooltip for _, span in self.spans_at(point))

    # ----- 조작 -----

    def click_at(self, point: QPointF) -> None:
        if point.x() < _LABEL_W or self.duration_s <= 0:
            return
        ids = [span.issue_id for _, span in self.spans_at(point) if span.issue_id]
        self.activity.emit()
        if not ids:
            self.seek_requested.emit(self.seconds_at(point.x()))
            return
        # 겹친 후보는 누를 때마다 다음 것을 고른다(가려진 후보에도 닿게)
        index = (ids.index(self.selected) - 1) if self.selected in ids else len(ids) - 1
        self.issue_requested.emit(ids[index])

    def mousePressEvent(self, event: QMouseEvent | None) -> None:  # noqa: N802
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.click_at(event.position())

    def event(self, event: QEvent | None) -> bool:
        if isinstance(event, QHelpEvent) and event.type() == QEvent.Type.ToolTip:
            text = self.tooltip_at(QPointF(event.pos()))
            if text:
                # 영상에서 읽은 글자가 서식으로 해석되지 않게 순수 글자로 보인다
                QToolTip.showText(event.globalPos(), Qt.convertFromPlainText(text), self)
            else:
                QToolTip.hideText()
            return True
        return bool(super().event(event))

    # ----- 그리기 -----

    def paintEvent(self, _event: QPaintEvent | None) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text_color = QColor(theme.COLORS["neutral_fg"])
        for row, track in enumerate(self.tracks):
            top = _PAD_Y + _ROW_H * row
            painter.setPen(text_color)
            painter.drawText(
                QRectF(0, top, _LABEL_W - 6, _ROW_H),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                track.label,
            )
            lane = QRectF(_LABEL_W, top + 2, self._scale_width(), _ROW_H - 4)
            painter.fillRect(lane, QColor(theme.COLORS["neutral_bg"]))
            for span in track.spans:
                if track.id is TrackId.CANDIDATE:
                    self._paint_mark(painter, row, span)
                else:
                    self._paint_span(painter, row, track.id, span)
            if track.status:
                painter.setPen(text_color)
                status = metrics.elidedText(
                    track.status, Qt.TextElideMode.ElideRight, int(lane.width()) - 8
                )
                painter.drawText(
                    lane.adjusted(4, -2, -4, 2), Qt.AlignmentFlag.AlignVCenter, status
                )
        if self.duration_s > 0:
            x = self.x_for(self.position_s)
            painter.setPen(QPen(QColor(theme.COLORS["primary"]), 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.end()

    def _paint_span(self, painter: QPainter, row: int, track_id: TrackId, span: Span) -> None:
        rect = self.span_rect(row, span)
        color = QColor(_FILLS[track_id])
        if span.faint:  # 빗금: 불확실하거나 의심일 뿐이다
            painter.setPen(QPen(color, 1))
            painter.setBrush(Qt.BrushStyle.BDiagPattern)
            brush = painter.brush()
            brush.setColor(color)
            painter.setBrush(brush)
            painter.drawRect(rect)
        else:
            painter.fillRect(rect, color)

    def _paint_mark(self, painter: QPainter, row: int, span: Span) -> None:
        assert span.verdict is not None
        rect = self.span_rect(row, span)
        dismissed = span.review is ReviewStatus.DISMISSED
        ink = QColor(_FADED_INK if dismissed else _INK)
        pen = QPen(ink, 2.5 if span.review is ReviewStatus.CONFIRMED else 1)
        if dismissed:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(_MARK_FILLS[span.verdict]))
        painter.drawRect(rect)
        # 판정의 모양은 글자가 아니라 도형으로 그린다(좁은 칸에서도 구분되게)
        box = QRectF(rect.left() + 2, rect.center().y() - _SHAPE / 2, _SHAPE, _SHAPE)
        painter.setPen(QPen(ink, 1.5))
        if span.verdict is Verdict.UNDETERMINED:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(box)
        else:
            painter.setBrush(ink)
            if span.verdict is Verdict.ERROR:
                painter.drawRect(box)
            else:
                painter.drawPolygon(QPolygonF([
                    QPointF(box.center().x(), box.top()), box.bottomRight(), box.bottomLeft(),
                ]))
        if span.issue_id == self.selected:
            painter.setPen(QPen(QColor(theme.COLORS["primary"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-2, -2, 2, 2))


class AnalysisTimeline(QWidget):
    seek_requested = pyqtSignal(float)
    issue_requested = pyqtSignal(str)
    activity = pyqtSignal()  # 타임라인을 눌렀다(검수 시간 측정)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = _Canvas()
        self.caption_label = theme.role(QLabel(CAPTION), "caption")
        self.caption_label.setWordWrap(True)
        self.canvas.setAccessibleName("분석 타임라인")
        self.canvas.setAccessibleDescription(
            "음성 인식, 화면 글자, 자막, 검수 후보, 미분석 구간을 영상 시간 순으로 보여 줍니다. "
            "같은 내용은 후보 목록과 대조 보기에서 글로 볼 수 있습니다."
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.canvas)
        layout.addWidget(self.caption_label)
        self.canvas.seek_requested.connect(self.seek_requested)
        self.canvas.issue_requested.connect(self.issue_requested)
        self.canvas.activity.connect(self.activity)

    def set_content(self, tracks: list[Track], duration_s: float) -> None:
        self.canvas.tracks = tracks
        self.canvas.duration_s = duration_s
        self.canvas.update()

    def set_selected(self, issue_id: str | None) -> None:
        self.canvas.selected = issue_id
        self.canvas.update()

    def set_position(self, seconds: float) -> None:
        self.canvas.position_s = seconds
        self.canvas.update()
