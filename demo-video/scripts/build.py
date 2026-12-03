"""데이터(JSON)와 공용 템플릿으로 변형본별 HyperFrames 프로젝트를 만든다.

사용: python3 scripts/build.py a_digital_edu normal|error
      python3 scripts/build.py b_culture_event music|silent

템플릿 문법
- {{s03.value}}            화면 문자(screen_text.json)의 값. HTML 이스케이프한다.
- {{t:s03.start}} 등       timing.json의 장면 시각(start, duration, vo_local, vo_dur, total)
- <!--if:s07.time--> … <!--/if:s07.time-->  값이 빈 문자열이면 블록을 통째로 뺀다.
- {{fontface}}             Pretendard @font-face 묶음
- {{captions}}             (A만) 자막 그룹 마크업. subtitles.json에서 만든다.

정상본과 오류본은 같은 템플릿을 쓴다. 오류는 데이터 파일에만 있다.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = {"a_digital_edu": "a", "b_culture_event": "b"}

FONT_WEIGHTS = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "ExtraBold"}
FONTFACE = "\n".join(
    f'@font-face {{ font-family: "Pretendard"; src: url("assets/fonts/Pretendard-{name}.woff2") '
    f'format("woff2"); font-weight: {w}; font-style: normal; font-display: block; }}'
    for w, name in FONT_WEIGHTS.items()
)


AUDIO_B = ('<audio id="bgm" class="clip" data-start="0" data-duration="{{t:total}}" data-media-start="0" '
           'data-track-index="5" data-volume="0.8" data-fade-in="0.6" data-fade-out="2.5" '
           'src="assets/music/easy_lemon.mp3"></audio>')


def load(video: str, name: str):
    return json.loads((ROOT / "data" / video / name).read_text())


def cue_times(video: str, variant: str, timing: dict) -> list[dict]:
    """자막 큐 시각. 내레이션 줄의 음성 구간을 anchor 문구의 글자 위치 비율로 나눈다."""
    scenes = load(video, "scenes.json")["scenes"]
    narration = load(video, "narration.json")[variant]
    subtitles = load(video, "subtitles.json")[variant]
    by_id = {s["id"]: s for s in timing["scenes"]}
    cues = []
    for scene in scenes:
        sc = by_id[scene["id"]]
        line = scene["line"]
        text = narration[line]["text"]
        vo = sc["voice_duration"][variant]
        group = subtitles[line]
        starts = []
        for i, cue in enumerate(group):
            if i == 0:
                starts.append(0.0)
                continue
            pos = text.find(cue["anchor"])
            if pos < 0:
                raise SystemExit(f"{variant} {line}: anchor '{cue['anchor']}' not in narration text")
            starts.append(pos / len(text))
        for i, cue in enumerate(group):
            begin = sc["voice_start"] + vo * starts[i] - (0.15 if i == 0 else 0.05)
            if i + 1 < len(group):
                end = sc["voice_start"] + vo * starts[i + 1] - 0.05
            else:
                end = min(sc["voice_start"] + vo + 0.6, sc["start"] + sc["duration"] - 0.1)
            cues.append({"line": line, "index": i, "text": cue["text"], "scene": scene["id"],
                         "start": round(begin, 3), "end": round(end, 3)})
    return cues


def captions_markup(cues: list[dict]) -> str:
    out = []
    for n, c in enumerate(cues):
        out.append(
            f'<div id="cap{n:02d}" class="cap clip" data-start="{c["start"]}" '
            f'data-duration="{round(c["end"] - c["start"], 3)}" data-layout-allow-caption-zone>'
            f'<span class="cap-text">{html.escape(c["text"])}</span></div>'
        )
    return "\n    ".join(out)


def render_template(src: str, screen: dict, timing: dict | None, extra: dict) -> str:
    def if_block(m: re.Match) -> str:
        key = m.group(1)
        if key not in screen:
            raise SystemExit(f"unknown key in if-block: {key}")
        return m.group(2) if screen[key] else ""

    src = re.sub(r"<!--if:([\w.]+)-->(.*?)<!--/if:\1-->", if_block, src, flags=re.S)

    def timing_value(m: re.Match) -> str:
        scene_id, field = m.group(1), m.group(2)
        if scene_id == "total":
            return str(timing["total"])
        sc = next(s for s in timing["scenes"] if s["id"] == scene_id)
        if field == "vo_local":
            return str(round(sc["voice_start"] - sc["start"], 3))
        if field == "vo_dur":
            return str(extra["vo_dur"][scene_id])
        return str(sc[field])

    if "audio" in extra:
        src = src.replace("{{audio}}", extra["audio"])
    src = re.sub(r"\{\{t:(\w+)\.?(\w*)\}\}", timing_value, src)

    def value(m: re.Match) -> str:
        key = m.group(1)
        if key in extra:
            return extra[key]
        if key not in screen:
            raise SystemExit(f"unknown template key: {key}")
        return html.escape(screen[key])

    out = re.sub(r"\{\{([\w.]+)\}\}", value, src)
    leftover = re.findall(r"\{\{.*?\}\}", out)
    if leftover:
        raise SystemExit(f"unresolved placeholders: {leftover}")
    return out


def build(video: str, variant: str) -> Path:
    tdir = ROOT / "templates" / TEMPLATE_DIR[video]
    out = ROOT / "build" / f"{video}_{variant}"
    if out.exists():
        shutil.rmtree(out)
    (out / "compositions").mkdir(parents=True)
    (out / "assets").mkdir()

    screen_all = load(video, "screen_text.json")
    screen_variant = variant if variant in screen_all else "default"
    screen = dict(screen_all[screen_variant])
    screen.update(screen_all.get("variant_overrides", {}).get(variant, {}))
    extra = {"fontface": FONTFACE, "variant": variant}
    if (tdir / "scene.css").exists():
        extra["scene_css"] = (tdir / "scene.css").read_text()

    timing = None
    if video == "a_digital_edu":
        timing = load(video, "timing.json")
        extra["vo_dur"] = {s["id"]: s["voice_duration"][variant] for s in timing["scenes"]}
        cues = cue_times(video, variant, timing)
        extra["captions"] = captions_markup(cues)
        (out / "cues.json").write_text(json.dumps(cues, ensure_ascii=False, indent=2))
        shutil.copy(ROOT / "out" / "tts" / video / variant / "narration.wav", out / "assets" / "narration.wav")
    else:
        # 내레이션이 없는 영상: 장면 길이는 scenes.json에 적힌 값을 그대로 쓴다.
        cursor, scenes_t = 0.0, []
        for sc in load(video, "scenes.json")["scenes"]:
            scenes_t.append({"id": sc["id"], "start": round(cursor, 3), "duration": sc["duration"]})
            cursor += sc["duration"]
        timing = {"total": round(cursor, 3), "scenes": scenes_t}
        extra["vo_dur"] = {}
        extra["audio"] = AUDIO_B if variant == "music" else ""

    for f in tdir.rglob("*.html"):
        rel = f.relative_to(tdir)
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(render_template(f.read_text(), screen, timing, extra))

    shutil.copytree(ROOT / "assets" / "fonts", out / "assets" / "fonts")
    shutil.copytree(ROOT / "assets" / "vendor", out / "assets" / "vendor")
    if video == "b_culture_event" and variant == "music":
        shutil.copytree(ROOT / "assets" / "music", out / "assets" / "music")
    (out / "hyperframes.json").write_text(json.dumps({
        "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
        "paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
        "media": {"autoProxy": True},
    }, indent=2) + "\n")
    (out / "meta.json").write_text(json.dumps({"id": f"{video}_{variant}", "name": f"{video}_{variant}"}, indent=2) + "\n")
    (out / "screen_text.resolved.json").write_text(json.dumps(screen, ensure_ascii=False, indent=2))
    return out


def main() -> None:
    video, variant = sys.argv[1], sys.argv[2]
    path = build(video, variant)
    print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
