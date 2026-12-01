"""검수 화면의 분석 타임라인. 영상 전체 길이를 한 폭에 놓고 눈금, 트랙별 구간, 재생 위치를 그린다.

목적은 문장을 한눈에 읽는 것이 아니라 인식·검수 구간을 찾아가는 것이다. 음성·화면 글자·자막은
막대만 그리고, 원문은 누르거나 키보드(←→ 구간, ↑↓ 트랙, Enter 이동)로 아래 칸에서 본다.
자동 판정은 모양(■ ▲ ○)으로, 검수 상태는 테두리(굵게=확정, 점선=기각)로 나타내 색에만 기대지
않는다. 겹치는 구간은 둘째 줄에 놓고, 그래도 넘치면 점선 테두리로 겹침을 알린다. 누르면 이동만 하고
재생하지 않는다.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
    QResizeEvent,
)
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolTip, QVBoxLayout, QWidget

from barrierfree.analysis.timeline_tracks import Span, Track, TrackId
from barrierfree.models import ReviewStatus, Verdict
from barrierfree.ui import theme
from barrierfree.ui.issue_model import format_time
from barrierfree.ui.shapes import draw_verdict_shape

LEGEND = "■ 문제 의심   ▲ 검수 필요   ○ 판단 불가"  # 늘 보이는 범례
LEGEND_DETAIL = (  # [범례 자세히]를 눌러야 보이는 설명
    "굵은 테두리 확정, 점선 기각 · 빗금 불확실·의심\n"
    "빈 곳은 말·글자가 없었다는 뜻이 아닙니다. 겹쳐도 내용이 같거나 전달된 것은 아닙니다."
)
CAPTION = f"{LEGEND} · {LEGEND_DETAIL}"
LEGEND_MORE = "범례 자세히"
LEGEND_LESS = "범례 접기"
KEY_HELP = "막대를 누르거나, 초점을 둔 뒤 ←→(구간) ↑↓(트랙) 키로 원문을 보고 Enter로 이동합니다."
_DESCRIPTION = (
    "음성 인식, 화면 글자, 자막, 검수 후보, 미분석 구간을 영상 시간 순으로 보여 줍니다. " + KEY_HELP
)
NO_DURATION = "영상 길이를 알 수 없어 시간축을 표시하지 않습니다."
_LABEL_W = 92.0
_RIGHT_PAD = 6.0
_RULER_H = 20.0
_ROW_H = 28.0  # 겹침이 없는 트랙
_ROW_H_TWO = 34.0  # 겹쳐서 두 줄을 쓰는 트랙
_PAD_Y = 2.0
_MIN_W = 2.0  # 아주 짧은 구간도 보이게
_MIN_MARK_W = 13.0  # 후보는 누를 수 있고 모양이 보여야 한다
_POINT_W = 8.0
_SHAPE = 8.0
_MIN_TEXT_W = 64.0  # 이보다 좁은 막대에는 글을 넣지 않는다
_TICK_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)
_MIN_TICK_PX = 56.0  # 12px의 "00:00"이 겹치지 않는 간격
_MIN_STEP_S = 5  # 짧은 영상도 눈금이 촘촘해지지 않게
_DETAIL_LINES = 6
_TOOLTIP_LINES = 8
LANE_BG = theme.COLORS["tile_bg"]
# 막대는 줄 바탕(LANE_BG)과 3:1 이상 대비가 나게 여유를 두고 고른다(각 3.7:1 이상).
# 막대 위 글자는 흰 바탕을 깔고 그리므로 글자 대비는 막대 색과 상관없다
FILLS = {
    TrackId.SPEECH: "#5F7BBE",
    TrackId.SCREEN: "#4C8A75",
    TrackId.SUBTITLE: "#8070B8",
    TrackId.GAP: "#7A808A",
}
_MARK_FILLS = {
    Verdict.ERROR: "#F6C9C5",
    Verdict.REVIEW_REQUIRED: "#FBE3A3",
    Verdict.UNDETERMINED: "#E1E4EA",
}
_INK = "#30343B"  # 후보 막대의 외곽선. 채움이 옅어도 범위는 이 선(11:1 이상)으로 구분된다
_FADED_INK = "#7A808A"
_MARK_PEN = 1.5  # 미검토
_CONFIRMED_PEN = 3.0  # 확정은 굵은 테두리
_SELECTED_BAND = QColor(47, 91, 208, 30)  # 선택한 후보의 시간 범위(primary, 옅게)


def _limited(lines: list[str], limit: int) -> str:
    shown = lines[:limit]
    if len(lines) > limit:
        shown.append(f"외 {len(lines) - limit}건 — '대조 보기'에서 모두 볼 수 있습니다.")
    return "\n".join(shown)


class _Canvas(QWidget):
    seek_requested = pyqtSignal(float)
    issue_requested = pyqtSignal(str)
    picked = pyqtSignal(str)  # 누른 구간의 전체 글(없으면 빈 글)
    activity = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks: list[Track] = []
        self.duration_s = 0.0
        self.position_s = 0.0
        self.selected: str | None = None
        self._cursor: tuple[int, int] | None = None  # 키보드로 고른 (트랙 줄, 구간 번호)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._tops: list[float] = []
        # 눈금과 막대를 그려 둔 한 장. 재생 위치만 바뀌면 다시 그리지 않는다
        self._layer: QPixmap | None = None
        self.layer_renders = 0
        self.setMinimumWidth(240)
        self.fit_height()

    # ----- 좌표 -----

    def fit_height(self) -> None:
        self._tops = []
        top = _PAD_Y + _RULER_H
        for track in self.tracks:
            self._tops.append(top)
            top += self._row_height(track)
        rows = top - _PAD_Y - _RULER_H if self.tracks else _ROW_H * len(TrackId)
        self.setFixedHeight(int(_RULER_H + rows + _PAD_Y * 2))

    def invalidate(self) -> None:
        """보이는 내용이 바뀌었다. 다음에 그릴 때 막대 층을 새로 만든다."""
        self._layer = None
        self.update()

    def resizeEvent(self, event: QResizeEvent | None) -> None:  # noqa: N802
        self._layer = None
        super().resizeEvent(event)

    def _row_height(self, track: Track) -> float:
        return _ROW_H_TWO if track.lanes > 1 else _ROW_H

    def _row_top(self, row: int) -> float:
        return self._tops[row]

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

    def ticks(self) -> list[int]:
        """눈금의 시각(초). 글자가 겹치지 않는 간격을 폭과 길이에서 고른다."""
        if self.duration_s <= 0:
            return []
        per_second = self._scale_width() / self.duration_s
        step = next(
            (s for s in _TICK_STEPS if s >= _MIN_STEP_S and s * per_second >= _MIN_TICK_PX),
            _TICK_STEPS[-1],
        )
        return list(range(0, int(self.duration_s) + 1, step))

    @staticmethod
    def tick_label(seconds: float) -> str:
        return format_time(seconds)

    def row_center_y(self, track_id: TrackId) -> float:
        row = next(i for i, t in enumerate(self.tracks) if t.id is track_id)
        return self._row_top(row) + self._row_height(self.tracks[row]) / 2

    def span_rect(self, row: int, span: Span) -> QRectF:
        track = self.tracks[row]
        left = self.x_for(span.start_s)
        if span.point and not span.issue_id:
            left, width = left - _POINT_W / 2, _POINT_W
        else:
            minimum = _MIN_MARK_W if span.issue_id else _MIN_W
            width = max(minimum, self.x_for(span.end_s) - left)
        left = min(left, self.width() - _RIGHT_PAD - width)  # 끝의 구간이 밖으로 나가지 않게
        inner = self._row_height(track) - 4
        height = (inner - 1) / 2 if track.lanes > 1 else inner
        top = self._row_top(row) + 2 + span.lane * (height + 1)
        return QRectF(left, top, width, height)

    def bar_label(self, row: int, span: Span) -> str:
        """막대 안에 적을 짧은 글. 대부분 비어 있다(원문은 아래 칸에서 본다)."""
        track = self.tracks[row]
        if track.id not in (TrackId.CANDIDATE, TrackId.GAP):
            return ""
        if self.span_rect(row, span).width() < _MIN_TEXT_W:
            return ""
        ordered = sorted(track.spans, key=lambda s: (s.lane, s.start_s, s.end_s))
        previous = ""
        for other in ordered:
            if other is span:
                break
            if other.lane == span.lane:
                previous = other.text
        return "" if span.text == previous else span.text

    # ----- 키보드 -----

    def cursor_span(self) -> Span | None:
        if self._cursor is None:
            return None
        row, index = self._cursor
        if row >= len(self.tracks) or index >= len(self.tracks[row].spans):
            return None
        return self.tracks[row].spans[index]

    def clear_cursor(self) -> None:
        self._cursor = None
        self.setAccessibleDescription(_DESCRIPTION)
        self.update()

    def _ordered(self, row: int) -> list[int]:
        spans = self.tracks[row].spans
        return sorted(range(len(spans)), key=lambda i: (spans[i].start_s, spans[i].end_s, i))

    def _move_to(self, row: int, index: int) -> None:
        """구간을 고르고 원문을 보인다. 영상은 Enter를 누를 때만 옮긴다."""
        self._cursor = (row, index)
        span = self.tracks[row].spans[index]
        self.setAccessibleDescription(f"{self.tracks[row].label}: {span.tooltip}")
        self.activity.emit()
        self.picked.emit(span.tooltip)
        self.update()

    def _first_cursor(self) -> bool:
        for row in range(len(self.tracks)):
            if self.tracks[row].spans:
                self._move_to(row, self._ordered(row)[0])
                return True
        return False

    def _step(self, rows: int, spans: int) -> None:
        current = self.cursor_span()
        if current is None or self._cursor is None:
            self._first_cursor()
            return
        row, index = self._cursor
        if spans:
            ordered = self._ordered(row)
            position = min(len(ordered) - 1, max(0, ordered.index(index) + spans))
            self._move_to(row, ordered[position])
            return
        target = row + rows
        while 0 <= target < len(self.tracks) and not self.tracks[target].spans:
            target += rows
        if 0 <= target < len(self.tracks):
            candidates = self.tracks[target].spans
            nearest = min(
                self._ordered(target),
                key=lambda i: (
                    max(candidates[i].start_s - current.start_s,
                        current.start_s - candidates[i].end_s, 0.0),
                    candidates[i].start_s,
                ),
            )
            self._move_to(target, nearest)

    def _activate(self) -> None:
        """Enter: 고른 구간을 누른 것과 같다."""
        span = self.cursor_span()
        if span is None or self.duration_s <= 0:
            return
        self.activity.emit()
        self.picked.emit(span.tooltip)
        if span.issue_id:
            self.issue_requested.emit(span.issue_id)
        else:
            self.seek_requested.emit(span.start_s)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:  # noqa: N802
        if event is None:
            return
        moves = {
            Qt.Key.Key_Left: (0, -1), Qt.Key.Key_Right: (0, 1),
            Qt.Key.Key_Up: (-1, 0), Qt.Key.Key_Down: (1, 0),
        }
        key = Qt.Key(event.key())
        if key in moves:
            self._step(*moves[key])
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._activate()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def focusInEvent(self, event: QFocusEvent | None) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent | None) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def spans_at(self, point: QPointF) -> list[tuple[Track, Span]]:
        for row, track in enumerate(self.tracks):
            top = self._row_top(row)
            if top <= point.y() < top + self._row_height(track):
                return [
                    (track, span)
                    for span in track.spans
                    if self.span_rect(row, span).contains(point)
                ]
        return []

    def tooltip_at(self, point: QPointF) -> str:
        return _limited([span.tooltip for _, span in self.spans_at(point)], _TOOLTIP_LINES)

    # ----- 조작 -----

    def click_at(self, point: QPointF) -> None:
        if point.x() < _LABEL_W or self.duration_s <= 0:
            return
        hits = [span for _, span in self.spans_at(point)]
        self._cursor = next(
            (
                (row, index)
                for row, track in enumerate(self.tracks)
                for index, span in enumerate(track.spans)
                if hits and span is hits[-1]
            ),
            None,
        )
        ids = [span.issue_id for span in hits if span.issue_id]
        self.activity.emit()
        self.picked.emit(_limited([span.tooltip for span in hits], _DETAIL_LINES))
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
        ratio = self.devicePixelRatioF()
        if self._layer is None or self._layer.devicePixelRatio() != ratio:
            self._layer = self._render_layer(ratio)
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._layer)
        span = self.cursor_span()
        if span is None and self.hasFocus():  # 고른 구간이 없어도 초점의 위치는 보인다
            painter.setPen(QPen(QColor(theme.COLORS["primary"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
        if span is not None and self._cursor is not None and self.hasFocus():
            painter.setPen(QPen(QColor(theme.COLORS["text"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.span_rect(self._cursor[0], span).adjusted(-2, -2, 2, 2))
        if self.duration_s > 0:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            x = self.x_for(self.position_s)
            painter.setPen(QPen(QColor(theme.COLORS["primary"]), 2))
            painter.drawLine(QPointF(x, _RULER_H - 3), QPointF(x, self.height()))
        painter.end()

    def _render_layer(self, ratio: float) -> QPixmap:
        self.layer_renders += 1
        layer = QPixmap(max(1, int(self.width() * ratio)), max(1, int(self.height() * ratio)))
        layer.setDevicePixelRatio(ratio)
        layer.fill(Qt.GlobalColor.transparent)
        painter = QPainter(layer)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = self.font()
        self._paint_ruler(painter, base)
        text_color = QColor(theme.COLORS["neutral_fg"])
        for row, track in enumerate(self.tracks):
            top, height = self._row_top(row), self._row_height(track)
            painter.setFont(self._font(base, 12))
            painter.setPen(text_color)
            painter.drawText(
                QRectF(0, top, _LABEL_W - 6, height),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                track.label,
            )
            lane = QRectF(_LABEL_W, top + 2, self._scale_width(), height - 4)
            painter.fillRect(lane, QColor(LANE_BG))
            if self.duration_s > 0:
                for span in track.spans:
                    if track.id is TrackId.CANDIDATE:
                        self._paint_mark(painter, base, row, span)
                    else:
                        self._paint_span(painter, base, row, track.id, span)
            if track.status:
                painter.setFont(self._font(base, 12))
                painter.setPen(text_color)
                self._elided(painter, lane.adjusted(4, -2, -4, 2), track.status)
        self._paint_selected_band(painter)
        painter.end()
        return layer

    def selected_range(self) -> tuple[float, float] | None:
        """선택한 후보의 시간 범위. 후보 트랙에서 찾는다."""
        if self.selected is None:
            return None
        for track in self.tracks:
            if track.id is TrackId.CANDIDATE:
                for span in track.spans:
                    if span.issue_id == self.selected:
                        return span.start_s, span.end_s
        return None

    def _paint_selected_band(self, painter: QPainter) -> None:
        """선택한 후보의 시간을 모든 트랙에 걸쳐 옅게 칠해, 같은 시간의 관측을 함께 보게 한다."""
        chosen = self.selected_range()
        if chosen is None or self.duration_s <= 0 or not self._tops:
            return
        left = self.x_for(chosen[0])
        width = max(_MIN_MARK_W, self.x_for(chosen[1]) - left)
        bottom = self._tops[-1] + self._row_height(self.tracks[-1])
        painter.fillRect(QRectF(left, self._tops[0], width, bottom - self._tops[0]),
                         _SELECTED_BAND)

    @staticmethod
    def _font(base: QFont, pixels: int) -> QFont:
        font = QFont(base)
        font.setPixelSize(pixels)
        return font

    @staticmethod
    def _elided(painter: QPainter, rect: QRectF, text: str) -> None:
        shown = QFontMetricsF(painter.font()).elidedText(
            " ".join(text.split()), Qt.TextElideMode.ElideRight, rect.width()
        )
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, shown)

    def _paint_ruler(self, painter: QPainter, base: QFont) -> None:
        painter.setFont(self._font(base, 12))
        color = QColor(theme.COLORS["muted"])
        for tick in self.ticks():
            x = self.x_for(tick)
            painter.setPen(QPen(QColor(theme.COLORS["border"]), 1))
            painter.drawLine(QPointF(x, _RULER_H - 4), QPointF(x, _RULER_H + 1))
            text = self.tick_label(tick)
            width = QFontMetricsF(painter.font()).horizontalAdvance(text)
            left = min(max(x - width / 2, _LABEL_W), self.width() - _RIGHT_PAD - width)
            painter.setPen(color)
            painter.drawText(
                QRectF(left, 0, width + 2, _RULER_H - 4), Qt.AlignmentFlag.AlignBottom, text
            )

    def _paint_span(
        self, painter: QPainter, base: QFont, row: int, track_id: TrackId, span: Span
    ) -> None:
        rect = self.span_rect(row, span)
        color = QColor(FILLS[track_id])
        if span.point:  # 한 순간은 마름모로 그려 길이가 있는 구간과 구분한다
            center = rect.center()
            half = min(_POINT_W, rect.height()) / 2
            painter.setPen(QPen(color, 1))
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([
                QPointF(center.x(), center.y() - half), QPointF(center.x() + half, center.y()),
                QPointF(center.x(), center.y() + half), QPointF(center.x() - half, center.y()),
            ]))
            return
        if span.faint:  # 빗금: 불확실하거나 의심일 뿐이다
            painter.setPen(QPen(color, 1))
            painter.setBrush(Qt.BrushStyle.BDiagPattern)
            brush = painter.brush()
            brush.setColor(color)
            painter.setBrush(brush)
            painter.drawRect(rect)
        else:
            # 붙어 있는 구간이 한 덩어리로 보이지 않게 끝에 1px 틈을 둔다(시간 좌표는 그대로다)
            painter.fillRect(rect.adjusted(0, 0, -1 if rect.width() > 3 else 0, 0), color)
        if span.overflow:
            painter.setPen(QPen(QColor(_FADED_INK), 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
        label = self.bar_label(row, span)
        if label:
            painter.setFont(self._font(base, 12))
            inner = rect.adjusted(4, -2, -3, 2)
            metrics = QFontMetricsF(painter.font())
            shown = metrics.elidedText(label, Qt.TextElideMode.ElideRight, inner.width())
            painter.fillRect(  # 빗금이나 색 위에서도 읽히게 바탕을 깐다
                QRectF(inner.left() - 1, rect.top() + 1,
                       metrics.horizontalAdvance(shown) + 2, rect.height() - 2),
                QColor(theme.COLORS["surface"]),
            )
            painter.setPen(QColor(_INK))
            self._elided(painter, inner, label)

    def _paint_mark(self, painter: QPainter, base: QFont, row: int, span: Span) -> None:
        assert span.verdict is not None
        rect = self.span_rect(row, span)
        dismissed = span.review is ReviewStatus.DISMISSED
        ink = QColor(_FADED_INK if dismissed else _INK)
        pen = QPen(ink, _CONFIRMED_PEN if span.review is ReviewStatus.CONFIRMED else _MARK_PEN)
        if dismissed or span.overflow:
            pen.setStyle(Qt.PenStyle.DashLine if dismissed else Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.setBrush(QColor(_MARK_FILLS[span.verdict]))
        painter.drawRect(rect)
        size = min(_SHAPE, rect.height() - 3)
        box = QRectF(rect.left() + 2.5, rect.center().y() - size / 2, size, size)
        draw_verdict_shape(painter, box, span.verdict, ink)
        text_left = box.right() + 4
        label = self.bar_label(row, span)
        if label:
            painter.setFont(self._font(base, 12))
            painter.setPen(ink)
            self._elided(
                painter,
                QRectF(text_left, rect.top() - 2, rect.right() - text_left - 2,
                       rect.height() + 4),
                label,
            )
        if span.issue_id == self.selected:
            painter.setPen(QPen(QColor(theme.COLORS["primary"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5))


class AnalysisTimeline(QWidget):
    seek_requested = pyqtSignal(float)
    issue_requested = pyqtSignal(str)
    activity = pyqtSignal()  # 타임라인을 눌렀다(검수 시간 측정)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = _Canvas()
        self.legend_label = theme.role(QLabel(LEGEND), "caption")  # 짧아서 줄이지 않는다
        self.legend_button = QPushButton(LEGEND_MORE)
        theme.link(self.legend_button)
        self.legend_button.setCheckable(True)
        self.legend_button.setAccessibleName("범례 설명 펼치기")
        # 설명은 마우스를 올려야 보이는 툴팁이 아니라 눌러서(키보드로도) 펼친다
        self.caption_label = theme.role(QLabel(LEGEND_DETAIL), "caption")
        self.caption_label.setWordWrap(True)
        theme.shrinkable(self.caption_label)
        self.caption_label.setHidden(True)
        # 누른 구간의 전체 글, 또는 시간축을 그대로 믿을 수 없는 이유
        self.detail_label = QLabel("")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextFormat(Qt.TextFormat.PlainText)  # 영상에서 읽은 글자다
        self.detail_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        theme.shrinkable(self.detail_label)
        self.detail_label.setHidden(True)
        self._warning = ""
        self._picked = ""
        self.canvas.setAccessibleName("분석 타임라인")
        self.canvas.setAccessibleDescription(_DESCRIPTION)
        self.canvas.setToolTipDuration(8000)
        self.legend_label.setToolTip(KEY_HELP)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.canvas)
        legend = QHBoxLayout()
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(8)
        legend.addWidget(self.legend_label)
        legend.addWidget(self.legend_button)
        legend.addStretch(1)
        layout.addLayout(legend)
        layout.addWidget(self.caption_label)
        self.legend_button.toggled.connect(self._toggle_legend)
        layout.addWidget(self.detail_label)
        self.canvas.seek_requested.connect(self.seek_requested)
        self.canvas.issue_requested.connect(self.issue_requested)
        self.canvas.activity.connect(self.activity)
        self.canvas.picked.connect(self._show_picked)

    def _toggle_legend(self, is_open: bool) -> None:
        self.caption_label.setHidden(not is_open)
        self.legend_button.setText(LEGEND_LESS if is_open else LEGEND_MORE)
        self.legend_button.setAccessibleName("범례 설명 접기" if is_open else "범례 설명 펼치기")

    def set_content(self, tracks: list[Track], duration_s: float) -> None:
        """트랙을 바꾼다. 누른 구간의 글은 남긴다(검수 상태만 바뀌어도 다시 불린다)."""
        self.canvas.tracks = tracks
        self.canvas.duration_s = duration_s
        self.canvas.fit_height()
        warnings = [] if duration_s > 0 else [NO_DURATION]
        wrong = ", ".join(f"{t.label} {t.invalid}건" for t in tracks if t.invalid)
        if wrong:
            warnings.append(f"시간이 잘못되어 타임라인에 놓지 않은 항목: {wrong}")
        self._warning = "\n".join(warnings)
        self._show_picked(self._picked)
        self.canvas.invalidate()

    def clear_picked(self) -> None:
        """다른 분석을 열 때 앞 분석에서 누르거나 고른 것을 지운다."""
        self.canvas.clear_cursor()
        self._show_picked("")

    def _show_picked(self, text: str) -> None:
        self._picked = text
        shown = "\n".join(part for part in (self._warning, text) if part)
        self.detail_label.setText(shown)
        self.detail_label.setHidden(not shown)

    def set_selected(self, issue_id: str | None) -> None:
        if issue_id != self.canvas.selected:
            self.canvas.selected = issue_id
            self.canvas.invalidate()

    def set_position(self, seconds: float) -> None:
        self.canvas.position_s = seconds
        self.canvas.update()
