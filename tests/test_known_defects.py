"""분석 엔진에서 재현한 결함의 기록. 문제 번호 P-xx는 docs/project/analysis-requirements.md를,
N-xx(그 뒤에 확인한 것)는 docs/project/work-plan.md를 따른다.

아직 고치지 않은 사례는 `xfail(strict=True)`다. 테스트는 실행되고, **고쳐져서 통과하면 전체 테스트가
실패해** 표시를 지우게 한다. `raises=AssertionError`를 함께 지정해, 기대 동작이 아닌 이유(예외 등)로
깨진 것이 '예상 실패'에 가려지지 않게 한다. xfail 통과는 완료의 근거가 아니다.

각 사례의 `reason`은 현재 동작을, 단언은 기대 동작을 적는다. 기대 동작은 정책이 정해지지 않은
부분(어떤 판정으로 낼지)을 단언하지 않는다. 입력은 모두 만든 문장이며 평가 영상의 자료가 아니다.

지금도 맞게 동작하는 대조 사례는 일반 테스트로 둔다. 수정하다가 거짓 경보나 회귀가 생기면
xfail 안에 숨지 않고 바로 실패한다.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from barrierfree.analysis.entities import extract_entities
from barrierfree.analysis.screen_check import check_screen
from barrierfree.analysis.subtitle_check import check_subtitles
from barrierfree.config import AnalysisConfig
from barrierfree.engines.ocr import OcrBox, OcrObservation, merge_observations, run_ocr
from barrierfree.models import IssueKind, ScreenText, SpeechSegment, SubtitleCue, Verdict
from barrierfree.storage.cache import FileCache
from barrierfree.storage.repository import Repository
from tests import test_pipeline as pipeline_fixtures
from tests.conftest import MakeVideo

CFG = AnalysisConfig()


def known(reason: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


def _speech(text: str, start: float = 0.0, end: float = 4.0) -> SpeechSegment:
    return SpeechSegment(start, end, text, -0.2, 0.0)


def _m1(spoken: str, shown: str) -> list[Any]:
    return check_subtitles([_speech(spoken)], [SubtitleCue(0.0, 4.0, shown)], CFG)


# ---------- P-01: 의미가 반대이거나 빠진 자막 ----------


@pytest.mark.parametrize(
    ("spoken", "shown"),
    [
        pytest.param(
            "12월 5일부터 신청할 수 있습니다", "12월 5일까지 신청할 수 있습니다", id="부터-까지"
        ),
        pytest.param("만 65세 이상이 대상입니다", "만 65세 이하가 대상입니다", id="이상-이하"),
        pytest.param("참가비 5000원이 부과됩니다", "참가비 5000원이 면제됩니다", id="부과-면제"),
        pytest.param("현장 접수가 가능합니다", "현장 접수가 불가합니다", id="가능-불가"),
    ],
)
def test_changed_meaning_is_not_silently_passed(spoken: str, shown: str) -> None:
    """기대(G-1): '지적 없음'이 아니다. 판정 종류(오류, 검수 필요, 판단 불가)는 묻지 않는다."""
    assert _m1(spoken, shown)


@known("P-01 남은 사례: 조건 누락은 낱말이 바뀐 것이 아니라 정해 둔 낱말 비교로 알 수 없다")
def test_a_dropped_requirement_is_not_silently_passed() -> None:
    # 조건 누락을 어떤 목록에 둘지는 미정이다(Q-7, Q-10). 정책에 따라 이 기대를 다시 본다.
    assert _m1("신분증과 주민등록등본을 지참하세요", "신분증을 지참하세요")


# ---------- P-02: 정상 요약·의역 ----------


def test_summary_with_the_same_date_is_not_flagged() -> None:
    assert _m1("신청은 12월 5일까지 해 주시면 되겠습니다", "신청 마감 12월 5일") == []


@known("P-02 현재 '표현 차이/검수 필요'. 글자 일치율이 낮으면 의미가 같아도 지적한다")
@pytest.mark.parametrize(
    ("spoken", "shown"),
    [
        pytest.param(
            "서류는 가까운 주민센터에 가시면 받아 보실 수 있어요",
            "주민센터에서 서류 발급",
            id="서류-발급",
        ),
        pytest.param(
            "몸이 안 좋으시면 병원을 꼭 찾아가 보셔야 합니다",
            "증상 있으면 병원 방문",
            id="병원-방문",
        ),
    ],
)
def test_meaning_preserving_summary_is_not_flagged(spoken: str, shown: str) -> None:
    """기대(G-2): 지적 없음. P-01과 함께 보고해야 한다(한쪽만 좋아지면 개선이 아니다)."""
    assert _m1(spoken, shown) == []


# ---------- P-06: 순서가 바뀐 자막 ----------

SWAP_CASES = [
    pytest.param(
        "도서관에서는 책을 빌려 드립니다", "체육관에서는 운동 기구를 씁니다", id="핵심정보-없음"
    ),
    # 날짜가 있는 쪽은 이웃 자막에 남은 같은 값과 짝지어진다.
    pytest.param(
        "접수는 3월 2일에 시작합니다", "진행은 천천히 하겠습니다", id="이웃-자막의-값"
    ),
]


def _two_lines(first: str, second: str, shown_first: str, shown_second: str) -> list[Any]:
    return check_subtitles(
        [_speech(first, 0.0, 3.0), _speech(second, 3.0, 6.0)],
        [SubtitleCue(0.0, 3.0, shown_first), SubtitleCue(3.0, 6.0, shown_second)],
        CFG,
    )


@pytest.mark.parametrize(("first", "second"), SWAP_CASES)
def test_subtitles_in_the_right_order_are_not_flagged(first: str, second: str) -> None:
    assert _two_lines(first, second, first, second) == []


@known("P-06 현재 '지적 없음'. 주변 자막을 이어 붙인 문장과 비교해 원래 문장이 남아 있다")
@pytest.mark.parametrize(("first", "second"), SWAP_CASES)
def test_swapped_subtitles_are_not_silently_passed(first: str, second: str) -> None:
    assert _two_lines(first, second, second, first)


# ---------- P-12, P-13: 소스가 비어 있을 때 ----------


@pytest.fixture
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    repo = Repository(tmp_path / "app.db")
    cache = FileCache(tmp_path / "cache", repo)
    yield SimpleNamespace(repo=repo, cache=cache, data=tmp_path / "data", tmp=tmp_path)
    repo.close_all()


def _notices(env: SimpleNamespace, video: Path, speech: list[SpeechSegment]) -> list[str]:
    pipeline = pipeline_fixtures.build(
        env,
        pipeline_fixtures.FakeStt(speech),
        pipeline_fixtures.FakeOcr(),
        pipeline_fixtures.Scenes(),
    )
    subtitle = pipeline_fixtures.srt_for(env, pipeline_fixtures.SENTENCES)
    return pipeline.run(video, subtitle).notices


def test_empty_transcript_is_reported(env: SimpleNamespace, make_video: MakeVideo) -> None:
    """P-12, 기대(G-5): 받아쓰기가 비면 정상 실행에는 없는 안내가 생긴다. 문구는 정하지 않는다."""
    video = make_video(seconds=10)
    normal = _notices(env, video, pipeline_fixtures.SPEECH)
    env.repo.connection().execute("DELETE FROM analysis_cache")
    env.repo.connection().commit()
    assert set(_notices(env, video, [])) - set(normal)


def test_screen_value_without_any_speech_is_not_an_ordinary_mismatch() -> None:
    """기대(합의): 화면 값은 결과에 남고, 일반 불일치로 내지 않는다.
    무엇으로 낼지는 정하지 않았다(Q-7).

    판정만 낮추는 것으로는 부족하다. '비교할 음성 없음'을 알리는지는 상태 표시(W-2a)에서
    확인한다. 값을 지적이 아닌 다른 곳에 두기로 하면 이 사례를 그에 맞게 고친다.
    """
    shown = ScreenText("문의 02-123-4567", 1.0, 4.0, 0.9, (0.1, 0.1, 0.5, 0.05))
    issues = check_screen([shown], [], [], [], 60.0, CFG)
    assert any(i.comparison_text == shown.text for i in issues)
    ordinary = (IssueKind.SCREEN_ONLY_INFO, IssueKind.SCREEN_VALUE_MISMATCH)
    assert not [i for i in issues if i.kind in ordinary or i.verdict is Verdict.ERROR]


# ---------- P-17: OCR 병합의 값 소실 ----------


def _merged_texts(before: str, after: str) -> list[str]:
    where = (0.1, 0.8, 0.6, 0.05)
    observations = [
        OcrObservation(0.0, (OcrBox(before, 0.95, where),)),
        OcrObservation(1.0, (OcrBox(after, 0.9, where),)),
    ]
    return [t.text for t in merge_observations(observations, CFG, 1.0).texts]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("참가비 3만원", "참가비 5만원", id="3만-5만"),
        pytest.param("참가비 15만원 납부", "참가비 50만원 납부", id="15만-50만"),
        pytest.param(
            "올해 지원 대상 인원은 총 150000명입니다",
            "올해 지원 대상 인원은 총 500000명입니다",
            id="150000-500000",
        ),
        pytest.param("문의 전화 02-123-1500", "문의 전화 02-123-5100", id="전화번호-자리-이동"),
        pytest.param(
            "만 8세 이상 어린이 무료 입장 대상입니다",
            "만 8세 이하 어린이 무료 입장 대상입니다",
            id="이상-이하",
        ),
    ],
)
def test_changed_value_on_screen_survives_merging(before: str, after: str) -> None:
    """기대(G-6): 두 값이 모두 남는다. OCR 오인식 변형의 병합은 test_ocr.py가 지킨다."""
    assert _merged_texts(before, after) == [before, after]


@known("P-17 남은 사례: 자릿수가 줄면 OCR이 숫자를 놓친 잡음과 글자가 같아 합쳐진다")
def test_value_that_loses_a_digit_survives_merging() -> None:
    """기대(G-6): 두 값이 모두 남는다.

    글자만 보는 규칙으로 고치려면 test_ocr.py의
    `test_digit_misread_as_a_letter_or_dropped_is_still_jitter`가 지키는 동작을 바꿔야 한다.
    """
    before = "올해 지원 금액은 가구당 150만원입니다"
    after = "올해 지원 금액은 가구당 50만원입니다"
    assert _merged_texts(before, after) == [before, after]


# ---------- P-18: 화면 일부 변화의 OCR 생략 ----------


class _CountingEngine:
    def __init__(self) -> None:
        self.calls = 0

    def read(self, frame: np.ndarray) -> list[OcrBox]:
        self.calls += 1
        return []


@pytest.mark.parametrize(
    ("width", "height"),
    [pytest.param(60, 40, id="면적-0.3%"), pytest.param(300, 60, id="면적-2.0%")],
)
def test_local_change_on_screen_is_read_again(width: int, height: int) -> None:
    """기대(G-6): 바뀐 화면을 다시 읽는다. 만든 밝기 변화이며 실제 글자가 아니다."""
    before = np.full((720, 1280, 3), 30, np.uint8)
    after = before.copy()
    after[600 : 600 + height, 0:width] = 255
    engine = _CountingEngine()
    run_ocr([(0.0, before), (1.0, after)], engine, CFG)
    assert engine.calls == 2


# ---------- P-19: 한 글자 문자 ----------


@known("P-19 한계로 정함(W-9): 6편에서 뜻 있는 한 글자를 보지 못했고, 남기면 잡음이 는다")
def test_single_character_text_is_kept() -> None:
    """기대(G-6): 뜻이 있는 한 글자('무' 등)가 남는다. 잡음 제거와의 균형은 미정이다."""
    observation = OcrObservation(0.0, (OcrBox("무", 0.99, (0.1, 0.1, 0.05, 0.05)),))
    result = merge_observations([observation], CFG, 1.0)
    assert [t.text for t in result.texts + result.uncertain] == ["무"]


# ---------- N-1: '천'과 숫자가 섞인 수의 추출 ----------


def _values(text: str) -> list[str]:
    return [e.value for e in extract_entities(text)]


def test_plain_amount_before_ten_thousand_is_read() -> None:
    assert _values("2,200만 원") == _values("2200만 원") == ["22000000"]


@pytest.mark.parametrize(
    ("written", "same_as", "value"),
    [
        pytest.param("2천200만 원", "2200만 원", "22000000", id="천+숫자+만"),
        pytest.param("3천5백만 원", "3500만 원", "35000000", id="천+백+만"),
        pytest.param("2천200명", "2200명", "2200", id="천+숫자+명"),
    ],
)
def test_mixed_unit_number_equals_the_digit_form(written: str, same_as: str, value: str) -> None:
    assert _values(written) == _values(same_as) == [value]
