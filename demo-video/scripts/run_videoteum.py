"""Video Teum(everyai) 분석 파이프라인을 GUI 없이 실행해 결과를 그대로 저장한다.

everyai 저장소의 코드는 읽기만 한다. 분석 기록·캐시는 이 저장소의 out/videoteum_data에 둔다.
앱과 같은 방식으로 엔진을 만들고(기본 설정, 장치에 맞는 추천 모델), 결과를 고치지 않고 JSON으로 남긴다.

  PYTHONPATH=<everyai>/src BARRIERFREE_MODEL_DIR=<everyai>/models <everyai>/.venv/bin/python scripts/run_videoteum.py

자막 파일이 없는 영상에서 앱이 자막 영역을 물으면, 사람이 추정 영역을 그대로 확인한 것과 같게 CONFIRMED로 답한다.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FINAL = ROOT / "out" / "final"
DATA = ROOT / "out" / "videoteum_data"

RUNS = [
    ("A_digital_edu_normal", "A_digital_edu_normal.mp4", "A_digital_edu_normal.srt"),
    ("A_digital_edu_error", "A_digital_edu_error.mp4", "A_digital_edu_error.srt"),
    ("B_culture_event_music", "B_culture_event_music.mp4", None),
    ("B_culture_event_silent", "B_culture_event_silent.mp4", None),
]


def plain(o):
    if is_dataclass(o):
        return {k: plain(v) for k, v in asdict(o).items()}
    if isinstance(o, Enum):
        return o.value
    if isinstance(o, dict):
        return {str(k): plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [plain(v) for v in o]
    return o


def main() -> None:
    from barrierfree.config import AnalysisConfig
    from barrierfree.engines.device import detect_device, recommend_model
    from barrierfree.engines.ocr import EasyOcrEngine
    from barrierfree.engines.stt import FasterWhisperEngine
    from barrierfree.paths import bundled_model_dir
    from barrierfree.pipeline import AnalysisPipeline, RegionAction, RegionDecision
    from barrierfree.settings import AppSettings, apply_settings, effective_model
    from barrierfree.storage.cache import FileCache
    from barrierfree.storage.repository import Repository

    DATA.mkdir(parents=True, exist_ok=True)
    base = AnalysisConfig()
    device = detect_device()
    rec = recommend_model(device, base)
    settings = AppSettings()
    model_dir = bundled_model_dir()
    model = effective_model(settings, rec.model)
    stt = FasterWhisperEngine(model, device=rec.device, compute_type=rec.compute_type, model_dir=model_dir)
    ocr = EasyOcrEngine(gpu=rec.device == "cuda", model_dir=model_dir)
    repo = Repository(DATA / "barrierfree.db")
    cache = FileCache(DATA / "cache", repo)
    prompts: list[dict] = []

    def confirm(estimate):
        prompts.append({"estimate": plain(estimate), "answer": "CONFIRMED"})
        return RegionDecision(RegionAction.CONFIRMED, None)

    out_dir = ROOT / "out" / "reports" / "videoteum"
    out_dir.mkdir(parents=True, exist_ok=True)
    only = set(sys.argv[1:])
    for name, video, srt in RUNS:
        if only and name not in only:
            continue
        prompts.clear()
        pipeline = AnalysisPipeline(repo=repo, cache=cache, stt=stt, ocr=ocr,
                                    config=apply_settings(base, settings), data_dir=DATA,
                                    confirm_region=confirm, on_progress=lambda e: None)
        result = pipeline.run(FINAL / video, FINAL / srt if srt else None)
        issues = repo.list_issues(result.session_id)
        notes = repo.list_notes(result.session_id)
        record = {
            "video": video, "subtitle": srt, "session_id": result.session_id,
            "stt_model": model, "device": rec.device, "subtitle_source": plain(result.subtitle_source),
            "issue_count": result.issue_count, "region_prompts": list(prompts),
            "issues": [plain(i) for i in sorted(issues, key=lambda i: (i.start_s, i.end_s))],
            "notes": [plain(n) for n in notes], "notices": result.notices,
        }
        (out_dir / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2))
        print(f"{name}: {result.issue_count} issue(s), model={model}, subtitle_source={record['subtitle_source']}")
        for i in record["issues"]:
            print(f"  {i['start_s']:6.2f}-{i['end_s']:6.2f} {i['source']:<20} {i['kind']:<22} {i['verdict']:<16} {i['reason'][:90]}")


if __name__ == "__main__":
    main()
