"""문제 목록 테이블 모델 (docs/project/ui-spec.md 7.5).

읽기 전용이며 검수 상태 변경은 `set_status`로만 한다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt
from PyQt6.QtGui import QBrush, QColor

from barrierfree.analysis.entities import ENTITY_KIND_LABELS, EntityKind
from barrierfree.models import (
    ISSUE_KIND_LABELS,
    REVIEW_STATUS_LABELS,
    VERDICT_LABELS,
    Issue,
    IssueKind,
    IssueSource,
    ReviewStatus,
)
from barrierfree.review_state import GROUP_BY_SOURCE, GROUP_LABELS, IssueFilter, ReviewState
from barrierfree.ui import theme

_STATUS_COLORS = {
    ReviewStatus.UNREVIEWED: theme.COLORS["warn_fg"],
    ReviewStatus.CONFIRMED: theme.COLORS["info_fg"],
    ReviewStatus.DISMISSED: theme.COLORS["neutral_fg"],
}

COLUMNS = ("시간", "유형", "내용", "자동 판정", "상태")
ISSUE_ID_ROLE = Qt.ItemDataRole.UserRole
ISSUE_ROLE = Qt.ItemDataRole.UserRole + 1  # 카드 모양이 한 번에 그릴 후보 전체


def format_time(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


@dataclass(frozen=True)
class ValueComparison:
    """후보가 가리키는 값과, 대조한 쪽에서 관측한 결과. 둘 다 인식 결과이지 사실이 아니다."""

    value: str  # 대표 값(첫 값). 인식한 글자 그대로
    kind: str  # 값 종류("금액"). 모르면 빈 글
    more: int  # 대표 값 말고 더 있는 값의 수
    source_title: str  # 값을 읽은 쪽("화면 문자 인식")
    target_title: str  # 대조한 쪽("음성 인식 결과")
    target_text: str  # 대조한 쪽의 관측("해당 금액 미확인")

    @property
    def short(self) -> str:
        return f"{self.value} 외 {self.more}" if self.more else self.value


def _records(issue: Issue, key: str) -> list[dict[str, Any]]:
    if not isinstance(issue.evidence, dict):  # 오래되거나 깨진 행
        return []
    value = issue.evidence.get(key, [])
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _raw(record: object) -> str:
    """보일 수 있는 값이면 그 글, 아니면 빈 글(빈 값이나 None을 'None'으로 보이지 않는다)."""
    raw = record.get("raw") if isinstance(record, dict) else None
    return raw.strip() if isinstance(raw, str) else ""


def _kind_label(record: dict[str, Any]) -> str:
    try:
        return ENTITY_KIND_LABELS[EntityKind(str(record.get("kind", "")))]
    except ValueError:
        return ""


def _not_found(kind: str) -> str:
    return f"해당 {kind} 미확인" if kind else "해당 값 미확인"


# 후보 유형을 만든 항목을 대표 값으로 고른다. 유형과 다른 항목이 앞에 오면(예: 누락 후보의 첫 항목이
# 다른 시점에 언급된 값) 제목은 누락을 말하는데 값은 전달된 것처럼 보이기 때문이다
_TYPE_FOR_KIND = {
    IssueKind.SCREEN_VALUE_MISMATCH: "MISMATCH",
    IssueKind.SCREEN_ONLY_INFO: "ONLY",
    IssueKind.ALWAYS_ON_SCREEN: "ONLY",
    IssueKind.MENTIONED_ELSEWHERE: "ELSEWHERE",
}


def value_comparison(issue: Issue, subtitle_title: str = "자막") -> ValueComparison | None:
    """저장된 근거에서 대표 값을 읽는다. 근거에 값이 없으면 None(카드·상세는 예전 모양)."""
    if issue.source is IssueSource.M1:
        pairs = [p for p in _records(issue, "mismatched")
                 if _raw(p.get("speech")) and isinstance(p.get("subtitle"), dict)]
        missing = [m for m in _records(issue, "missing") if _raw(m)]
        count = len(pairs) + len(missing)
        if pairs:
            speech, subtitle = pairs[0]["speech"], pairs[0]["subtitle"]
            other = _raw(subtitle)
            return ValueComparison(
                _raw(speech), _kind_label(speech), count - 1, "음성 인식 결과", subtitle_title,
                f"'{other}' (다른 값)" if other else "다른 값",
            )
        if missing:
            kind = _kind_label(missing[0])
            return ValueComparison(
                _raw(missing[0]), kind, count - 1, "음성 인식 결과", subtitle_title,
                _not_found(kind),
            )
        return None
    items = [i for i in _records(issue, "unmatched") if _raw(i)]
    if not items:
        return None
    wanted = _TYPE_FOR_KIND.get(issue.kind)
    first = next((i for i in items if i.get("type") == wanted), items[0])
    kind = _kind_label(first)
    gap = first.get("gap_s")
    speech_raw = _raw({"raw": first.get("speech_raw")})
    if first.get("type") == "ELSEWHERE":
        known = isinstance(gap, int | float) and not isinstance(gap, bool) and math.isfinite(gap)
        target = f"약 {gap:.0f}초 떨어진 곳에서 확인" if known else "다른 시점에서 확인"
    elif speech_raw:
        target = f"가까운 {kind or '값'} '{speech_raw}'"
    else:
        target = _not_found(kind)
    return ValueComparison(
        _raw(first), kind, len(items) - 1, "화면 문자 인식", "음성 인식 결과", target,
    )


def card_text(issue: Issue) -> str:
    """카드의 내용을 글로 읽는다(화면 읽기 도구용)."""
    values = value_comparison(issue)
    value = f", {values.kind or '값'} {values.short}" if values else ""
    return (
        f"{ISSUE_KIND_LABELS[issue.kind]}{value}, 자동 판정 {VERDICT_LABELS[issue.verdict]}, "
        f"{REVIEW_STATUS_LABELS[issue.review_status]}, "
        f"{format_time(issue.start_s)}부터 {format_time(issue.end_s)}까지. {issue.reason}"
    )


class IssueTableModel(QAbstractTableModel):
    def __init__(self, state: ReviewState, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = state
        self._filter = IssueFilter()
        self._rows: list[Issue] = state.visible(self._filter)

    # ----- Qt 모델 -----

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation is Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        issue = self._rows[index.row()]
        if role == ISSUE_ID_ROLE:
            return issue.id
        if role == ISSUE_ROLE:
            return issue
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return card_text(issue)
        if role == Qt.ItemDataRole.ToolTipRole and index.column() == 2:
            return issue.reason
        if role == Qt.ItemDataRole.ForegroundRole:
            if index.column() == 0:
                return QBrush(QColor(theme.COLORS["primary"]))
            if index.column() == 4:
                return QBrush(QColor(_STATUS_COLORS[issue.review_status]))
            return None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        column = index.column()
        if column == 0:
            return format_time(issue.start_s)
        if column == 1:
            return GROUP_LABELS[GROUP_BY_SOURCE[issue.source]]
        if column == 2:
            return issue.reason
        if column == 3:
            return VERDICT_LABELS[issue.verdict]
        return REVIEW_STATUS_LABELS[issue.review_status]

    # ----- 조회·변경 -----

    def issue_at(self, row: int) -> Issue:
        if not 0 <= row < len(self._rows):
            raise IndexError(row)
        return self._rows[row]

    def row_of(self, issue_id: str) -> int | None:
        return next((r for r, i in enumerate(self._rows) if i.id == issue_id), None)

    def kind_label(self, issue: Issue) -> str:
        return ISSUE_KIND_LABELS[issue.kind]

    def set_filter(self, flt: IssueFilter) -> None:
        """표시할 행만 바꾼다. 분석 결과와 검수 상태는 그대로다."""
        self.beginResetModel()
        self._filter = flt
        self._rows = self._state.visible(flt)
        self.endResetModel()

    def set_status(self, issue_id: str, status: ReviewStatus) -> bool:
        """검수 상태를 바꾸고 해당 행만 갱신한다. 바뀌지 않았으면 False."""
        if not self._state.set_status(issue_id, status):
            return False
        row = self.row_of(issue_id)
        if row is None:
            return True
        if self._state.matches(self._rows[row], self._filter):
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))
        else:  # 현재 필터에서 빠지는 항목(예: 미검토만 보기에서 기각)은 목록에서 사라진다
            self.beginRemoveRows(QModelIndex(), row, row)
            del self._rows[row]
            self.endRemoveRows()
        return True
