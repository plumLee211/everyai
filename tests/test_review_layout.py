"""검수 화면의 배치: 카드 목록, 오른쪽 상세, 요약, 영상 정보, 창 크기.

크기는 실제 여백과 버튼 크기에 달려 있어 앱의 스타일시트를 입히고 잰다. 본문 크기는 앱 창에서
사이드바(216px)와 여백을 뺀 값이다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QWidget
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

SMALLEST = (710, 600)  # 최소 창(1000x680)의 본문
COMMON = [(990, 720), (1150, 820)]  # 1280x800, 1440x900 창의 본문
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


@pytest.mark.parametrize("size", [SMALLEST, *COMMON])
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


@pytest.mark.parametrize("size", [SMALLEST, *COMMON])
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
        [_issue(10), _issue(11), _issue(12, IssueSource.M2)], size=(1150, 820), data=crowded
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


def test_video_information_shows_only_what_is_known(open_page: Open) -> None:
    text = open_page().video_meta_label.text()
    assert "안내 영상.mp4" in text and "길이 10:00" in text
    assert "해상도" not in text and "언어" not in text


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


def test_the_video_information_is_plain_text(open_page: Open) -> None:
    page = open_page(video_name="<b>안내.mp4")  # macOS는 파일 이름에 <를 허용한다
    assert page.video_meta_label.textFormat() == Qt.TextFormat.PlainText
    assert "&lt;b&gt;" in page.video_meta_label.toolTip()
