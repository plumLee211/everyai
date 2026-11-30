"""타임라인의 트랙: 저장된 자료의 시작·끝 시각을 시간 순의 띠로 바꾼다(Qt 없음).

**인식된 것만 구간으로 낸다.** 빈 곳은 '인식된 것이 없다'일 뿐이므로 구간을 만들지 않는다. 자료가
없는 트랙에는 그 이유를 `status`에 글로 적는다. 시간의 겹침은 내용의 일치나 전달을 뜻하지 않으며,
여기서 그런 판단을 하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from barrierfree.analysis.compare_rows import CompareData
from barrierfree.models import (
    ISSUE_KIND_LABELS,
    NOTE_CATEGORY_LABELS,
    NOTE_SOURCE_LABELS,
    REVIEW_STATUS_LABELS,
    VERDICT_LABELS,
    AnalysisNote,
    Issue,
    NoteCode,
    ReviewStatus,
    SubtitleSource,
    Verdict,
)

NO_VIEW_DATA = "대조 자료 없음 (표시할 수 없음)"
NO_RESULT = "인식 결과 없음"
NO_AUDIO = "오디오 트랙 없음 · 분석하지 않음"
NO_SUBTITLE_FILE = "자막 파일 미제공 · 비교한 자막 없음"
NO_CANDIDATES = "검수 후보 0건"
NO_GAP_RECORDED = "기록된 구간 없음 · 모두 점검했다는 뜻 아님"


class TrackId(StrEnum):
    SPEECH = "SPEECH"
    SCREEN = "SCREEN"
    SUBTITLE = "SUBTITLE"
    CANDIDATE = "CANDIDATE"
    GAP = "GAP"


@dataclass(frozen=True)
class Span:
    start_s: float
    end_s: float
    tooltip: str
    faint: bool = False  # 불확실한 인식, 또는 확인되지 않은 의심
    issue_id: str | None = None
    verdict: Verdict | None = None
    review: ReviewStatus | None = None


@dataclass
class Track:
    id: TrackId
    label: str
    spans: list[Span] = field(default_factory=list)
    status: str = ""  # 구간 대신 보여 줄 설명


def _clock(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes:02d}:{secs:02d}"


def _range(start: float, end: float) -> str:
    return f"{_clock(start)}~{_clock(end)}"


def _observed(
    items: Sequence[tuple[float, float, str]], name: str, *, faint: bool = False
) -> list[Span]:
    return [
        Span(start, end, f"{_range(start, end)} {name}: {text}", faint=faint)
        for start, end, text in items
    ]


def _speech_track(data: CompareData | None, codes: set[NoteCode]) -> Track:
    track = Track(TrackId.SPEECH, "음성 인식")
    if data is not None:
        track.spans = _observed(
            [(s.start_s, s.end_s, s.text) for s in data.speech], "음성 인식"
        )
    if NoteCode.NO_AUDIO in codes:
        track.status = NO_AUDIO
    elif NoteCode.EMPTY_TRANSCRIPT in codes:
        track.status = NO_RESULT
    elif data is None:
        track.status = NO_VIEW_DATA
    elif not track.spans:
        track.status = NO_RESULT
    return track


def _screen_track(data: CompareData | None, codes: set[NoteCode]) -> Track:
    track = Track(TrackId.SCREEN, "화면 글자")
    if data is not None:
        # 불확실한 것을 먼저 놓아, 겹치면 확실한 글자가 위에 그려지게 한다
        track.spans = _observed(
            [(t.start_s, t.end_s, t.text) for t in data.uncertain],
            "화면 글자(불확실)", faint=True,
        ) + _observed([(t.start_s, t.end_s, t.text) for t in data.screen], "화면 글자")
    if NoteCode.NO_SCREEN_TEXT in codes:
        track.status = NO_RESULT
    elif data is None:
        track.status = NO_VIEW_DATA
    elif not track.spans:
        track.status = NO_RESULT
    return track


def _subtitle_track(data: CompareData | None, source: SubtitleSource) -> Track:
    label = {
        SubtitleSource.FILE: "자막 파일",
        SubtitleSource.OCR: "추출한 자막",
    }.get(source, "자막")
    track = Track(TrackId.SUBTITLE, label)
    if source is SubtitleSource.NONE:
        track.status = NO_SUBTITLE_FILE
    elif data is None:
        track.status = NO_VIEW_DATA
    else:
        track.spans = _observed([(c.start_s, c.end_s, c.text) for c in data.cues], label)
        if not track.spans:
            track.status = "읽은 자막 구간 없음"
    return track


def _candidate_track(issues: Sequence[Issue]) -> Track:
    track = Track(TrackId.CANDIDATE, "검수 후보")
    track.spans = [
        Span(
            i.start_s,
            i.end_s,
            f"{_range(i.start_s, i.end_s)} {ISSUE_KIND_LABELS[i.kind]} · "
            f"자동 판정 {VERDICT_LABELS[i.verdict]} · {REVIEW_STATUS_LABELS[i.review_status]}",
            issue_id=i.id,
            verdict=i.verdict,
            review=i.review_status,
        )
        for i in sorted(issues, key=lambda i: (i.start_s, i.end_s, i.id))
    ]
    if not track.spans:
        track.status = NO_CANDIDATES
    return track


def _gap_track(notes: Sequence[AnalysisNote]) -> Track:
    track = Track(TrackId.GAP, "미분석·의심")
    untimed = 0
    for note in notes:
        category = NOTE_CATEGORY_LABELS.get(note.code)
        if category is None:
            continue
        if note.start_s is None or note.end_s is None:
            untimed += 1
            continue
        track.spans.append(Span(
            note.start_s,
            note.end_s,
            f"{_range(note.start_s, note.end_s)} "
            f"[{NOTE_SOURCE_LABELS[note.source]} · {category}] {note.message}",
            faint=note.code is NoteCode.SPEECH_MAYBE_MISSED,
        ))
    # 넓은 구간을 먼저 놓아 그 안의 좁은 구간이 가려지지 않게 한다
    track.spans.sort(key=lambda s: -(s.end_s - s.start_s))
    if not track.spans:
        track.status = (
            f"구간을 특정할 수 없는 안내 {untimed}건 · 위 분석 안내 참고"
            if untimed
            else NO_GAP_RECORDED
        )
    return track


def build_tracks(
    data: CompareData | None,
    issues: Sequence[Issue],
    notes: Sequence[AnalysisNote],
    source: SubtitleSource,
) -> list[Track]:
    codes = {n.code for n in notes}
    return [
        _speech_track(data, codes),
        _screen_track(data, codes),
        _subtitle_track(data, source),
        _candidate_track(issues),
        _gap_track(notes),
    ]
