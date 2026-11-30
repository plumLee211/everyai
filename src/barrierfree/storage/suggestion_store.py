"""사용자가 고친 제안 문구의 저장. 분석별 파일 하나이며 DB 구조는 바꾸지 않는다.

자동 후보는 저장하지 않는다(후보에서 다시 만든다). 사람이 고친 것만 남는다. 읽을 수 없는 파일은
덮어쓰지 않는다. 사람이 적은 글을 잃지 않기 위해서다.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from barrierfree.storage.compare_data import compare_data_path

_VERSION = 1
MAX_TEXT_CHARS = 5_000
_MAX_BYTES = 10 * 1024 * 1024


class SuggestionFileError(Exception):
    """고친 문구 파일을 읽거나 쓰지 못했다."""


def suggestions_path(data_dir: str | Path, session_id: str) -> Path:
    name = compare_data_path(data_dir, session_id).name  # 분석 id의 형식도 여기서 확인한다
    return Path(data_dir) / "artifacts" / "suggestions" / name


def load_edits(data_dir: str | Path, session_id: str) -> dict[str, str]:
    """{후보 id: 고친 문구}. 파일이 없으면 비어 있다."""
    path = suggestions_path(data_dir, session_id)
    try:
        if path.stat().st_size > _MAX_BYTES:
            raise SuggestionFileError("고친 문구 파일이 너무 큽니다.")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        raise SuggestionFileError("고친 문구 파일을 읽지 못했습니다.") from exc
    texts = payload.get("texts") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != _VERSION
        or not isinstance(texts, dict)
        or not all(isinstance(v, str) for v in texts.values())
    ):
        raise SuggestionFileError("고친 문구 파일의 형식이 다릅니다.")
    return dict(texts)


def save_edit(data_dir: str | Path, session_id: str, issue_id: str, text: str | None) -> None:
    """한 후보의 고친 문구를 저장한다. `None`이면 지워 자동 후보로 되돌린다."""
    texts = load_edits(data_dir, session_id)
    if text is None:
        if issue_id not in texts:
            return
        del texts[issue_id]
    else:
        texts[issue_id] = text[:MAX_TEXT_CHARS]
    path = suggestions_path(data_dir, session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as f:
                json.dump({"version": _VERSION, "texts": texts}, f, ensure_ascii=False)
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
    except OSError as exc:
        raise SuggestionFileError("고친 문구를 저장하지 못했습니다.") from exc
