"""자동 판정의 도형(■ 문제 의심, ▲ 검수 필요, ○ 판단 불가). 색에만 기대지 않고 구분하게 한다.

글꼴의 글리프는 작은 크기에서 뭉개지므로 도형으로 그린다. 카드 목록과 타임라인이 함께 쓴다.
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF

from barrierfree.models import Verdict


def draw_verdict_shape(painter: QPainter, box: QRectF, verdict: Verdict, ink: QColor) -> None:
    """`box` 안에 판정의 도형을 그린다. 펜과 붓은 바꾼 채로 남긴다."""
    painter.setPen(QPen(ink, 1.5))
    if verdict is Verdict.UNDETERMINED:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(box)
        return
    painter.setBrush(ink)
    if verdict is Verdict.ERROR:
        painter.drawRect(box)
        return
    painter.drawPolygon(
        QPolygonF([QPointF(box.center().x(), box.top()), box.bottomRight(), box.bottomLeft()])
    )
