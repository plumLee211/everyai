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
from html import escape
from pathlib import Path
from typing import Protocol

from PyQt6.QtCore import QItemSelection, QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QResizeEvent
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from barrierfree.analysis.compare_rows import CompareData
from barrierfree.analysis.suggestions import is_uncertain
from barrierfree.analysis.timeline_tracks import Track, TrackId, build_tracks
from barrierfree.models import (
    ISSUE_KIND_LABELS,
    NOTE_CATEGORY_LABELS,
    REVIEW_STATUS_LABELS,
    VERDICT_LABELS,
    AnalysisNote,
    Issue,
    IssueSource,
    NoteCode,
    NoteSource,
    ReviewStatus,
    SubtitleSource,
    Verdict,
)
from barrierfree.review_state import (
    GROUP_BY_SOURCE,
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
from barrierfree.ui.issue_card import CARD_HEIGHT, IssueCardDelegate
from barrierfree.ui.issue_model import (
    ISSUE_ID_ROLE,
    IssueTableModel,
    ValueComparison,
    format_time,
    value_comparison,
)
from barrierfree.ui.limits import LIMITS_TEXT, LIMITS_TITLE
from barrierfree.ui.notice_bar import NoticeBar
from barrierfree.ui.suggestion_panel import SuggestionPanel
from barrierfree.ui.timeline import AnalysisTimeline

_CARD_COLUMN = 2  # 모델의 '내용' 열을 카드로 그린다
_PANEL_MIN_WIDTH = 320
_PANEL_PREFERRED = (360, 640)  # 처음 폭의 범위. 사용자는 경계를 끌어 바꿀 수 있다
# 영상은 근거를 확인하는 수단이고 주된 일은 결과를 읽고 판단하는 것이라 검수 쪽에 42%를 준다
_PANEL_SHARE = 0.42
_MAIN_MIN_HEIGHT = 450  # 영상·타임라인과 후보 패널. 상세가 들어가도 확정·기각이 보이는 높이
_VIDEO_MIN_HEIGHT = 200
_LIST_ROWS = 3  # 선택했을 때도 목록에 보일 후보 수
_DETAIL_MIN_SPACE = 230  # 목록을 늘려도 상세에 남길 높이
_SUMMARY_WIDTH = 420
# 비교 자료가 비어 있다는 사실도 근거다. 상자를 숨기면 '문제 없음'으로 읽힐 수 있다
_NO_SPEECH_NEARBY = "이 후보에서 보여 줄 받아쓴 글자가 없습니다. 말이 없었다는 뜻은 아닙니다."
_NO_SUBTITLE_FOUND = "이 구간에서 대응하는 자막을 찾지 못했습니다."
_NO_SCREEN_TEXT = "이 후보에서 보여 줄 화면 글자가 없습니다."
_DETAIL_SCROLL_MIN_HEIGHT = 70
_HINT_HEIGHT = 48
_UNLIMITED = 16_777_215
_TRACK_SOURCES = {
    TrackId.SPEECH: NoteSource.STT,
    TrackId.SCREEN: NoteSource.OCR,
    TrackId.SUBTITLE: NoteSource.SUBTITLE,
}

_VERDICT_MARKS = {  # 목록·타임라인의 도형과 같은 모양을 글자로 쓴다
    Verdict.ERROR: "■",
    Verdict.REVIEW_REQUIRED: "▲",
    Verdict.UNDETERMINED: "○",
}
_STATUS_TONES = {
    ReviewStatus.UNREVIEWED: "warn",
    ReviewStatus.CONFIRMED: "info",  # '확정한 문제'가 정상·성공으로 읽히지 않게 초록을 쓰지 않는다
    ReviewStatus.DISMISSED: "neutral",
}
SPEECH_TITLE = "음성 인식 결과(후보 근처)"
SCREEN_TITLE = "화면 문자 인식 결과"
NO_SELECTION = "후보를 선택하면 상세 내용이 표시됩니다."
NO_MATCH = "조건에 해당하는 항목이 없습니다."
NO_CANDIDATES = (
    "검수 후보가 0건입니다. 문제가 없다는 뜻이 아닙니다. "
    "위의 분석 안내와 '대조 보기'를 확인하세요."
)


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
    return "인식이 불확실한 항목입니다. 원본 영상을 확인하세요." if is_uncertain(issue) else ""


def _source_states(tracks: list[Track], notes: list[AnalysisNote]) -> list[tuple[str, str]]:
    """입력 자료마다 (설명 줄, 해석에 영향을 주는 이상). 이상이 없으면 둘째 값은 빈 글이다.

    건수만 보이며 비율이나 점수를 만들지 않는다.
    """
    states: list[tuple[str, str]] = []
    for track in tracks:
        source = _TRACK_SOURCES.get(track.id)
        if source is None:
            continue
        problems: list[str] = []
        if track.status:
            text = track.status
            problems.append(track.status)
        elif track.id is TrackId.SPEECH:
            text = f"인식 {len(track.spans)}구간"
        elif track.id is TrackId.SCREEN:
            uncertain = sum(span.faint for span in track.spans)
            text = f"인식 {len(track.spans)}구간(불확실 {uncertain})"
        else:
            text = f"{len(track.spans)}구간"
        extra: list[str] = []
        if track.invalid and "시간이 잘못된" not in text:
            extra.append(f"시간 오류 {track.invalid}건 제외")
        mine = [n for n in notes if n.source is source]
        suspected = sum(n.code is NoteCode.SPEECH_MAYBE_MISSED for n in mine)
        if suspected:
            extra.append(f"누락 의심 {suspected}건")
        if any(NOTE_CATEGORY_LABELS.get(n.code) == "확인 실패" for n in mine):
            extra.append("일부 확인 실패")
        problems += extra
        line = f"{track.label}: " + " · ".join([text, *extra])
        warning = f"{track.label}: {' · '.join(problems)}" if problems else ""
        states.append((line, warning))
    return states


class _PageContent(QWidget):
    """스크롤 영역 안의 검수 화면.

    스크롤 영역은 줄 바꿈 라벨이 있는 내용에 `heightForWidth`(선호 높이)를 쓴다. 그러면 영상·후보
    영역이 필요한 것보다 커져 아래가 밀려난다. 그 폭에서의 **최소** 높이를 돌려주어, 창에 여유가
    있을 때만 늘어나게 한다.
    """

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        layout = self.layout()
        least = self.minimumSizeHint().height()
        return int(least if layout is None else max(least, layout.minimumHeightForWidth(width)))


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
        self._shown_in_detail = ""
        self._split_sizes: list[int] = []  # 사용자가 맞춘 목록·상세의 비율
        self._width_chosen = False  # 사용자가 영상·후보 경계를 옮겼다

        # 상단 요약 (REV-01~07)
        self.video_name_label = QLabel("")
        self.total_label = QLabel("")
        self.unreviewed_label = QLabel("")
        self.confirmed_label = QLabel("")
        self.dismissed_label = QLabel("")
        self.verdict_summary_label = QLabel("")
        self.new_analysis_button = QPushButton("새 영상 분석")
        self.limits_button = QPushButton("점검 범위")
        self.notices = NoticeBar()
        self.notices_label = self.notices.label

        # 영상 (좌)
        self.player = player_factory()
        self.player_error_label = QLabel("")
        self.player_error_label.setWordWrap(True)

        self.timeline = AnalysisTimeline()
        self.suggestion_panel = SuggestionPanel()
        self.source_warning_label = QLabel("")
        # 요약은 팝오버다. 화면 높이에 여유가 거의 없어, 배치 안에 펼치면 판정 버튼이 밀려난다
        self.summary_panel = QFrame(self, Qt.WindowType.Popup)
        self.summary_panel.setObjectName("SummaryPopup")
        self.summary_button = QPushButton("분석 요약")
        self.filter_button = QPushButton("필터")
        self.filter_button.setCheckable(True)
        self.filter_row = QWidget()
        self.filter_reset_button = QPushButton("초기화")
        self.export_menu_button = QPushButton("내보내기")
        self.export_action = QAction("검수 결과 CSV…", self)
        self.metrics_action = QAction("실증 지표(영상 내용 없음)…", self)
        self.progress_label = QLabel("")
        self.direction_label = QLabel("")
        self.sources_label = QLabel("")
        self.detail_body = QWidget()
        self.detail_body.setHidden(True)  # 후보를 고르기 전에는 닫혀 있다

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
        self.speech_title_label = QLabel(SPEECH_TITLE)
        self.speech_label = QLabel("")
        self.compare_title_label = QLabel("자막")
        self.compare_label = QLabel("")
        self.verdict_label = QLabel("")
        # 탐지 값의 비교. 두 쪽 모두 인식 결과이므로 제목에 그 사실을 적는다
        self.value_row = QFrame()
        self.value_label = QLabel("")
        self.confidence_label = QLabel("")
        self.status_label = QLabel("")
        self.confirm_button = QPushButton("확정")
        self.dismiss_button = QPushButton("기각")
        self.reset_button = QPushButton("미검토로 되돌리기")
        for label in (self.reason_label, self.speech_label, self.compare_label,
                      self.confidence_label):
            label.setWordWrap(True)

        self.video_name_label.setStyleSheet("font-size: 18px; font-weight: 700;")  # 화면 제목
        theme.role(self.total_label, "section")  # 영역 제목
        # 진행 건수는 보조 글자로 둔다. 색 칩은 상세의 검수 상태 하나만 남긴다
        for label in (self.unreviewed_label, self.confirmed_label, self.dismissed_label):
            theme.role(label, "caption")
        theme.role(self.verdict_summary_label, "caption")
        self.status_label.setProperty("chip", True)
        self.status_label.setProperty("tone", "neutral")
        theme.role(self.detail_hint_label, "caption")
        theme.role(self.confidence_label, "caption")
        theme.role(self.kind_label, "section")
        theme.role(self.span_label, "muted")
        # 해석에 영향을 주는 입력 자료의 이상은 일반 안내와 떨어진 경고 띠에 둔다
        self.source_warning_banner = theme.banner("warn")
        self.source_warning_banner.layout().setContentsMargins(14, 8, 14, 8)
        self.source_warning_banner.layout().addWidget(self.source_warning_label)
        self.source_warning_label.setStyleSheet("font-weight: 600;")
        self.source_warning_banner.setHidden(True)
        for title in (self.speech_title_label, self.compare_title_label):
            theme.role(title, "caption")
        theme.primary(self.confirm_button)
        theme.link(self.reset_button)
        self._card_delegate = IssueCardDelegate(self.table_view)
        self._build_layout()
        self.new_analysis_button.clicked.connect(self.new_analysis_requested.emit)
        self.export_action.triggered.connect(self._export)
        self.metrics_action.triggered.connect(self._export_metrics)
        self.summary_button.clicked.connect(self._toggle_summary)
        self.filter_button.toggled.connect(self._toggle_filters)
        self.filter_reset_button.clicked.connect(self._reset_filters)
        self.limits_button.clicked.connect(self._show_limits)
        self.notices.open_requested.connect(self._show_notices)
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
        for label in (self.video_name_label, self.kind_label, self.span_label,
                      self.reason_label, self.speech_label, self.compare_label,
                      self.verdict_label, self.confidence_label, self.detail_hint_label,
                      self.empty_label, self.source_warning_label, self.total_label,
                      self.progress_label):
            theme.shrinkable(label)
        for label in (self.reason_label, self.speech_label, self.compare_label,
                      self.confidence_label, self.detail_hint_label, self.kind_label,
                      self.source_warning_label):
            label.setWordWrap(True)
        for label in (self.reason_label, self.speech_label, self.compare_label,
                      self.video_name_label):
            label.setTextFormat(Qt.TextFormat.PlainText)  # 영상에서 읽은 글자·파일 이름이다

        content = _PageContent()
        content.setObjectName("ReviewContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(6)
        layout.addLayout(self._build_header())
        layout.addLayout(self._build_progress())
        self._build_summary()
        layout.addWidget(self.source_warning_banner)
        layout.addWidget(self.notices)
        layout.addWidget(self._build_main(), 1)

        # 작은 창에서는 세로로 스크롤한다. 가로로는 스크롤하지 않는다.
        self.scroll = QScrollArea()
        self.scroll.setObjectName("ReviewScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        viewport = self.scroll.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
        self.scroll.setWidget(content)
        content.setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)

    def _build_header(self) -> QHBoxLayout:
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.video_name_label, 1)
        menu = QMenu(self.export_menu_button)
        menu.addAction(self.export_action)
        menu.addAction(self.metrics_action)
        self.export_menu_button.setMenu(menu)
        for button in (self.limits_button, self.new_analysis_button, self.export_menu_button):
            theme.compact(button)
            top.addWidget(button)
        return top

    def _build_progress(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.progress_label)
        for label in (self.unreviewed_label, self.confirmed_label, self.dismissed_label):
            row.addWidget(label)
        theme.compact(self.summary_button)
        row.addWidget(self.summary_button)
        row.addStretch(1)  # 앞의 글자와 버튼이 늘어나지 않게 한다
        for widget in (self.unreviewed_label, self.confirmed_label, self.dismissed_label,
                       self.summary_button):
            fixed = widget.sizePolicy()
            fixed.setHorizontalPolicy(QSizePolicy.Policy.Fixed)
            widget.setSizePolicy(fixed)
        policy = self.progress_label.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        self.progress_label.setSizePolicy(policy)
        return row

    def _build_summary(self) -> None:
        column = QVBoxLayout(self.summary_panel)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(4)
        for title, label in (
            ("자동 판정별 후보", self.verdict_summary_label),
            ("점검 방향별 후보", self.direction_label),
            ("입력 자료 상태", self.sources_label),
        ):
            column.addWidget(theme.role(QLabel(title), "section"))
            label.setWordWrap(True)
            column.addWidget(label)
            column.addSpacing(6)
        self.summary_panel.setFixedWidth(_SUMMARY_WIDTH)

    def _build_main(self) -> QSplitter:
        work = QWidget()
        work_layout = QVBoxLayout(work)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(8)
        self.player.setMinimumHeight(_VIDEO_MIN_HEIGHT)  # type: ignore[attr-defined]
        work_layout.addWidget(self.player, 1)
        work_layout.addWidget(self.player_error_label)
        timeline_card = theme.card((10, 6, 10, 6), 4)
        timeline_card.layout().addWidget(self.timeline)
        work_layout.addWidget(timeline_card)  # 영상과 시간축을 한 작업 영역으로 둔다

        self.list_splitter = QSplitter(Qt.Orientation.Vertical)
        self.list_splitter.setChildrenCollapsible(False)
        self.list_splitter.setHandleWidth(8)
        self.list_splitter.addWidget(self._build_list())
        self.list_splitter.addWidget(self._build_detail())
        self.list_splitter.setStretchFactor(0, 1)

        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(_PANEL_MIN_WIDTH)
        self.tabs.addTab(self.list_splitter, "후보 목록")
        self.compare_view = CompareView()
        self.tabs.addTab(self.compare_view, "대조 보기")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.compare_view.seek_requested.connect(self._seek_from_compare)
        self.compare_view.issue_requested.connect(self._open_issue)
        self.compare_view.activity.connect(self.activity)

        self.main_splitter = QSplitter()
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(16)
        self.main_splitter.setMinimumHeight(_MAIN_MIN_HEIGHT)
        self.main_splitter.addWidget(work)
        self.main_splitter.addWidget(self.tabs)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)
        self.main_splitter.splitterMoved.connect(self._remember_width)
        return self.main_splitter

    def _remember_width(self, *_args: object) -> None:
        self._width_chosen = True

    def _fit_panel_width(self) -> None:
        """우측 폭의 처음 값. 사용자가 경계를 옮긴 뒤에는 건드리지 않는다."""
        total = self.main_splitter.width()
        if self._width_chosen or total <= 0:
            return
        low, high = _PANEL_PREFERRED
        wanted = max(low, min(high, int(total * _PANEL_SHARE)))
        if total < low * 2:  # 좁으면 영상 쪽을 먼저 지킨다
            wanted = _PANEL_MIN_WIDTH
        self.main_splitter.setSizes([max(1, total - wanted), wanted])

    def resizeEvent(self, event: QResizeEvent | None) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_panel_width)

    def _build_list(self) -> QFrame:
        card = theme.card((10, 8, 10, 6), 6)
        layout = card.layout()
        assert isinstance(layout, QVBoxLayout)
        head = QHBoxLayout()
        head.addWidget(self.total_label, 1)
        theme.compact(self.filter_button)
        head.addWidget(self.filter_button)
        layout.addLayout(head)
        filters = QHBoxLayout(self.filter_row)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(4)
        for combo in (self.group_filter, self.status_filter, self.verdict_filter):
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            combo.setMinimumContentsLength(3)
            filters.addWidget(combo, 1)
        theme.compact(self.filter_reset_button)
        filters.addWidget(self.filter_reset_button)
        self.filter_row.setHidden(True)
        layout.addWidget(self.filter_row)
        self.table_view.setMinimumHeight(CARD_HEIGHT)
        self.table_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        layout.addWidget(self.table_view, 1)
        layout.addWidget(self.empty_label)
        return card

    def _build_detail(self) -> QFrame:
        detail = theme.card((12, 8, 12, 8), 4)
        detail.setProperty("detail", True)  # 읽는 영역이라 글자를 조금 키운다
        self.detail_card = detail
        outer = detail.layout()
        assert isinstance(outer, QVBoxLayout)
        outer.addWidget(self.detail_hint_label)

        body_layout = QVBoxLayout(self.detail_body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.kind_label, 1)
        head.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignTop)
        body_layout.addLayout(head)
        facts = QHBoxLayout()
        facts.setSpacing(12)
        facts.addWidget(self.span_label, 1)
        facts.addWidget(self.verdict_label, 1)
        body_layout.addLayout(facts)

        inner = QWidget()
        inner.setObjectName("DetailScrollBody")
        inner_layout = QVBoxLayout(inner)
        inner_layout.setContentsMargins(0, 4, 4, 0)
        inner_layout.setSpacing(8)
        inner_layout.addWidget(self.confidence_label)
        inner_layout.addWidget(self._build_value_row())
        inner_layout.addWidget(self.reason_label)
        self._material_boxes: dict[QLabel, QFrame] = {}
        for kind, title, text in (
            ("speech", self.speech_title_label, self.speech_label),
            ("subtitle", self.compare_title_label, self.compare_label),
        ):
            box = QFrame()
            box.setProperty("compare", kind)
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(10, 5, 10, 6)
            box_layout.setSpacing(1)
            box_layout.addWidget(title)
            box_layout.addWidget(text)
            inner_layout.addWidget(box)
            self._material_boxes[text] = box
        inner_layout.addWidget(self.suggestion_panel)
        inner_layout.addStretch(1)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setObjectName("DetailScroll")
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        viewport = self.detail_scroll.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
        self.detail_scroll.setWidget(inner)
        inner.setAutoFillBackground(False)
        self.detail_scroll.setMinimumHeight(_DETAIL_SCROLL_MIN_HEIGHT)
        body_layout.addWidget(self.detail_scroll, 1)

        # 확정·기각은 스크롤 밖에 두어 항상 보이게 한다
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addWidget(self.reset_button)
        actions.addStretch(1)
        actions.addWidget(self.dismiss_button)
        actions.addWidget(self.confirm_button)
        body_layout.addLayout(actions)
        outer.addWidget(self.detail_body, 1)
        return detail

    def _build_value_row(self) -> QWidget:
        # 한 라벨에 담아 좁은 창에서는 줄을 바꿔 다 보이고, 넓은 창에서는 한 줄로 끝난다
        self.value_row.setProperty("compare", "speech")
        column = QVBoxLayout(self.value_row)
        column.setContentsMargins(10, 5, 10, 6)
        self.value_label.setWordWrap(True)
        self.value_label.setTextFormat(Qt.TextFormat.RichText)  # 영상에서 읽은 글자는 escape한다
        theme.shrinkable(self.value_label)
        column.addWidget(self.value_label)
        self.value_row.setHidden(True)
        return self.value_row

    def _show_values(self, values: ValueComparison | None) -> None:
        self.value_row.setHidden(values is None)
        if values is None:
            self.value_label.setText("")
            self.value_label.setAccessibleName("")
            return
        kind = f" · {values.kind}" if values.kind else ""
        more = f" 외 {values.more}건" if values.more else ""
        muted = theme.COLORS["muted"]

        def caption(text: str) -> str:
            return f'<span style="color:{muted}; font-size:12px;">{escape(text)}</span>'

        self.value_label.setText(
            f"{caption(values.source_title + kind)}&nbsp; "
            f'<span style="font-size:16px; font-weight:700;">{escape(values.value)}</span>'
            f"{escape(more)} &nbsp;&nbsp;↔&nbsp;&nbsp; "
            f"{caption(values.target_title)}&nbsp; {escape(values.target_text)}"
        )
        self.value_label.setAccessibleName(
            f"{values.source_title}{kind} {values.value}{more}, "
            f"{values.target_title} {values.target_text}"
        )

    # ----- 접고 펼치기 -----

    def _toggle_summary(self) -> None:
        if self.summary_panel.isVisible():
            self.summary_panel.hide()
            return
        self.summary_panel.adjustSize()
        below = self.summary_button.mapToGlobal(QPoint(0, self.summary_button.height() + 4))
        self.summary_panel.move(below)
        self.summary_panel.show()  # 바깥을 누르거나 Esc를 누르면 닫힌다
        if self._state is not None:
            self.activity.emit()

    def _toggle_filters(self, is_open: bool) -> None:
        self.filter_row.setHidden(not is_open)
        if not self._loading and self._state is not None:
            self.activity.emit()

    def _reset_filters(self) -> None:
        for combo in (self.group_filter, self.status_filter, self.verdict_filter):
            combo.setCurrentIndex(0)

    def _refresh_filter_button(self) -> None:
        applied = sum(
            combo.currentIndex() > 0
            for combo in (self.group_filter, self.status_filter, self.verdict_filter)
        )
        self.filter_button.setText(f"필터 ({applied})" if applied else "필터")
        self.filter_reset_button.setEnabled(applied > 0)

    # ----- 불러오기 -----

    @property
    def selected_issue_id(self) -> str | None:
        return self._selected

    def pause_playback(self) -> None:
        """검수 화면을 떠날 때 재생을 멈춘다."""
        self.summary_panel.hide()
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
        for column in range(self._model.columnCount()):
            self.table_view.setColumnHidden(column, column != _CARD_COLUMN)
        self.table_view.setItemDelegateForColumn(_CARD_COLUMN, self._card_delegate)
        self.table_view.horizontalHeader().setSectionResizeMode(
            _CARD_COLUMN, QHeaderView.ResizeMode.Stretch
        )
        rows = self.table_view.verticalHeader()
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        rows.setDefaultSectionSize(CARD_HEIGHT)
        self._loading = False

        title = (
            f"영상 검수  /  {state.session.video_name}  ·  "
            f"길이 {format_time(state.session.video_duration_s)}"
        )
        self.video_name_label.setText(title)
        self.video_name_label.setToolTip(Qt.convertFromPlainText(title))
        self.summary_panel.hide()
        self.filter_button.setChecked(False)
        self._refresh_filter_button()
        self.notices.set_text("\n".join(state.notices()))
        self.timeline.clear_picked()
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
            self._compare_data, self._state.issues, self._state.notes(), session.subtitle_source,
            duration_s=session.video_duration_s,
        )
        self.timeline.set_content(tracks, session.video_duration_s)
        states = _source_states(tracks, self._state.notes())
        self.sources_label.setText("\n".join(line for line, _ in states))
        problems = " / ".join(warning for _, warning in states if warning)
        self.source_warning_label.setText(f"입력 자료 주의 — {problems}" if problems else "")
        self.source_warning_label.setHidden(not problems)
        self.source_warning_banner.setHidden(not problems)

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

    def _show_notices(self, text: str) -> None:
        self.activity.emit()
        self._dialogs.info("분석 안내", text)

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
        self._refresh_filter_button()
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
        self._set_detail_open(has)
        if issue is not None:
            # 상세가 열리면 목록이 짧아진다. 배치가 끝난 뒤에 선택한 카드를 보이게 한다
            QTimer.singleShot(0, self._reveal_selected_card)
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
            self._show_values(None)
            self.confidence_label.setHidden(True)
            return
        bar = self.detail_scroll.verticalScrollBar()
        if bar is not None and issue.id != self._shown_in_detail:
            bar.setValue(0)
        self._shown_in_detail = issue.id
        screen = issue.source is not IssueSource.M1
        self.kind_label.setText(ISSUE_KIND_LABELS[issue.kind])
        self.span_label.setText(f"{format_time(issue.start_s)} ~ {format_time(issue.end_s)}")
        self.reason_label.setText(f"탐지 사유: {issue.reason}")
        source = self._state.session.subtitle_source if self._state is not None else None
        subtitle = {SubtitleSource.FILE: "자막 파일", SubtitleSource.OCR: "추출한 자막"}
        subtitle_title = subtitle.get(source, "자막") if source else "자막"
        self.compare_title_label.setText(SCREEN_TITLE if screen else subtitle_title)
        self._show_values(value_comparison(issue, subtitle_title))
        self.speech_label.setText(issue.speech_text or _NO_SPEECH_NEARBY)
        self.compare_label.setText(
            issue.comparison_text or (_NO_SCREEN_TEXT if screen else _NO_SUBTITLE_FOUND)
        )
        # 화면 의존 표현은 화면 글자와 비교한 후보가 아니라서 그 상자가 없다
        self._material_boxes[self.compare_label].setHidden(
            issue.source is IssueSource.M2_SCREEN_DEPENDENT and not issue.comparison_text
        )
        self.verdict_label.setText(
            f"자동 판정  {_VERDICT_MARKS[issue.verdict]} {VERDICT_LABELS[issue.verdict]}"
        )
        # 도형 글자를 소리로 읽지 않게 화면 읽기용 이름에는 판정 글만 둔다
        self.verdict_label.setAccessibleName(f"자동 판정 {VERDICT_LABELS[issue.verdict]}")
        uncertainty = uncertainty_text(issue)
        self.confidence_label.setText(uncertainty)
        self.confidence_label.setHidden(not uncertainty)
        self.status_label.setText(f"검수 상태: {REVIEW_STATUS_LABELS[issue.review_status]}")
        theme.set_tone(self.status_label, _STATUS_TONES[issue.review_status])

    def _reveal_selected_card(self) -> None:
        if self._model is None or self._selected is None:
            return
        row = self._model.row_of(self._selected)
        if row is not None:
            self.table_view.scrollTo(self._model.index(row, _CARD_COLUMN))

    def _set_detail_open(self, is_open: bool) -> None:
        """선택이 없으면 안내 한 줄만 두어 목록이 자리를 쓰게 한다."""
        was_open = not self.detail_body.isHidden()
        if was_open and not is_open and self.list_splitter.isVisible():
            self._split_sizes = self.list_splitter.sizes()  # 다시 열 때 되살린다
        self.detail_body.setHidden(not is_open)
        self.detail_hint_label.setHidden(is_open)
        self.detail_card.setMaximumHeight(_UNLIMITED if is_open else _HINT_HEIGHT)
        if is_open and not was_open:  # 사용자가 조절한 비율은 선택을 옮겨도 유지한다
            self.list_splitter.setSizes(self._split_sizes or self._default_split())

    def _default_split(self) -> list[int]:
        """목록에 후보 몇 건이 보이게 하되, 상세가 읽을 만한 높이를 남긴다."""
        total = sum(self.list_splitter.sizes()) or _MAIN_MIN_HEIGHT
        card = self.list_splitter.widget(0)
        chrome = 0
        if card is not None:
            chrome = max(0, card.height() - self.table_view.height())
        wanted = chrome + CARD_HEIGHT * _LIST_ROWS + 8
        top = max(total // 3, min(wanted, total - _DETAIL_MIN_SPACE))
        return [top, max(1, total - top)]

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
            error=self._state.suggestion_error_for(issue.id),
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
        self.verdict_summary_label.setText("\n".join(parts))
        self.progress_label.setText(f"검토 {s.total - s.unreviewed}/{s.total}")
        issues = self._state.issues
        self.direction_label.setText("\n".join(
            f"{label} {sum(GROUP_BY_SOURCE[i.source] is group for i in issues)}"
            for group, label in GROUP_LABELS.items()
            if group is not KindGroup.ALL
        ))

    def _refresh_empty_label(self) -> None:
        shown = self._model.rowCount() if self._model is not None else 0
        has_data = bool(self._state and self._state.issues)
        if self._state is not None and not has_data:
            self.empty_label.setText(NO_CANDIDATES)
        else:
            self.empty_label.setText(NO_MATCH if has_data and shown == 0 else "")
        self.empty_label.setHidden(not self.empty_label.text())  # 빈 줄이 목록 자리를 먹지 않게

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
