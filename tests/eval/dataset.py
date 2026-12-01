"""`input/`의 평가 영상과 정답 자막(같은 이름의 SRT)을 고른다.

검증용 영상은 원인 분석이나 규칙 조정에 쓰지 않고 마지막 전후 비교에만 쓴다. 조정에 쓴 자료로
성능을 보고하면 실제보다 좋게 나오기 때문이다. 목록은 측정을 시작하기 전에 정했다.

영상 이름은 저장소에 넣지 않고 `<자료>/eval/videos.json`에서 읽는다.
  {"holdout": ["이름", ...], "ocr_default": ["이름", ...], "repeat_pairs": ["모델:이름", ...]}
`holdout`은 꼭 있어야 하고, 적은 이름의 영상이 모두 있어야 한다.
목록이 없거나 이름이 틀리면 검증용이 개발용에 섞이므로 멈춘다.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from barrierfree.media.subtitles import SubtitleError, load_subtitle_file
from barrierfree.models import SubtitleCue

SPLITS = ("dev", "holdout", "all")


def video_list(root: Path, key: str) -> list[str]:
    """`<root>/eval/videos.json`의 이름 목록(NFC). 파일이나 항목이 없으면 빈 목록."""
    path = root / "eval" / "videos.json"
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    values = data.get(key, []) if isinstance(data, dict) else None
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError(f"{path}: {key}는 문자열 목록이어야 합니다.")
    return [unicodedata.normalize("NFC", v) for v in values]


@dataclass(frozen=True)
class Item:
    name: str
    video: Path
    cues: list[SubtitleCue]


def load(root: Path, split: str = "dev") -> tuple[list[Item], list[tuple[str, str]]]:
    """(쓸 수 있는 영상, 건너뛴 영상과 이유). 이름은 NFC로 맞춘다(macOS는 자모를 풀어 저장한다)."""
    if split not in SPLITS:
        raise ValueError(f"split은 {SPLITS} 중 하나여야 합니다: {split}")
    holdout = set(video_list(root, "holdout")) if split != "all" else set()
    if split != "all" and not holdout:
        raise ValueError(f"검증용 영상 목록(holdout)이 필요합니다: {root / 'eval' / 'videos.json'}")
    videos = [(unicodedata.normalize("NFC", v.stem), v) for v in sorted(root.glob("*.mp4"))]
    missing = sorted(holdout - {name for name, _video in videos})
    if missing:  # 이름이 틀리면 그 검증용 영상이 개발용으로 분류된다
        raise ValueError(f"holdout에 적은 영상이 {root}에 없습니다: {missing}")
    items: list[Item] = []
    skipped: list[tuple[str, str]] = []
    for name, video in videos:
        if split != "all" and (name in holdout) != (split == "holdout"):
            continue
        subtitle = video.with_suffix(".srt")
        if not subtitle.is_file():
            skipped.append((name, "정답 자막 없음"))
            continue
        try:
            cues = load_subtitle_file(subtitle).cues
        except (OSError, SubtitleError) as exc:
            skipped.append((name, f"자막을 읽을 수 없음: {exc}"))
            continue
        items.append(Item(name, video, cues))
    return items, skipped
