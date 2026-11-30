"""검수 화면 (SCR-03, docs/project/ui-spec.md 7장).

원칙
- 문제를 선택하면 해당 시점으로 이동하되 자동 재생하지 않는다.
- 검수 후에는 건수와 목록만 갱신하고, 자동으로 다음 항목으로 넘어가지 않는다.
- 필터는 표시만 바꾼다. 선택 항목이 필터에서 빠지면 상세 선택을 해제한다.
- 재생 실패나 저장 실패는 알리되, 가능한 범위에서 검수를 계속할 수 있게 한다.
- 앱의 지적은 '검수 후보'다. 신뢰도 수치는 보이지 않고 불확실하다는 사실만 말로 알린다.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from PyQt6.QtCore import QItemSelection, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from barrierfree.analysis.compare_rows import CompareData
from barrierfree.analysis.timeline_tracks import build_tracks
from barrierfree.models import (
    ISSUE_KIND_LABELS,
    REVIEW_STATUS_LABELS,
    VERDICT_LABELS,
    Issue,
    IssueSource,
    ReviewStatus,
    Verdict,
)
from barrierfree.review_state import (
    GROUP_LABELS,
    ExportError,
    IssueFilter,
    KindGroup,
    ReviewState,
    SaveError,
)
from barrierfree.ui import theme
from barrierfree.ui.compare_view import CompareView
from barrierfree.ui.dialogs import Dialogs
from barrierfree.ui.issue_model import ISSUE_ID_ROLE, IssueTableModel, format_time
from barrierfree.ui.limits import LIMITS_TEXT, LIMITS_TITLE
from barrierfree.ui.suggestion_panel import SuggestionPanel
from barrierfree.ui.timeline import AnalysisTimeline

_STATUS_TONES = {
    ReviewStatus.UNREVIEWED: "warn",
    ReviewStatus.CONFIRMED: "success",
    ReviewStatus.DISMISSED: "danger",
}
NO_SELECTION = "후보를 선택하면 상세 내용이 표시됩니다."
NO_MATCH = "조건에 해당하는 항목이 없습니다."
NO_CANDIDATES = (
    "검수 후보가 0건입니다. 문제가 없다는 뜻이 아닙니다. "
    "위의 분석 안내와 '대조 보기'를 확인하세요."
)
_UNCERTAIN_BELOW = 0.5  # 이 값 미만이면 'AI 인식이 불확실'을 함께 알린다(D-07 미확정, 임시값)


class PlayerLike(Protocol):
    playback_failed: pyqtSignal
    activity: pyqtSignal  # 재생/탐색 같은 조작이 있었다(검수 시간 측정용)
    position_changed: pyqtSignal  # 재생 위치(초)

    def load(self, path: Path) -> None: ...
    def seek(self, seconds: float) -> None: ...
    def pause(self) -> None: ...
    def is_playing(self) -> bool: ...


def uncertainty_text(issue: Issue) -> str:
    """불확실하면 그 사실을 알린다. 신뢰도 수치는 오류 확률처럼 읽혀 화면에 보이지 않는다."""
    uncertain = issue.verdict is Verdict.UNDETERMINED or (
        issue.confidence is not None and issue.confidence < _UNCERTAIN_BELOW
    )
    return "인식이 불확실한 항목입니다. 원본 영상을 확인하세요." if uncertain else ""


class ReviewPage(QWidget):
    new_analysis_requested = pyqtSignal()
    activity = pyqtSignal()  # 사용자 상호작용이 있었다(검수 시간 측정용)

    def __init__(
        self,
        dialogs: Dialogs,
        player_factory: Callable[[], PlayerLike],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._dialogs = dialogs
        self._state: ReviewState | None = None
        self._model: IssueTableModel | None = None
        self._video_path: Path | None = None
        self._selected: str | None = None
        self._loading = False
        self._compare_data: CompareData | None = None

        # 상단 요약 (REV-01~07)
        self.video_name_label = QLabel("")
        self.total_label = QLabel("")
        self.unreviewed_label = QLabel("")
        self.confirmed_label = QLabel("")
        self.dismissed_label = QLabel("")
        self.verdict_summary_label = QLabel("")
        self.new_analysis_button = QPushButton("새 영상 분석")
        self.export_button = QPushButton("CSV 내보내기")
        self.metrics_button = QPushButton("지표 내보내기")
        self.limits_button = QPushButton("점검 범위")
        self.notices_label = QLabel("")
        self.notices_label.setWordWrap(True)

        # 영상 (좌)
        self.player = player_factory()
        self.player_error_label = QLabel("")
        self.player_error_label.setWordWrap(True)

        self.timeline = AnalysisTimeline()
        self.suggestion_panel = SuggestionPanel()

        # 후보 목록 (우)
        self.group_filter = QComboBox()
        for group, label in GROUP_LABELS.items():
            self.group_filter.addItem(label, group)
        self.status_filter = QComboBox()
        self.status_filter.addItem("전체 상태", None)
        for status, label in REVIEW_STATUS_LABELS.items():
            self.status_filter.addItem(label, status)
        self.verdict_filter = QComboBox()
        self.verdict_filter.addItem("전체 판정", None)
        for verdict, label in VERDICT_LABELS.items():
            self.verdict_filter.addItem(label, verdict)
        self.table_view = QTableView()
        self.table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_view.setShowGrid(False)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.horizontalHeader().setVisible(False)
        self.table_view.horizontalHeader().setStretchLastSection(False)
        self.empty_label = QLabel("")
        self.empty_label.setWordWrap(True)

        # 하단 상세 (DET-01~10)
        self.detail_hint_label = QLabel(NO_SELECTION)
        self.kind_label = QLabel("")
        self.span_label = QLabel("")
        self.reason_label = QLabel("")
        self.speech_title_label = QLabel("음성 인식 내용")
        self.speech_label = QLabel("")
        self.compare_title_label = QLabel("자막")
        self.compare_label = QLabel("")
        self.verdict_label = QLabel("")
        self.confidence_label = QLabel("")
        self.status_label = QLabel("")
        self.confirm_button = QPushButton("확정")
        self.dismiss_button = QPushButton("기각")
        self.reset_button = QPushButton("미검토로 되돌리기")
        for label in (self.reason_label, self.speech_label, self.compare_label,
                      self.confidence_label, self.notices_label):
            label.setWordWrap(True)

        self.video_name_label.setStyleSheet("font-weight: 600;")
        self.total_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        for label, tone in ((self.unreviewed_label, "warn"), (self.confirmed_label, "success"),
                            (self.dismissed_label, "danger")):
            label.setProperty("chip", True)
            label.setProperty("tone", tone)
        theme.role(self.verdict_summary_label, "caption")
        self.status_label.setProperty("chip", True)
        self.status_label.setProperty("tone", "neutral")
        theme.role(self.detail_hint_label, "caption")
        theme.role(self.confidence_label, "caption")
        theme.role(self.span_label, "section")
        theme.role(self.reason_label, "muted")
        for title in (self.speech_title_label, self.compare_title_label):
            theme.role(title, "caption")
        theme.primary(self.confirm_button)
        self._build_layout()
        self.new_analysis_button.clicked.connect(self.new_analysis_requested.emit)
        self.export_button.clicked.connect(self._export)
        self.metrics_button.clicked.connect(self._export_metrics)
        self.limits_button.clicked.connect(self._show_limits)
        self.confirm_button.clicked.connect(lambda: self._review(ReviewStatus.CONFIRMED))
        self.dismiss_button.clicked.connect(lambda: self._review(ReviewStatus.DISMISSED))
        self.reset_button.clicked.connect(lambda: self._review(ReviewStatus.UNREVIEWED))
        for combo in (self.group_filter, self.status_filter, self.verdict_filter):
            combo.currentIndexChanged.connect(self._apply_filter)
        self.player.playback_failed.connect(self._on_playback_failed)
        self.player.activity.connect(self.activity.emit)  # 플레이어 조작도 검수 활동이다
        # 재생 위치의 변화는 조작이 아니므로 검수 활동으로 세지 않는다(재생 중 시간은 따로 센다)
        self.player.position_changed.connect(self.timeline.set_position)
        self.timeline.seek_requested.connect(self.player.seek)  # 이동만 하고 재생하지 않는다
        self.timeline.issue_requested.connect(self._open_issue_from_timeline)
        self.timeline.activity.connect(self.activity.emit)
        self.suggestion_panel.activity.connect(self.activity.emit)
        self._show_detail(None)

    def _build_layout(self) -> None:
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.video_name_label)
        top.addSpacing(12)
        for widget in (self.unreviewed_label, self.confirmed_label, self.dismissed_label):
            top.addWidget(widget)
        top.addStretch(1)
        top.addWidget(self.limits_button)
        top.addWidget(self.new_analysis_button)
        top.addWidget(self.metrics_button)
        top.addWidget(self.export_button)

        list_card = theme.card((16, 16, 16, 16), 10)
        list_layout = list_card.layout()
        assert isinstance(list_layout, QVBoxLayout)
        list_layout.addWidget(self.total_label)
        filters = QHBoxLayout()
        for combo in (self.group_filter, self.status_filter, self.verdict_filter):
            filters.addWidget(combo)
        filters.addStretch(1)
        list_layout.addLayout(filters)
        list_layout.addWidget(self.table_view, 1)
        list_layout.addWidget(self.empty_label)
        list_layout.addWidget(self.verdict_summary_label)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.player, 1)
        left_layout.addWidget(self.player_error_label)
        left_layout.addWidget(self.timeline)  # 오른쪽의 어느 탭에서도 보인다

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)
        self.tabs = QTabWidget()
        self.tabs.addTab(list_card, "후보 목록")
        self.compare_view = CompareView()
        self.tabs.addTab(self.compare_view, "대조 보기")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.compare_view.seek_requested.connect(self._seek_from_compare)
        self.compare_view.issue_requested.connect(self._open_issue)
        self.compare_view.activity.connect(self.activity)
        splitter.addWidget(left)
        splitter.addWidget(self.tabs)
        splitter.setSizes([60, 40])  # 좌 약 60%, 우 약 40%

        detail = theme.card((16, 14, 16, 14), 10)
        self.detail_card = detail
        detail_layout = detail.layout()
        assert isinstance(detail_layout, QVBoxLayout)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self.span_label)
        head.addWidget(self.kind_label)
        head.addStretch(1)
        head.addWidget(self.status_label)
        detail_layout.addLayout(head)
        detail_layout.addWidget(self.reason_label)
        compare = QHBoxLayout()
        compare.setSpacing(12)
        for kind, title, body in (
            ("speech", self.speech_title_label, self.speech_label),
            ("subtitle", self.compare_title_label, self.compare_label),
        ):
            box = QFrame()
            box.setProperty("compare", kind)
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(12, 10, 12, 10)
            box_layout.addWidget(title)
            box_layout.addWidget(body)
            box_layout.addStretch(1)
            compare.addWidget(box, 1)
        compare.addWidget(self.suggestion_panel, 2)
        detail_layout.addLayout(compare)
        meta = QHBoxLayout()
        meta.addWidget(self.verdict_label)
        meta.addWidget(self.confidence_label, 1)
        detail_layout.addLayout(meta)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self.detail_hint_label, 1)
        for button in (self.reset_button, self.dismiss_button, self.confirm_button):
            actions.addWidget(button)
        detail_layout.addLayout(actions)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 16)
        layout.setSpacing(12)
        layout.addLayout(top)
        layout.addWidget(self.notices_label)
        layout.addWidget(splitter, 1)
        layout.addWidget(detail)

    # ----- 불러오기 -----

    @property
    def selected_issue_id(self) -> str | None:
        return self._selected

    def pause_playback(self) -> None:
        """검수 화면을 떠날 때 재생을 멈춘다."""
        self.player.pause()
        self.flush_edits()

    def flush_edits(self) -> None:
        """고치던 제안 문구를 저장한다."""
        self.suggestion_panel.flush()

    def is_playing(self) -> bool:
        """영상을 재생 중인가. 보고 있는 시간도 검수 시간으로 세기 위해 쓴다."""
        return self.player.is_playing()

    def load(self, state: ReviewState, video_path: Path | None) -> None:
        self.flush_edits()  # 앞 분석의 문구는 앞 분석에 저장한다
        self._loading = True
        self._state = state
        self._video_path = video_path
        self._selected = None
        for combo in (self.group_filter, self.status_filter, self.verdict_filter):
            combo.setCurrentIndex(0)
        self._model = IssueTableModel(state)
        self.table_view.setModel(self._model)
        self.table_view.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.table_view.resizeColumnsToContents()
        self.table_view.setColumnHidden(1, True)  # 유형·자동 판정은 상세 패널에서 본다
        self.table_view.setColumnHidden(3, True)
        self.table_view.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self._loading = False

        self.video_name_label.setText(f"검수  /  {state.session.video_name}")
        notices = "\n".join(state.notices())
        self.notices_label.setText(notices)
        self.notices_label.setVisible(bool(notices))
        self.player_error_label.setText("")
        if video_path is not None and video_path.exists():
            self.player.load(video_path)
        elif video_path is not None:
            self._on_playback_failed("영상 파일을 찾을 수 없습니다.")
        self._refresh_summary()
        self._show_detail(None)
        self._refresh_empty_label()
        self.tabs.setCurrentIndex(0)
        self._compare_data = state.compare_data()
        self.compare_view.set_content(self._compare_data, state.issues, state.notes())
        self._refresh_timeline()
        self.timeline.set_position(0.0)

    def _refresh_timeline(self) -> None:
        if self._state is None:
            return
        session = self._state.session
        tracks = build_tracks(
            self._compare_data, self._state.issues, self._state.notes(), session.subtitle_source
        )
        self.timeline.set_content(tracks, session.video_duration_s)

    def _open_issue_from_timeline(self, issue_id: str) -> None:
        if self._state is None:
            return
        self._open_issue(issue_id)
        # 이미 선택된 행은 선택 신호가 다시 나오지 않으므로 이동을 직접 한다
        self.player.seek(self._state.get(issue_id).start_s)

    # ----- 실증 지표·안내 -----

    def _export_metrics(self) -> None:
        if self._state is None:
            return
        self.activity.emit()
        path = self._dialogs.ask_save_csv(self._state.suggested_metrics_name())
        if path is None:
            return
        try:
            saved = self._state.export_metrics(path)
        except ExportError as error:
            self._dialogs.warn("내보내기 실패", str(error))
            return
        self._dialogs.info(
            "저장 완료",
            f"실증 지표를 저장했습니다: {saved}\n"
            "발화, 화면 글자, 지적 사유, 영상 이름과 경로는 들어 있지 않습니다. "
            "보내기 전에 내용을 확인해 주세요.",
        )

    def _show_limits(self) -> None:
        self.activity.emit()
        self._dialogs.info(LIMITS_TITLE, LIMITS_TEXT)

    # ----- 대조 보기 -----

    def _on_tab_changed(self, index: int) -> None:
        self.detail_card.setVisible(index == 0)  # 상세와 확정·기각은 문제 목록의 것이다
        if not self._loading and self._state is not None:
            self.activity.emit()

    def _seek_from_compare(self, seconds: float) -> None:
        self.player.seek(seconds)  # 이동만 하고 재생하지 않는다

    def _open_issue(self, issue_id: str) -> None:
        if self._state is None:
            return
        self.tabs.setCurrentIndex(0)
        for combo in (self.group_filter, self.status_filter, self.verdict_filter):
            combo.setCurrentIndex(0)  # 필터에 가려진 지적도 보이게 한다
        row = self._model.row_of(issue_id) if self._model else None
        if row is None:
            return
        self.table_view.selectRow(row)
        self._selected = issue_id
        self._show_detail(self._state.get(issue_id))

    # ----- 선택·상세 -----

    def _current_filter(self) -> IssueFilter:
        group = self.group_filter.currentData()
        status = self.status_filter.currentData()
        verdict = self.verdict_filter.currentData()
        return IssueFilter(
            group=group if isinstance(group, KindGroup) else KindGroup.ALL,
            status=status if isinstance(status, ReviewStatus) else None,
            verdict=verdict if isinstance(verdict, Verdict) else None,
        )

    def _apply_filter(self, *_args: object) -> None:
        if self._loading or self._model is None or self._state is None:
            return
        self.activity.emit()
        flt = self._current_filter()
        self._model.set_filter(flt)
        self._selected = self._state.keep_selection(self._selected, flt)
        row = self._model.row_of(self._selected) if self._selected else None
        if row is not None:
            self.table_view.selectRow(row)
        self._show_detail(self._state.get(self._selected) if self._selected else None)
        self._refresh_empty_label()

    def _on_selection_changed(self, selected: QItemSelection, _deselected: QItemSelection) -> None:
        if self._loading or self._state is None:
            return
        indexes = self.table_view.selectionModel().selectedRows()
        if not indexes:
            return  # 선택 해제(필터 변경 등)는 호출한 쪽이 상세를 정리한다
        self.activity.emit()
        issue_id = indexes[0].data(ISSUE_ID_ROLE)
        self._selected = str(issue_id)
        issue = self._state.get(self._selected)
        self.player.seek(issue.start_s)  # 이동만 하고 재생하지 않는다
        self._show_detail(issue)

    def _show_detail(self, issue: Issue | None) -> None:
        has = issue is not None
        self.timeline.set_selected(issue.id if issue is not None else None)
        self._show_suggestion(issue)
        for button in (self.confirm_button, self.dismiss_button, self.reset_button):
            button.setEnabled(has)
        self.detail_hint_label.setText("" if has else NO_SELECTION)
        if issue is None:
            for label in (self.kind_label, self.span_label, self.reason_label, self.speech_label,
                          self.compare_label, self.verdict_label, self.confidence_label,
                          self.status_label):
                label.setText("")
            self.confidence_label.setHidden(True)
            return
        screen = issue.source is not IssueSource.M1
        self.kind_label.setText(f"후보 유형: {ISSUE_KIND_LABELS[issue.kind]}")
        self.span_label.setText(
            f"발생 구간: {format_time(issue.start_s)} ~ {format_time(issue.end_s)}"
        )
        self.reason_label.setText(f"탐지 사유: {issue.reason}")
        self.speech_label.setText(issue.speech_text or "—")
        self.compare_title_label.setText("화면 문자" if screen else "자막")
        self.compare_label.setText(issue.comparison_text or "—")
        self.verdict_label.setText(f"자동 판정: {VERDICT_LABELS[issue.verdict]}")
        uncertainty = uncertainty_text(issue)
        self.confidence_label.setText(uncertainty)
        self.confidence_label.setHidden(not uncertainty)
        self.status_label.setText(f"검수 상태: {REVIEW_STATUS_LABELS[issue.review_status]}")
        theme.set_tone(self.status_label, _STATUS_TONES[issue.review_status])

    def _show_suggestion(self, issue: Issue | None) -> None:
        self.flush_edits()  # 저장한 뒤에 읽어야 방금 고친 문구가 다시 보인다
        if issue is None or self._state is None:
            self.suggestion_panel.show_suggestion(None)
            return
        self.suggestion_panel.show_suggestion(
            self._state.suggestion(issue.id),
            issue_id=issue.id,
            edited=self._state.suggestion_edit(issue.id),
            save=self._state.save_suggestion_text,
            error=self._state.suggestion_error,
        )

    # ----- 검수 -----

    def _review(self, status: ReviewStatus) -> None:
        if self._model is None or self._state is None or self._selected is None:
            return
        self.activity.emit()
        issue_id = self._selected
        try:
            self._model.set_status(issue_id, status)
        except SaveError as error:
            self._dialogs.warn("저장 실패", str(error))
            return
        self._refresh_summary()
        self._refresh_timeline()  # 타임라인의 검수 상태 표시를 맞춘다
        self._refresh_empty_label()
        if self._model.row_of(issue_id) is None:  # 현재 필터에서 빠졌다
            self._selected = None
            self.table_view.clearSelection()
            self._show_detail(None)
        else:
            self._show_detail(self._state.get(issue_id))  # 같은 항목에 머문다(자동 이동 없음)

    def _refresh_summary(self) -> None:
        if self._state is None:
            return
        s = self._state.summary()
        self.total_label.setText(f"검수 후보  ·  {s.total}건")
        self.unreviewed_label.setText(f"미검토 {s.unreviewed}")
        self.confirmed_label.setText(f"확정한 문제 {s.confirmed}")
        self.dismissed_label.setText(f"기각 {s.dismissed}")
        parts = [f"{VERDICT_LABELS[v]} {s.by_verdict.get(v, 0)}" for v in VERDICT_LABELS]
        self.verdict_summary_label.setText(" · ".join(parts))

    def _refresh_empty_label(self) -> None:
        shown = self._model.rowCount() if self._model is not None else 0
        has_data = bool(self._state and self._state.issues)
        if self._state is not None and not has_data:
            self.empty_label.setText(NO_CANDIDATES)
        else:
            self.empty_label.setText(NO_MATCH if has_data and shown == 0 else "")

    # ----- 내보내기·재생 오류 -----

    def _export(self) -> None:
        if self._state is None:
            return
        self.activity.emit()
        self.flush_edits()
        try:
            name = self._state.suggested_csv_name()
            path = self._dialogs.ask_save_csv(name)
            if path is None:
                return
            saved = self._state.export_csv(path)
        except ExportError as error:
            self._dialogs.warn("내보내기 실패", str(error))
            return
        try:
            notes = self._state.export_notes(saved)
        except ExportError as error:
            self._dialogs.warn(
                "분석 상태 저장 실패", f"검수 결과는 저장했습니다: {saved}\n{error}"
            )
            return
        self._dialogs.info(
            "저장 완료",
            f"검수 결과를 저장했습니다: {saved}\n"
            f"분석 상태는 같은 폴더의 {notes.name}에 저장했습니다.",
        )

    def _on_playback_failed(self, message: str) -> None:
        self.player_error_label.setText(
            f"영상을 재생할 수 없습니다. 영상 파일을 확인해 주세요. (ERR-10) "
            f"분석 결과는 그대로 확인할 수 있습니다. [{message}]"
        )
