"""검수 화면의 배치: 카드 목록, 오른쪽 상세, 요약, 영상 정보, 창 크기.

크기는 실제 여백과 버튼 크기에 달려 있어 앱의 스타일시트를 입히고 잰다. 본문 크기는 앱 창에서
사이드바(216px)와 여백을 뺀 값이다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QLabel, QWidget
from pytestqt.qtbot import QtBot

from barrierfree.analysis.compare_rows import CompareData
from barrierfree.models import (
    AnalysisNote,
    Issue,
    IssueKind,
    IssueSource,
    NoteCode,
    NoteSource,
    ScreenText,
    SpeechSegment,
    SubtitleCue,
    SubtitleSource,
    Verdict,
)
from barrierfree.review_state import ReviewState
from barrierfree.storage.compare_data import save_compare_data
from barrierfree.storage.repository import Repository
from barrierfree.ui import theme
from barrierfree.ui.issue_card import CARD_HEIGHT, IssueCardDelegate
from barrierfree.ui.review_page import ReviewPage
from tests.fakes import FakeDialogs, FakePlayer, make_state

# 검수 화면에서는 사이드바를 숨긴다. 괄호는 앱 창의 크기다.
SMALLEST = (944, 600)  # 1000x680
MENU_OPEN = (710, 600)  # 1000x680에서 사이드바를 펼친 상태
COMMON = [(1224, 720), (1384, 820)]  # 1280x800, 1440x900
DATA = CompareData(
    speech=[SpeechSegment(10.0, 20.0, "안내 말", -0.2, 0.0)],
    screen=[ScreenText("문의 02-123-4567", 30.0, 40.0, 0.9, None)],
    uncertain=[ScreenText("흐림", 50.0, 55.0, 0.2, None)],
    cues=[SubtitleCue(10.0, 20.0, "안내 자막")],
)


def _issue(start: float, source: IssueSource = IssueSource.M1, text: str = "안내") -> Issue:
    kind = IssueKind.VALUE_MISSING if source is IssueSource.M1 else IssueKind.SCREEN_ONLY_INFO
    return Issue(
        source=source, kind=kind, verdict=Verdict.REVIEW_REQUIRED,
        start_s=start, end_s=start + 4, reason=f"{text} 사유 설명입니다.",
        speech_text=text, comparison_text=text,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Repository]:
    r = Repository(tmp_path / "app.db")
    yield r
    r.close_all()


Open = Callable[..., ReviewPage]


@pytest.fixture
def open_page(qtbot: QtBot, repo: Repository, tmp_path: Path) -> Open:
    def build(
        issues: list[Issue] | None = None,
        *,
        size: tuple[int, int] = COMMON[0],
        data: CompareData | None = DATA,
        notes: list[AnalysisNote] | None = None,
        source: SubtitleSource = SubtitleSource.FILE,
        video_name: str = "안내 영상.mp4",
    ) -> ReviewPage:
        page = ReviewPage(FakeDialogs(), FakePlayer)
        qtbot.addWidget(page)
        page.setStyleSheet(theme.stylesheet())
        base = make_state(
            repo,
            [_issue(10), _issue(30, IssueSource.M2), _issue(50)] if issues is None else issues,
            source=source, video_name=video_name,
        )
        if notes:
            repo.connection().executemany(
                "INSERT INTO analysis_note"
                " (session_id, code, source, message, start_ms, end_ms, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
                [
                    (base.session_id, n.code.value, n.source.value, n.message,
                     None if n.start_s is None else int(n.start_s * 1000),
                     None if n.end_s is None else int(n.end_s * 1000))
                    for n in notes
                ],
            )
            repo.connection().commit()
        if data is not None:
            save_compare_data(tmp_path, base.session_id, data)
        page.resize(*size)
        page.show()
        page.load(ReviewState(repo, base.session_id, data_dir=tmp_path), None)
        qtbot.wait(20)
        return page

    return build


def _inside(page: ReviewPage, widget: QWidget) -> bool:
    """스크롤하지 않고 보이는가."""
    viewport = page.scroll.viewport()
    top_left = widget.mapTo(viewport, QPoint(0, 0))
    return (
        widget.isVisible()
        and top_left.x() >= 0
        and top_left.y() >= 0
        and top_left.x() + widget.width() <= viewport.width()
        and top_left.y() + widget.height() <= viewport.height()
    )


# ---------- 카드 목록 ----------


def test_the_list_shows_one_card_column(open_page: Open) -> None:
    page = open_page()
    model = page.table_view.model()
    shown = [c for c in range(model.columnCount()) if not page.table_view.isColumnHidden(c)]
    assert len(shown) == 1
    assert isinstance(page.table_view.itemDelegateForColumn(shown[0]), IssueCardDelegate)
    assert page.table_view.rowHeight(0) == CARD_HEIGHT


def test_a_card_can_be_read_as_text(open_page: Open) -> None:
    page = open_page()
    model = page.table_view.model()
    text = model.index(1, 2).data(Qt.ItemDataRole.AccessibleTextRole)
    for part in ("화면 정보 누락 의심", "자동 판정 검수 필요", "미검토", "00:30", "사유 설명"):
        assert part in text
    assert not page.table_view.grab().isNull()


# ---------- 상세 ----------


def test_without_a_selection_the_detail_is_one_line(open_page: Open) -> None:
    page = open_page()
    assert page.detail_body.isHidden() and not page.detail_hint_label.isHidden()
    page.table_view.selectRow(0)
    assert not page.detail_body.isHidden()
    for button in (page.confirm_button, page.dismiss_button, page.reset_button):
        assert not button.isHidden()


@pytest.mark.parametrize("size", [MENU_OPEN, SMALLEST, *COMMON])
def test_review_buttons_are_visible_without_scrolling(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    page = open_page(size=size)
    page.table_view.selectRow(1)
    qtbot.wait(20)
    for button in (page.confirm_button, page.dismiss_button, page.reset_button):
        assert _inside(page, button)


@pytest.mark.parametrize("size", COMMON)
def test_the_suggested_text_is_visible_without_scrolling_the_detail(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    page = open_page(size=size)
    page.table_view.selectRow(1)  # 문구 후보가 있는 후보
    qtbot.wait(20)
    viewport = page.detail_scroll.viewport()
    for widget in (page.suggestion_panel.guidance_label, page.suggestion_panel.editor,
                   page.suggestion_panel.copy_button):
        top = widget.mapTo(viewport, QPoint(0, 0)).y()
        assert widget.isVisible() and 0 <= top and top + widget.height() <= viewport.height()


@pytest.mark.parametrize("size", [MENU_OPEN, SMALLEST, *COMMON])
def test_the_page_never_scrolls_sideways_and_keeps_the_panel_wide_enough(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    long_word = "https://example.invalid/" + "a" * 300
    page = open_page(
        [_issue(10, text=long_word)], size=size, video_name="가" * 120 + ".mp4"
    )
    page.table_view.selectRow(0)
    qtbot.wait(20)
    assert page.scroll.widget().width() <= page.scroll.viewport().width()
    assert page.scroll.widget().minimumSizeHint().width() <= page.scroll.viewport().width()
    assert page.tabs.width() >= 320
    assert page.detail_scroll.widget().width() <= page.detail_scroll.viewport().width()


def test_the_whole_screen_fits_a_1440_by_900_window_without_scrolling(
    open_page: Open, qtbot: QtBot
) -> None:
    # 가장 높은 경우: 네 트랙이 모두 겹쳐 두 줄을 쓴다
    texts = [ScreenText(f"글 {i}", 30.0 + i, 60.0, 0.9, None) for i in range(3)]
    crowded = CompareData(
        speech=[SpeechSegment(10, 30, "가", -0.2, 0.0), SpeechSegment(20, 40, "나", -0.2, 0.0)],
        screen=texts, uncertain=[],
        cues=[SubtitleCue(10, 30, "가"), SubtitleCue(20, 40, "나")],
    )
    page = open_page(
        [_issue(10), _issue(11), _issue(12, IssueSource.M2)], size=(1384, 820), data=crowded
    )
    assert sum(track.lanes > 1 for track in page.timeline.canvas.tracks) == 4
    page.table_view.selectRow(0)
    qtbot.wait(20)
    bar = page.scroll.verticalScrollBar()
    assert bar is not None and bar.maximum() == 0


@pytest.mark.parametrize("row", [2, 7, 11])
def test_the_selected_card_stays_in_view_when_the_detail_opens(
    open_page: Open, qtbot: QtBot, row: int
) -> None:
    page = open_page([_issue(i * 20) for i in range(12)])
    page.table_view.selectRow(row)
    qtbot.wait(50)
    viewport = page.table_view.viewport()
    top = page.table_view.rowViewportPosition(row)
    assert top >= 0 and top + CARD_HEIGHT <= viewport.height()


def test_a_long_list_does_not_make_the_video_area_taller(open_page: Open) -> None:
    short = open_page([_issue(10)]).main_splitter.height()
    long = open_page([_issue(i * 5) for i in range(80)]).main_splitter.height()
    assert long == short


# ---------- 요약·영상 정보 ----------


def test_the_summary_counts_progress_and_directions(open_page: Open) -> None:
    page = open_page()
    assert page.progress_label.text() == "검토 0/3"
    assert "음성 → 자막 2" in page.direction_label.text()
    assert "화면 글자 → 음성 1" in page.direction_label.text()
    page.table_view.selectRow(0)
    page.confirm_button.click()
    assert page.progress_label.text() == "검토 1/3"


def test_input_states_are_counts_not_rates(open_page: Open) -> None:
    text = open_page().sources_label.text()
    assert "음성 인식: 인식 1구간" in text
    assert "화면 글자: 인식 2구간(불확실 1)" in text
    assert "자막 파일: 1구간" in text
    assert "%" not in text and "정상" not in text


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        pytest.param({"data": None}, "음성 인식: 대조 자료 없음", id="자료-없음"),
        pytest.param(
            {"notes": [AnalysisNote(NoteCode.NO_AUDIO, NoteSource.STT, "m", 0, 600)],
             "data": CompareData([], [], [], [])},
            "음성 인식: 오디오 트랙 없음", id="오디오-없음",
        ),
        pytest.param({"source": SubtitleSource.NONE}, "자막: 자막 파일 미제공", id="자막-없음"),
        pytest.param(
            {"notes": [AnalysisNote(NoteCode.SPEECH_MAYBE_MISSED, NoteSource.STT, "m", 1, 3)]},
            "누락 의심 1건", id="누락-의심",
        ),
    ],
)
def test_input_states_say_what_is_missing(
    open_page: Open, kwargs: dict[str, object], expected: str
) -> None:
    assert expected in open_page(**kwargs).sources_label.text()


def test_the_title_names_the_video_once_with_only_what_is_known(open_page: Open) -> None:
    page = open_page()
    text = page.video_name_label.text()
    assert "영상 검수" in text and "안내 영상.mp4" in text and "길이 10:00" in text
    assert "해상도" not in text and "언어" not in text
    others = [w.text() for w in page.findChildren(QLabel) if w is not page.video_name_label]
    assert not any("안내 영상.mp4" in other for other in others)


# ---------- 리뷰에서 확인한 문제 ----------

MANY_NOTES = [
    AnalysisNote(NoteCode.SPEECH_MAYBE_MISSED, NoteSource.STT, "말을 놓쳤을 수 있습니다.", i, i + 2)
    for i in range(0, 120, 10)
] + [
    AnalysisNote(code, NoteSource.SUBTITLE, "자막 상태를 알리는 긴 안내 문장입니다. " * 3)
    for code in (NoteCode.SUBTITLE_PARTIAL, NoteCode.COMPARE_DATA_FAILED,
                 NoteCode.SPEECH_CHECK_FAILED, NoteCode.NO_SCREEN_TEXT)
]


@pytest.mark.parametrize("size", [SMALLEST, *COMMON])
def test_long_analysis_notices_do_not_push_the_review_buttons_away(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    page = open_page(size=size, notes=MANY_NOTES)
    page.table_view.selectRow(0)
    qtbot.wait(50)
    for button in (page.confirm_button, page.dismiss_button, page.reset_button):
        assert _inside(page, button)
    # 접어도 안내는 버리지 않는다: 모두 라벨에 있고, 전체를 여는 단추가 보인다
    assert "00:00~00:02" in page.notices_label.text()
    assert "자막 상태를 알리는" in page.notices_label.text()
    assert page.notices.more_button.isVisible()


def test_the_kind_of_suggestion_is_not_cut_off_in_the_narrowest_panel(
    open_page: Open, qtbot: QtBot
) -> None:
    page = open_page(size=SMALLEST)
    page.table_view.selectRow(0)
    qtbot.wait(30)
    title = page.suggestion_panel.title_label
    assert "자막 수정" in title.text()
    assert title.fontMetrics().horizontalAdvance(title.text()) <= title.width()


def test_all_notices_can_be_opened_at_once(open_page: Open, qtbot: QtBot) -> None:
    page = open_page(size=SMALLEST, notes=MANY_NOTES)
    qtbot.wait(50)
    page.notices.more_button.click()
    title, text = page._dialogs.infos[-1]  # noqa: SLF001
    assert "분석 안내" in title and text == page.notices_label.text()


def test_a_short_notice_has_no_extra_button_or_space(open_page: Open, qtbot: QtBot) -> None:
    page = open_page(source=SubtitleSource.OCR)
    qtbot.wait(50)
    assert not page.notices.more_button.isVisible()
    assert page.notices.height() <= page.notices_label.heightForWidth(page.notices.width()) + 4


def test_the_summary_says_when_items_were_left_off_for_wrong_times(open_page: Open) -> None:
    data = CompareData(
        [SpeechSegment(10, 20, "안", -0.2, 0.0), SpeechSegment(900, 905, "밖", -0.2, 0.0)],
        [], [], [],
    )
    assert "시간 오류 1건 제외" in open_page(data=data).sources_label.text()


def test_the_detail_size_the_user_chose_survives_closing_it(
    open_page: Open, qtbot: QtBot
) -> None:
    page = open_page(size=(1648, 1000))
    page.table_view.selectRow(0)
    qtbot.wait(30)
    total = sum(page.list_splitter.sizes())
    page.list_splitter.setSizes([total // 2, total - total // 2])
    chosen = page.list_splitter.sizes()
    page.status_filter.setCurrentIndex(2)  # '확정'만 보면 선택이 빠져 상세가 닫힌다
    qtbot.wait(30)
    page.status_filter.setCurrentIndex(0)
    page.table_view.selectRow(1)
    qtbot.wait(30)
    assert abs(page.list_splitter.sizes()[0] - chosen[0]) <= 3


def test_the_video_name_is_plain_text(open_page: Open) -> None:
    page = open_page(video_name="<b>안내.mp4")  # macOS는 파일 이름에 <를 허용한다
    assert page.video_name_label.textFormat() == Qt.TextFormat.PlainText
    assert "&lt;b&gt;" in page.video_name_label.toolTip()


# ---------- 가독성 개선 (video-teum-ui-refinement.md) ----------


def _y(page: ReviewPage, widget: QWidget) -> int:
    return widget.mapTo(page, QPoint(0, 0)).y()


@pytest.mark.parametrize("size", COMMON)
def test_the_timeline_sits_under_the_video_and_the_panel_uses_the_full_height(
    open_page: Open, size: tuple[int, int]
) -> None:
    page = open_page(size=size)
    left = page.main_splitter.widget(0)
    assert left is not None and left.isAncestorOf(page.timeline)
    assert left.isAncestorOf(page.player)  # type: ignore[arg-type]
    assert 320 <= page.tabs.width() <= 640
    # 검수 쪽이 영상 쪽의 절반 남짓은 된다(기본 58:42, 너무 좁은 창은 최소 폭)
    assert page.tabs.width() >= 0.38 * page.main_splitter.width() or page.tabs.width() == 320
    assert abs(page.tabs.height() - page.main_splitter.height()) <= 2


@pytest.mark.parametrize("size", COMMON)
def test_three_candidates_stay_readable_next_to_the_detail(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    page = open_page([_issue(i * 20) for i in range(12)], size=size)
    page.table_view.selectRow(1)
    qtbot.wait(40)
    assert CARD_HEIGHT <= 60
    assert page.table_view.viewport().height() >= CARD_HEIGHT * 3


def test_the_long_reason_is_in_the_detail_not_in_the_row(open_page: Open) -> None:
    page = open_page()
    index = page.table_view.model().index(0, 2)
    assert "사유 설명" in index.data(Qt.ItemDataRole.AccessibleTextRole)  # 읽기 도구에는 남는다
    assert "사유 설명" in index.data(Qt.ItemDataRole.ToolTipRole)


def test_the_detail_reads_reason_then_materials_then_suggestion(
    open_page: Open, qtbot: QtBot
) -> None:
    page = open_page(size=(1384, 820))
    page.table_view.selectRow(1)
    qtbot.wait(30)
    order = [_y(page, w) for w in (page.reason_label, page.speech_label, page.compare_label,
                                   page.suggestion_panel, page.confirm_button)]
    assert order == sorted(order)


def test_each_original_text_appears_once_besides_the_editable_candidate(
    open_page: Open, qtbot: QtBot
) -> None:
    said = "참가비는 현장에서 납부합니다라고 말한 문장"
    page = open_page([_issue(10, text=said)], size=(1384, 820))
    page.table_view.selectRow(0)
    qtbot.wait(30)
    labels = [w.text() for w in page.detail_card.findChildren(QLabel) if w.isVisible()]
    assert sum(said in text for text in labels if "사유" not in text) == 2  # 음성 1, 자막 1


@pytest.mark.parametrize(
    ("source", "title"),
    [(SubtitleSource.FILE, "자막 파일"), (SubtitleSource.OCR, "추출한 자막")],
)
def test_the_materials_name_where_they_came_from(
    open_page: Open, source: SubtitleSource, title: str
) -> None:
    page = open_page(source=source)
    page.table_view.selectRow(0)
    # 두 쪽 모두 인식한 결과이지 영상의 사실이 아니라는 것을 제목이 말한다
    assert page.speech_title_label.text() == "음성 인식 결과(후보 근처)"
    assert page.compare_title_label.text() == title
    page.table_view.selectRow(1)
    assert page.compare_title_label.text() == "화면 문자 인식 결과"


def _finding(kind: IssueKind, source: IssueSource, **texts: str | None) -> Issue:
    verdict = Verdict.UNDETERMINED if kind is IssueKind.STT_UNCERTAIN else Verdict.REVIEW_REQUIRED
    return Issue(
        source=source, kind=kind, verdict=verdict, start_s=1, end_s=2, reason="사유",
        speech_text=texts.get("speech"), comparison_text=texts.get("shown"),
    )


@pytest.mark.parametrize("kind", [IssueKind.SUBTITLE_MISSING, IssueKind.STT_UNCERTAIN])
def test_a_subtitle_that_was_not_found_is_said_not_hidden(
    open_page: Open, kind: IssueKind
) -> None:
    """판단 불가로 낮춘 후보는 사유가 원래 이유를 말하지 않는다. 상자를 숨기면 사실이 사라진다."""
    page = open_page([_finding(kind, IssueSource.M1, speech="말")])
    page.table_view.selectRow(0)
    box = page.compare_label.parentWidget()
    assert box is not None and not box.isHidden()
    assert "대응하는 자막을 찾지 못했습니다" in page.compare_label.text()


def test_missing_transcript_near_screen_text_does_not_read_as_silence(open_page: Open) -> None:
    page = open_page([_finding(IssueKind.SCREEN_ONLY_INFO, IssueSource.M2, shown="화면 글")])
    page.table_view.selectRow(0)
    text = page.speech_label.text()
    assert "받아쓴 글자가 없습니다" in text and "말이 없었다는 뜻은 아닙니다" in text


def test_a_screen_dependent_phrase_has_no_screen_text_box(open_page: Open) -> None:
    page = open_page(
        [_finding(IssueKind.SCREEN_DEPENDENT, IssueSource.M2_SCREEN_DEPENDENT, speech="여기")]
    )
    page.table_view.selectRow(0)
    assert page.compare_label.parentWidget().isHidden()  # type: ignore[union-attr]


def test_a_confirmed_problem_is_not_coloured_like_success(open_page: Open) -> None:
    page = open_page()
    assert page.confirmed_label.property("tone") != "success"
    page.table_view.selectRow(0)
    page.confirm_button.click()
    assert page.status_label.property("tone") != "success"


def test_the_summary_is_closed_until_asked_for(open_page: Open, qtbot: QtBot) -> None:
    page = open_page()
    assert not page.summary_panel.isVisible()
    assert page.progress_label.isVisible() and page.unreviewed_label.isVisible()
    page.summary_button.click()
    qtbot.wait(10)
    for label in (page.verdict_summary_label, page.direction_label, page.sources_label):
        assert label.isVisible()
    page.summary_button.click()
    assert not page.summary_panel.isVisible()


@pytest.mark.parametrize("size", [MENU_OPEN, SMALLEST])
def test_opening_everything_does_not_push_the_review_buttons_away(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    page = open_page(size=size, notes=MANY_NOTES)
    page.table_view.selectRow(0)
    page.filter_button.click()
    before = page.scroll.widget().height()
    page.summary_button.click()
    qtbot.wait(40)
    assert page.scroll.widget().height() == before  # 요약은 배치를 밀지 않는다
    for button in (page.confirm_button, page.dismiss_button, page.reset_button):
        assert _inside(page, button)


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"data": None}, "대조 자료 없음"),
        ({"source": SubtitleSource.NONE}, "자막 파일 미제공"),
        ({"notes": [AnalysisNote(NoteCode.SPEECH_MAYBE_MISSED, NoteSource.STT, "m", 1, 3)]},
         "누락 의심 1건"),
        ({"data": CompareData([SpeechSegment(1, 2, "말", -0.2, 0.0)], [], [], [])},
         "화면 글자: 인식 결과 없음"),
    ],
)
def test_input_problems_are_said_while_the_summary_is_closed(
    open_page: Open, kwargs: dict[str, object], expected: str
) -> None:
    page = open_page(**kwargs)
    assert not page.summary_panel.isVisible() and page.source_warning_label.isVisible()
    assert "입력 자료 주의" in page.source_warning_label.text()
    assert expected in page.source_warning_label.text()


def test_the_progress_line_does_not_stretch_its_chips(open_page: Open) -> None:
    page = open_page(size=(1384, 820))
    for widget in (page.unreviewed_label, page.confirmed_label, page.dismissed_label,
                   page.summary_button):
        assert widget.width() <= widget.sizeHint().width() + 4


def test_normal_input_adds_no_warning_line(open_page: Open) -> None:
    assert not open_page().source_warning_label.isVisible()


def test_filters_open_on_request_say_how_many_apply_and_reset(
    open_page: Open, qtbot: QtBot
) -> None:
    page = open_page()
    assert page.filter_row.isHidden() and page.filter_button.text() == "필터"
    page.filter_button.click()
    qtbot.wait(10)
    assert page.group_filter.isVisible() and page.verdict_filter.isVisible()
    page.group_filter.setCurrentIndex(1)
    page.status_filter.setCurrentIndex(1)
    assert page.filter_button.text() == "필터 (2)"
    page.filter_button.click()  # 접어도 적용 중임이 보인다
    assert page.filter_row.isHidden() and page.filter_button.text() == "필터 (2)"
    page.filter_button.click()
    page.filter_reset_button.click()
    assert page.filter_button.text() == "필터"
    assert page.table_view.model().rowCount() == 3


def test_both_exports_are_in_one_menu(open_page: Open) -> None:
    page = open_page()
    menu = page.export_menu_button.menu()
    assert menu is not None
    assert menu.actions() == [page.export_action, page.metrics_action]
    assert "CSV" in page.export_action.text() and "지표" in page.metrics_action.text()


@pytest.mark.parametrize("size", [MENU_OPEN, SMALLEST, *COMMON])
def test_the_unread_subtitle_notice_is_whole_and_keeps_the_review_buttons(
    open_page: Open, qtbot: QtBot, size: tuple[int, int]
) -> None:
    note = AnalysisNote(
        NoteCode.SUBTITLE_PARTIAL, NoteSource.SUBTITLE, "자막 파일에서 1개 구간을 읽지 못했습니다."
    )
    issue = _issue(10, text="접수는 가까운 주민센터에서 받습니다")
    page = open_page([issue], size=size, notes=[note])
    page.table_view.selectRow(0)
    qtbot.wait(50)

    label = page.suggestion_panel.guidance_label
    assert "원본 자막 파일을 먼저 확인" in label.text()
    assert label.isVisible()
    assert label.height() >= label.heightForWidth(label.width())  # 줄이 잘리지 않는다
    for button in (page.confirm_button, page.dismiss_button, page.reset_button):
        assert _inside(page, button)
    # 안내의 첫머리는 상세를 스크롤하지 않아도, 또는 스크롤하면 닿는다
    bar = page.detail_scroll.verticalScrollBar()
    assert bar is not None
    top = label.mapTo(page.detail_scroll.widget(), QPoint(0, 0)).y()
    assert top <= bar.maximum() + page.detail_scroll.viewport().height()
    viewport = page.detail_scroll.viewport()
    panel = page.suggestion_panel
    if size in COMMON:  # 안내와 복사 버튼은 스크롤 없이 보인다
        for widget in (label, panel.copy_button):
            shown = widget.mapTo(viewport, QPoint(0, 0)).y()
            assert 0 <= shown and shown + widget.height() <= viewport.height()
    # 문구 후보에도 닿는다(ensureWidgetVisible은 커서 줄만 보이게 해서 직접 옮긴다)
    bar.setValue(panel.editor.mapTo(page.detail_scroll.widget(), QPoint(0, 0)).y())
    qtbot.wait(20)
    shown = panel.editor.mapTo(viewport, QPoint(0, 0)).y()
    assert 0 <= shown and shown + panel.editor.height() <= viewport.height()


def test_the_detail_compares_the_detected_value_as_recognition_results(
    open_page: Open, qtbot: QtBot
) -> None:
    screen = _issue(30, IssueSource.M2)
    screen.evidence = {"unmatched": [
        {"type": "ONLY", "kind": "MONEY", "value": "5000", "raw": "5,000원"},
    ]}
    page = open_page([screen])
    page.table_view.selectRow(0)
    qtbot.wait(20)
    assert page.value_row.isVisible()
    assert page.value_label.accessibleName() == (
        "화면 문자 인식 · 금액 5,000원, 음성 인식 결과 해당 금액 미확인"
    )
    assert "<b>" not in page.value_label.accessibleName()
    shown = " ".join(w.text() for w in page.detail_card.findChildren(QLabel) if w.isVisible())
    assert "5,000원" in page.value_label.text() and "해당 금액 미확인" in page.value_label.text()
    assert "찾지 못함" not in shown and "화면에 표시됨" not in shown
    assert page.verdict_label.text().startswith("자동 판정") and "▲" in page.verdict_label.text()


def test_a_candidate_without_a_stored_value_has_no_comparison_row(open_page: Open) -> None:
    page = open_page()
    page.table_view.selectRow(0)
    assert not page.value_row.isVisible()


def test_the_legend_details_open_with_a_button_not_a_hover(
    open_page: Open, qtbot: QtBot
) -> None:
    timeline = open_page().timeline
    assert timeline.legend_label.isVisible() and timeline.caption_label.isHidden()
    timeline.legend_button.setFocus()
    qtbot.keyClick(timeline.legend_button, Qt.Key.Key_Space)
    assert timeline.caption_label.isVisible()
    assert "뜻이 아닙니다" in timeline.caption_label.text()
    assert timeline.legend_button.text() == "범례 접기"
    timeline.legend_button.click()
    assert timeline.caption_label.isHidden()


def test_the_selected_candidate_time_is_banded_across_the_timeline(open_page: Open) -> None:
    page = open_page()
    assert page.timeline.canvas.selected_range() is None
    page.table_view.selectRow(1)
    assert page.timeline.canvas.selected_range() == (30.0, 34.0)


def test_the_value_read_from_the_video_is_not_read_as_markup(open_page: Open) -> None:
    screen = _issue(30, IssueSource.M2)
    screen.evidence = {"unmatched": [{"type": "ONLY", "kind": "URL", "raw": "<b>a.kr</b>"}]}
    page = open_page([screen])
    page.table_view.selectRow(0)
    assert "&lt;b&gt;a.kr&lt;/b&gt;" in page.value_label.text()
