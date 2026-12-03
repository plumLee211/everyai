"""storyboard.json + 녹화 + 내레이션 → HyperFrames 프로젝트, 자막(SRT), 오디오 믹스.

사용: python3 product_demo/scripts/build_demo.py
결과: product_demo/build/{captioned,clean,thumb}/, build/audio_mix.wav, build/cues.json,
      out/final/video-teum-demo.srt
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
REPO = DEMO.parent
BUILD = DEMO / "build"
FINAL = DEMO / "out" / "final"

W, H = 1920, 1080
FRAME_X, FRAME_Y, FRAME_W, FRAME_H = 252, 74, 1416, 885  # 앱 녹화가 놓이는 자리(자막 띠 위)
LOGICAL_W, LOGICAL_H = 1440, 900  # 녹화한 창의 논리 크기
D = FRAME_W / LOGICAL_W
CAPTION_TOP = 960
MUSIC = REPO / "assets" / "music" / "easy_lemon.mp3"

FONT_WEIGHTS = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "ExtraBold"}
FONTFACE = "\n".join(
    f'@font-face {{ font-family: "Pretendard"; src: url("assets/fonts/Pretendard-{n}.woff2") '
    f'format("woff2"); font-weight: {w}; font-style: normal; font-display: block; }}'
    for w, n in FONT_WEIGHTS.items()
)

NAVY, BLUE, BG, LINE, MUTED = "#1b2537", "#2f5bd0", "#f1f3f6", "#dce2ec", "#566477"
VOICE, SCREEN, CAPTION, ISSUE = "#5f7bbe", "#4c8a75", "#8070b8", "#b83a3a"

# 결과 그래픽의 모양 아이콘(색만으로 구분하지 않는다): 체크, 가위표, 가로줄
ICON_PATHS = {"check": "M10 27 L21 38 L42 15", "cross": "M14 14 L38 38 M38 14 L14 38", "dash": "M12 26 L40 26"}


def load(name: str):
    return json.loads((DEMO / "data" / name).read_text())


STORY = load("storyboard.json")
NARRATION = {line["id"]: line for line in load("narration.json")["lines"]}
DUR = load("voice_durations.json")
FPS = STORY["fps"]


def run(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


# ----- 녹화 기록 -----


class Recording:
    def __init__(self, name: str) -> None:
        folder = DEMO / "out" / "recordings" / name
        self.video = folder / "screen.mp4"
        self.offset = json.loads((folder / "sync.json").read_text())["offset"]
        self.events = json.loads((folder / "events.json").read_text())

    def event(self, name: str) -> dict:
        for e in self.events:
            if e["name"] == name:
                return e
        raise KeyError(name)

    def at(self, expr: str) -> float:
        """'이름±초' → 녹화 영상 시각."""
        m = re.fullmatch(r"([^+\-]+?)([+\-]\d+(?:\.\d+)?)?", expr)
        name, delta = m[1], float(m[2] or 0)
        return self.event(name)["t"] + self.offset + delta

    def rect(self, ref: str) -> list[float]:
        """'키@이벤트' → 창 좌표 [x, y, w, h]."""
        key, name = ref.split("@", 1)
        event = self.event(name)
        if key == "pos":
            x, y = event["pos"]
            return [x, y, 0, 0]
        # 위젯 좌표(rects)를 먼저 본다. 같은 이름의 기록 값(예: status 글자)과 섞이지 않게 한다.
        value = event.get("rects", {}).get(key, event.get(key))
        if not (isinstance(value, list) and len(value) == 4):
            raise KeyError(f"좌표가 아니다: {ref} = {value!r}")
        return value


RECS = {name: Recording(name) for name in "abc"}


def resolve_rect(rec: Recording, item: dict) -> list[float]:
    x, y, w, h = rec.rect(item["rect"])
    if "size" in item:
        w, h = item["size"]
        x, y = x - w / 2, y - h / 2
    if "sub" in item:
        dx, dy, w, h = item["sub"]
        x, y = x + dx, y + dy
    pad = item.get("pad", 0)
    return [x - pad, y - pad, w + 2 * pad, h + 2 * pad]


def zoom_state(rect: list[float] | None, max_scale: float = 2.4) -> dict:
    if rect is None:
        return {"x": 0, "y": 0, "scale": 1}
    x, y, w, h = rect
    scale = max(1.0, min(max_scale, LOGICAL_W / w, LOGICAL_H / h))
    cx, cy = (x + w / 2) * D, (y + h / 2) * D
    tx = min(0.0, max(FRAME_W * (1 - scale), FRAME_W / 2 - cx * scale))
    ty = min(0.0, max(FRAME_H * (1 - scale), FRAME_H / 2 - cy * scale))
    return {"x": round(tx, 1), "y": round(ty, 1), "scale": round(scale, 4)}


# ----- 시각 계산 -----


def scene_starts() -> dict[int, float]:
    starts, cursor = {}, 0.0
    for scene in STORY["scenes"]:
        starts[scene["id"]] = round(cursor, 3)
        cursor += scene["duration"]
    return starts


STARTS = scene_starts()
TOTAL = round(sum(s["duration"] for s in STORY["scenes"]), 3)


def voice_times() -> list[tuple[str, float, float]]:
    out = []
    for scene in STORY["scenes"]:
        items = sorted(scene["voice"].items(), key=lambda kv: kv[1])
        for i, (line, offset) in enumerate(items):
            start = STARTS[scene["id"]] + offset
            end = start + DUR[line]
            limit = STARTS[scene["id"]] + (items[i + 1][1] if i + 1 < len(items) else scene["duration"])
            if end > limit + 0.01:
                raise SystemExit(f"{line}: 음성이 {end - limit:.2f}초 넘친다")
            out.append((line, round(start, 3), round(end, 3)))
    return out


def caption_cues() -> list[dict]:
    quote = STORY["quote"]
    cues = [{"start": 0.1, "end": round(quote["to"] - quote["from"], 3), "text": quote["caption"], "line": "quote"}]
    voices = voice_times()
    for i, (line, start, end) in enumerate(voices):
        parts = NARRATION[line]["cues"]
        total = sum(len(p) for p in parts)
        next_start = voices[i + 1][1] if i + 1 < len(voices) else TOTAL
        cursor = start
        for n, part in enumerate(parts):
            span = DUR[line] * len(part) / total
            stop = cursor + span if n + 1 < len(parts) else min(end + 0.5, next_start - 0.05, TOTAL - 0.05)
            cues.append({"start": round(cursor, 3), "end": round(stop, 3), "text": part, "line": line})
            cursor += span
    return cues


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(cues: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(
        f"{n}\n{srt_time(c['start'])} --> {srt_time(c['end'])}\n{c['text']}\n\n" for n, c in enumerate(cues, 1)
    ), encoding="utf-8")


# ----- 영상 조각 -----


def cut_clips(assets: Path) -> dict[str, float]:
    clips = assets / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    rates = {}
    for scene in STORY["scenes"]:
        for n, seg in enumerate(scene.get("segments", [])):
            rec = RECS[seg["rec"]]
            start, stop = rec.at(seg["from"]), rec.at(seg["to"])
            rate = (stop - start) / seg["dur"]
            rates[f"{scene['id']}-{n}"] = rate
            frames = round(seg["dur"] * FPS)
            run("-ss", f"{start:.3f}", "-t", f"{stop - start:.3f}", "-i", str(rec.video), "-an", "-vf",
                f"setpts=(PTS-STARTPTS)/{rate:.5f},fps={FPS},tpad=stop_mode=clone:stop_duration=2,"
                "scale=2160:1350:flags=lanczos",
                "-frames:v", str(frames), "-c:v", "libx264", "-preset", "medium", "-crf", "16",
                "-g", "15", "-pix_fmt", "yuv420p", str(clips / f"s{scene['id']}-{n}.mp4"))
    quote = STORY["quote"]
    source = REPO / quote["video"]
    run("-ss", str(quote["from"]), "-t", str(quote["to"] - quote["from"]), "-i", str(source), "-an",
        "-c:v", "libx264", "-crf", "16", "-g", "15", "-pix_fmt", "yuv420p", str(clips / "quote.mp4"))
    run("-ss", str(quote["freeze_at"]), "-i", str(source), "-frames:v", "1", str(clips / "freeze.png"))
    return rates


# ----- 오디오 -----


def mix_audio(path: Path) -> None:
    voices = voice_times()
    work = path.parent
    inputs, filters = [], []
    for i, (line, start, _) in enumerate(voices):
        inputs += ["-i", str(DEMO / "out" / "tts" / f"{line}.wav")]
        ms = int(round(start * 1000))
        filters.append(f"[{i}]adelay={ms}|{ms}[a{i}]")
    labels = "".join(f"[a{i}]" for i in range(len(voices)))
    filters.append(f"{labels}amix=inputs={len(voices)}:normalize=0,apad,atrim=0:{TOTAL},"
                   "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[out]")
    narration = work / "narration.wav"
    run(*inputs, "-filter_complex", ";".join(filters), "-map", "[out]", "-ac", "2", str(narration))

    quote = STORY["quote"]
    length = quote["to"] - quote["from"]
    original = work / "quote.wav"
    run("-ss", str(quote["from"]), "-t", str(length), "-i", str(REPO / quote["video"]), "-vn", "-af",
        f"loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,afade=t=in:d=0.08,afade=t=out:st={length - 0.15}:d=0.15",
        "-ac", "2", str(original))

    # 배경음악: 원본 음성 구간에는 아예 없고, 그 뒤 낮게 깔며 엔딩 크레딧에서만 조금 올린다.
    music = work / "music.wav"
    end_at = STARTS[7] + STORY["scenes"][6]["endcard_at"]
    run("-i", str(MUSIC), "-i", str(MUSIC), "-filter_complex",
        f"[0][1]acrossfade=d=4,atrim=0:{TOTAL},loudnorm=I=-31:TP=-6:LRA=11,aresample=48000,"
        f"volume='if(lt(t,{length + 0.2}),0,min(1,(t-{length + 0.2})/1.5))*if(gt(t,{end_at + 4.6}),2,1)':eval=frame,"
        f"afade=t=out:st={TOTAL - 2.5}:d=2.5[m]",
        "-map", "[m]", "-ac", "2", str(music))
    run("-i", str(narration), "-i", str(original), "-i", str(music), "-filter_complex",
        f"[1]apad,atrim=0:{TOTAL}[q];[0][q][2]amix=inputs=3:normalize=0,alimiter=limit=0.84:level=false,"
        f"atrim=0:{TOTAL}[out]", "-map", "[out]", "-ar", "48000", "-ac", "2", str(path))


# ----- 검증 가능한 수치 -----


def evidence(case: str) -> list[dict]:
    return load(f"evidence/{case}.issues.json")


def results_table() -> list[dict]:
    """6개 입력 조건의 후보 수는 분석 결과 파일에서 센다. 설명과 어긋나면 빌드를 멈춘다."""
    count = {c: len(evidence(c)) for c in ("a-n-s", "a-n-o", "a-e-s", "a-e-o", "b-m", "b-s")}
    kinds = {c: sorted(i["kind"] for i in evidence(c)) for c in count}
    for case in ("a-n-s", "a-n-o"):
        assert kinds[case].count("OCR_UNCERTAIN") == 1, case
    assert kinds["a-e-s"] == ["SCREEN_ONLY_INFO", "VALUE_MISMATCH"]
    assert kinds["a-e-o"] == ["EXPRESSION_DIFFERENCE", "SCREEN_ONLY_INFO", "VALUE_MISMATCH"]
    for case in ("b-m", "b-s"):
        assert set(kinds[case]) == {"NO_SPEECH_TO_COMPARE"}, case
    assert any("오디오 트랙이 없" in n for n in load("evidence/b-s.notices.json")["notices"])
    assert count == {"a-n-s": 2, "a-n-o": 6, "a-e-s": 2, "a-e-o": 3, "b-m": 6, "b-s": 6}, count
    return [
        {"video": "교육 안내 정상본", "srt": "있음", "count": count["a-n-s"],
         "note": f"오탐 {count['a-n-s'] - 1}건(지명 인식 오류), 글자 인식 불확실 안내 1건"},
        {"video": "교육 안내 정상본", "srt": "없음", "count": count["a-n-o"],
         "note": f"오탐 {count['a-n-o'] - 1}건, 글자 인식 불확실 안내 1건"},
        {"video": "교육 안내 오류본", "srt": "있음", "count": count["a-e-s"],
         "note": "수강료 불일치, 장소의 음성 미전달 후보"},
        {"video": "교육 안내 오류본", "srt": "없음", "count": count["a-e-o"],
         "note": "같은 후보 2건에 표현 차이 1건 추가"},
        {"video": "행사 안내 · 배경음악", "srt": "없음", "count": count["b-m"],
         "note": f"{count['b-m']}건 모두 비교할 음성 없음"},
        {"video": "행사 안내 · 무음", "srt": "없음", "count": count["b-s"],
         "note": f"같은 {count['b-s']}건과 오디오 트랙 없음 안내"},
    ]


# ----- HTML -----


def scene_page(sid: int, duration: float, css: str, body: str, script: str) -> str:
    return f"""<template>
  <style>
{FONTFACE}
    [data-composition-id="s{sid}"] {{ position: absolute; inset: 0; font-family: "Pretendard", sans-serif;
      color: {NAVY}; word-break: keep-all; }}
{css}
  </style>
  <div id="root" data-composition-id="s{sid}" data-width="{W}" data-height="{H}">
{body}
  </div>
  <script>
    (function () {{
      const tl = gsap.timeline({{ paused: true }});
{script}
      tl.set({{}}, {{}}, {duration});
      window.__timelines = window.__timelines || {{}};
      window.__timelines["s{sid}"] = tl;
    }})();
  </script>
</template>
"""


class Anim:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def show(self, sel: str, at: float, until: float | None = None, y: int = 12, dur: float = 0.35) -> None:
        self.lines.append(f'      tl.fromTo("{sel}", {{opacity: 0, y: {y}}}, {{opacity: 1, y: 0, duration: {dur}, '
                          f'ease: "power2.out", immediateRender: false}}, {at:.3f});')
        if until is not None:
            self.lines.append(f'      tl.to("{sel}", {{opacity: 0, duration: 0.2}}, {until:.3f});')

    def move(self, sel: str, before: dict, after: dict, at: float, dur: float) -> None:
        if dur <= 0:
            self.lines.append(f'      tl.set("{sel}", {json.dumps(after)}, {at:.3f});')
            return
        self.lines.append(f'      tl.fromTo("{sel}", {json.dumps(before)}, {{...{json.dumps(after)}, duration: {dur}, '
                          f'ease: "power2.inOut", immediateRender: false}}, {at:.3f});')

    def text(self) -> str:
        return "\n".join(self.lines)


def header(sid: int, title: str) -> str:
    return (f'    <div id="s{sid}-head" class="head"><span class="num">0{sid}</span>'
            f'<span class="title">{html.escape(title)}</span></div>')


def header_css(sid: int) -> str:
    return f"""    #s{sid}-bg {{ position: absolute; inset: 0; background: {BG}; }}
    #s{sid}-head {{ position: absolute; left: 36px; top: 14px; height: 48px; display: flex; align-items: center;
      gap: 14px; white-space: nowrap; }}
    #s{sid}-head .num {{ font-size: 34px; font-weight: 800; color: {BLUE}; }}
    #s{sid}-head .title {{ font-size: 25px; font-weight: 700; }}
    .s{sid}-chips {{ position: absolute; right: 36px; top: 14px; height: 48px; display: flex; gap: 12px;
      align-items: center; opacity: 0; white-space: nowrap; }}
    .s{sid}-chips span {{ border-radius: 10px; padding: 0 18px; height: 46px; display: flex; align-items: center; }}
    .s{sid}-chips .focus {{ background: {NAVY}; color: #fff; font-size: 25px; font-weight: 700; }}
    .s{sid}-chips .note {{ background: #fff; border: 2px solid #c6cfde; color: {NAVY}; font-size: 21px; font-weight: 600; }}"""


def app_scene(scene: dict, rates: dict) -> str:
    sid, duration = scene["id"], scene["duration"]
    anim = Anim()
    videos, overlays = [], []
    segments = scene["segments"]
    for n, seg in enumerate(segments):
        videos.append(
            f'        <video id="s{sid}-v{n}" class="clip" data-start="{seg["at"]}" data-duration="{seg["dur"]}" '
            f'data-track-index="1" muted playsinline src="assets/clips/s{sid}-{n}.mp4"></video>')

    def rec_for(t: float) -> Recording:
        current = segments[0]
        for seg in segments:
            if seg["at"] <= t + 1e-6:
                current = seg
        return RECS[current["rec"]]

    # 확대
    state = zoom_state(None)
    anim.lines.append(f'      tl.set("#s{sid}-zoom", {json.dumps(state)}, 0);')
    for z in scene.get("zooms", []):
        rect = None if z["rect"] == "full" else resolve_rect(rec_for(z["at"]), z)
        after = zoom_state(rect, z.get("max", 2.4))
        anim.move(f"#s{sid}-zoom", state, after, z["at"], z.get("dur", 0.0))
        state = after

    # 강조 테두리: 확대 층 안에 놓아 함께 움직인다
    for n, item in enumerate(scene.get("highlights", [])):
        x, y, w, h = (v * D for v in resolve_rect(rec_for(item["from"]), item))
        kind = "issue" if "value_row" in item["rect"] else "focus"
        overlays.append(f'        <div id="s{sid}-h{n}" class="hl {kind}" style="left:{x:.1f}px;top:{y:.1f}px;'
                        f'width:{w:.1f}px;height:{h:.1f}px"></div>')
        anim.show(f"#s{sid}-h{n}", item["from"], item["to"], y=0)

    # 실제로 누른 시각·자리에 표시
    ripple = 0
    for seg in segments:
        rec = RECS[seg["rec"]]
        start, stop = rec.at(seg["from"]), rec.at(seg["to"])
        rate = (stop - start) / seg["dur"]
        for event in rec.events:
            if not event["name"].startswith("click:"):
                continue
            t = event["t"] + rec.offset
            if not start <= t <= stop - 0.1:
                continue
            at = seg["at"] + (t - start) / rate
            x, y = (v * D for v in event["pos"])
            overlays.append(f'        <div id="s{sid}-r{ripple}" class="ripple" style="left:{x - 26:.1f}px;'
                            f'top:{y - 26:.1f}px"></div>')
            anim.lines.append(
                f'      tl.fromTo("#s{sid}-r{ripple}", {{opacity: 0.95, scale: 0.35}}, {{opacity: 0, scale: 1.35, '
                f'duration: 0.55, ease: "power2.out", immediateRender: false}}, {at:.3f});')
            ripple += 1

    # 안내 칩
    groups: dict[tuple[float, float], list[dict]] = {}
    for chip in scene.get("chips", []):
        groups.setdefault((chip["from"], chip["to"]), []).append(chip)
    windows = sorted(groups)
    for earlier, later in zip(windows, windows[1:]):
        if later[0] < earlier[1]:
            raise SystemExit(f"장면 {sid}: 안내 칩 구간이 겹친다 {earlier} {later}")
    chips = []
    for n, ((start, stop), items) in enumerate(sorted(groups.items())):
        spans = []
        for chip in sorted(items, key=lambda c: c["kind"] != "note"):
            text = chip["text"]
            if "{rate2}" in text:
                text = text.replace("{rate2}", f"{rates[f'{sid}-1']:.1f}")
            spans.append(f'<span class="{chip["kind"]}">{html.escape(text)}</span>')
        chips.append(f'    <div id="s{sid}-c{n}" class="s{sid}-chips">{"".join(spans)}</div>')
        anim.show(f"#s{sid}-c{n}", start, stop, y=-8)

    extra_body, extra_css = "", ""
    if "process" in scene:
        p = scene["process"]
        scale = 1100 / FRAME_W
        small = {"x": 40 - FRAME_X, "y": 180 - FRAME_Y, "scale": round(scale, 4)}
        normal = {"x": 0, "y": 0, "scale": 1}
        anim.move(f"#s{sid}-frame", normal, small, p["from"], 0.7)
        anim.move(f"#s{sid}-frame", small, normal, p["to"] - 0.2, 0.3)
        nodes = [("in0", VOICE, "음성 인식"), ("in1", SCREEN, "화면 문자 인식"), ("in2", CAPTION, "자막 파일")]
        inputs = "".join(f'<div id="s{sid}-{k}" class="node" style="border-color:{c}">{t}</div>' for k, c, t in nodes)
        arrow = (f'<svg width="30" height="22" viewBox="0 0 30 22"><path d="M3 3 L15 18 L27 3" fill="none" '
                 f'stroke="{BLUE}" stroke-width="5"/></svg>')
        extra_body = f"""    <div id="s{sid}-proc">
      <div class="cap">처리 과정 (설명 그래픽)</div>
      <div class="inputs">{inputs}</div>
      <div id="s{sid}-a0" class="arrow">{arrow}</div>
      <div id="s{sid}-cmp" class="node wide">시간대별 비교</div>
      <div id="s{sid}-a1" class="arrow">{arrow}</div>
      <div id="s{sid}-out" class="node wide result">검수 후보 생성</div>
    </div>"""
        extra_css = f"""    #s{sid}-proc {{ position: absolute; left: 1180px; top: 180px; width: 700px; opacity: 0;
      display: flex; flex-direction: column; align-items: center; gap: 20px; }}
    #s{sid}-proc .cap {{ font-size: 22px; color: {MUTED}; font-weight: 600; }}
    #s{sid}-proc .inputs {{ display: flex; flex-direction: column; gap: 14px; width: 520px; }}
    #s{sid}-proc .node {{ background: #fff; border: 2px solid {LINE}; border-left-width: 12px; border-radius: 12px;
      font-size: 32px; font-weight: 700; padding: 18px 28px; opacity: 0; }}
    #s{sid}-proc .wide {{ width: 520px; border-left-width: 2px; text-align: center; }}
    #s{sid}-proc .result {{ background: {NAVY}; border-color: {NAVY}; color: #fff; }}
    #s{sid}-proc .arrow {{ height: 22px; opacity: 0; }}"""
        anim.show(f"#s{sid}-proc", p["from"] + 0.4, p["to"] - 0.3)
        for i, key in enumerate(("in0", "in1", "in2", "a0", "cmp", "a1", "out")):
            anim.show(f"#s{sid}-{key}", p["from"] + 0.8 + i * 0.85, y=14)

    css = header_css(sid) + f"""
    #s{sid}-frame {{ position: absolute; left: {FRAME_X}px; top: {FRAME_Y}px; width: {FRAME_W}px; height: {FRAME_H}px;
      overflow: hidden; border-radius: 14px; background: #fff; box-shadow: 0 0 0 2px {LINE}, 0 18px 40px rgba(27,37,55,.14);
      transform-origin: 0 0; }}
    #s{sid}-zoom {{ position: absolute; left: 0; top: 0; width: {FRAME_W}px; height: {FRAME_H}px; transform-origin: 0 0; }}
    #s{sid}-zoom video {{ position: absolute; left: 0; top: 0; width: {FRAME_W}px; height: {FRAME_H}px; }}
    #s{sid}-zoom .hl {{ position: absolute; border-radius: 8px; opacity: 0; z-index: 3;
      box-shadow: 0 0 0 2px #fff; }}
    #s{sid}-zoom .hl.focus {{ border: 4px solid {BLUE}; }}
    #s{sid}-zoom .hl.issue {{ border: 4px solid {ISSUE}; }}
    #s{sid}-zoom .ripple {{ position: absolute; width: 52px; height: 52px; border-radius: 50%; opacity: 0; z-index: 4;
      border: 5px solid {BLUE}; background: rgba(47,91,208,.18); }}
{extra_css}"""
    body = "\n".join([
        f'    <div id="s{sid}-bg"></div>', header(sid, scene["title"]), *chips,
        f'    <div id="s{sid}-frame" data-layout-allow-overflow>', f'      <div id="s{sid}-zoom" data-layout-allow-overflow>',
        *videos, *overlays, "      </div>", "    </div>", extra_body,
    ])
    return scene_page(sid, duration, css, body, anim.text())


def scene1(scene: dict) -> str:
    q = STORY["quote"]
    k = 0.85
    ox, oy, vw, vh = 144, 24, int(1920 * k), int(1080 * k)
    length = round(q["to"] - q["from"], 3)

    def box(values: list[int]) -> str:
        x, y, w, h = values
        return f"left:{ox + x * k:.0f}px;top:{oy + y * k:.0f}px;width:{w * k:.0f}px;height:{h * k:.0f}px"

    anim = Anim()
    anim.show("#s1-live", 0.1, length, y=0)
    anim.show("#s1-still", length + 0.1, 13.0, y=0)
    anim.show("#s1-box0", 5.6, 12.9, y=0)
    anim.show("#s1-tag0", 5.7, 12.9)
    anim.show("#s1-box1", 6.6, 12.9, y=0)
    anim.show("#s1-tag1", 6.7, 12.9)
    anim.show("#s1-voice", 8.5, 12.9, y=20)
    anim.show("#s1-veil", 12.9, y=0, dur=0.5)
    anim.show("#s1-q", 14.0, y=24, dur=0.6)
    for i, at in enumerate((15.2, 15.5, 15.8)):
        anim.show(f"#s1-val{i}", at)
    css = f"""    #s1-bg {{ position: absolute; inset: 0; background: {NAVY}; }}
    #s1-frame {{ position: absolute; left: {ox}px; top: {oy}px; width: {vw}px; height: {vh}px; overflow: hidden;
      border-radius: 12px; }}
    #s1-frame video, #s1-frame img {{ position: absolute; left: 0; top: 0; width: {vw}px; height: {vh}px; }}
    .s1-top {{ position: absolute; left: 480px; width: 960px; top: 52px; display: flex; justify-content: center; opacity: 0; }}
    .s1-top span {{ background: {NAVY}; color: #fff; font-size: 28px; font-weight: 700; padding: 12px 24px; border-radius: 10px; }}
    .s1-box {{ position: absolute; border: 5px solid {BLUE}; border-radius: 14px; opacity: 0; }}
    .s1-tag {{ position: absolute; background: {BLUE}; color: #fff; font-size: 30px; font-weight: 700; padding: 10px 20px;
      border-radius: 10px; opacity: 0; white-space: nowrap; }}
    #s1-voice {{ position: absolute; left: 1010px; top: 300px; width: 660px; background: #fff; border: 6px solid {ISSUE};
      border-radius: 18px; padding: 30px 40px; opacity: 0; box-shadow: 0 20px 50px rgba(27,37,55,.25); }}
    #s1-voice .k {{ font-size: 30px; font-weight: 700; color: {MUTED}; }}
    #s1-voice .v {{ font-size: 96px; font-weight: 800; color: {ISSUE}; line-height: 1.15; }}
    #s1-voice .s {{ font-size: 27px; font-weight: 600; }}
    #s1-veil {{ position: absolute; left: 0; top: 0; width: {W}px; height: {CAPTION_TOP}px; background: rgba(27,37,55,.95); opacity: 0; }}
    #s1-q {{ position: absolute; left: 160px; width: 1600px; top: 250px; text-align: center; color: #fff; font-size: 82px;
      font-weight: 800; line-height: 1.3; letter-spacing: -0.02em; opacity: 0; }}
    #s1-values {{ position: absolute; left: 260px; width: 1400px; top: 610px; display: flex; gap: 28px; }}
    .s1-val {{ flex: 1; background: #fff; border-radius: 14px; padding: 22px 30px; border-bottom: 10px solid; opacity: 0; }}
    .s1-val .k {{ font-size: 26px; color: {MUTED}; font-weight: 700; }}
    .s1-val .v {{ font-size: 54px; font-weight: 800; }}"""
    values = [("음성", "50,000원", VOICE, ISSUE), ("화면 문자", "15,000원", SCREEN, NAVY), ("자막", "15,000원", CAPTION, NAVY)]
    cards = "".join(
        f'<div id="s1-val{i}" class="s1-val" style="border-color:{c}"><div class="k">{label}</div>'
        f'<div class="v" style="color:{t}">{v}</div></div>' for i, (label, v, c, t) in enumerate(values))
    sx, sy = q["screen_box"][:2]
    cx, cy, cw = q["subtitle_box"][:3]
    body = f"""    <div id="s1-bg"></div>
    <div id="s1-frame">
      <video id="s1-video" class="clip" data-start="0" data-duration="{length}" data-track-index="1" muted playsinline src="assets/clips/quote.mp4"></video>
      <img id="s1-image" class="clip" data-start="{length}" data-duration="{round(scene['duration'] - length, 3)}" data-track-index="1" src="assets/clips/freeze.png" alt="" />
    </div>
    <div id="s1-live" class="s1-top"><span>원본 음성 재생 · 의도적으로 오류를 넣은 자체 제작 영상</span></div>
    <div id="s1-still" class="s1-top"><span>같은 장면 정지 화면 · 의도적 오류 영상</span></div>
    <div id="s1-box0" class="s1-box" style="{box(q['screen_box'])}"></div>
    <div id="s1-tag0" class="s1-tag" style="left:{ox + sx * k:.0f}px;top:{oy + (sy + q["screen_box"][3]) * k + 16:.0f}px">화면 문자 · 15,000원</div>
    <div id="s1-box1" class="s1-box" style="{box(q['subtitle_box'])}"></div>
    <div id="s1-tag1" class="s1-tag" style="left:{ox + (cx + cw) * k + 24:.0f}px;top:{oy + cy * k + 12:.0f}px">자막 · 15,000원</div>
    <div id="s1-voice" data-hold><div class="k">음성</div><div class="v">50,000원</div><div class="s">화면 문자·자막과 다른 값</div></div>
    <div id="s1-veil" data-layout-allow-occlusion></div>
    <div id="s1-q">같은 영상, 같은 정보가<br />전달되고 있나요?</div>
    <div id="s1-values">{cards}</div>"""
    return scene_page(1, scene["duration"], css, body, anim.text())


def scene2(scene: dict) -> str:
    anim = Anim()
    anim.show("#s2-kicker", 0.2)
    anim.show("#s2-name", 0.45, y=24, dur=0.6)
    tracks = [("음성", "#7796d8", [(0, 190), (214, 250), (488, 452)]),
              ("화면 문자", "#6cae96", [(0, 320), (344, 340), (708, 232)]),
              ("자막", "#a698d3", [(0, 190), (214, 250), (488, 452)])]
    rows, n = [], 0
    for r, (label, color, bars) in enumerate(tracks):
        y = 20 + r * 78
        rows.append(f'<text x="0" y="{y + 33}" fill="#dce4f3" font-size="28" font-weight="700">{label}</text>')
        for x, w in bars:
            rows.append(f'<rect id="s2-b{n}" x="{180 + x}" y="{y}" width="{w}" height="46" rx="10" fill="{color}"/>')
            anim.lines.append(f'      tl.fromTo("#s2-b{n}", {{scaleX: 0, transformOrigin: "left center"}}, '
                              f'{{scaleX: 1, duration: 0.5, ease: "power2.out"}}, {1.1 + n * 0.14:.2f});')
            n += 1
    anim.show("#s2-gap", 3.6, y=0, dur=0.5)
    anim.show("#s2-gaplabel", 3.9, y=0)
    anim.show("#s2-desc", 5.0)
    anim.show("#s2-sub", 6.2)
    anim.show("#s2-head", 6.4, y=0)
    anim.lines.append('      tl.fromTo("#s2-head", {x: 0}, {x: 940, duration: 4.8, ease: "none", immediateRender: false}, 6.4);')
    css = f"""    #s2-bg {{ position: absolute; inset: 0; background: {NAVY}; }}
    .s2-line {{ position: absolute; left: 0; width: {W}px; text-align: center; color: #fff; opacity: 0; }}
    #s2-kicker {{ top: 96px; font-size: 28px; font-weight: 700; letter-spacing: .3em; color: #a9bbe8; }}
    #s2-name {{ top: 142px; font-size: 128px; font-weight: 800; letter-spacing: -.03em; }}
    #s2-art {{ position: absolute; left: 380px; top: 360px; width: 1160px; height: 330px; }}
    #s2-gap, #s2-gaplabel, #s2-head {{ opacity: 0; }}
    #s2-desc {{ top: 730px; font-size: 48px; font-weight: 700; }}
    #s2-sub {{ top: 820px; font-size: 32px; color: #dce4f3; font-weight: 500; }}"""
    body = f"""    <div id="s2-bg"></div>
    <div id="s2-kicker" class="s2-line">VIDEO TEUM</div>
    <div id="s2-name" class="s2-line">영상의 틈</div>
    <svg id="s2-art" viewBox="0 0 1160 330" aria-label="음성, 화면 문자, 자막 세 트랙의 틈을 표현한 개념 그래픽">
      {''.join(rows)}
      <rect id="s2-head" x="180" y="4" width="5" height="234" rx="2" fill="#ffffff"/>
      <rect id="s2-gap" x="372" y="6" width="298" height="230" rx="16" fill="none" stroke="#fff" stroke-width="4" stroke-dasharray="12 10"/>
      <text id="s2-gaplabel" x="521" y="286" fill="#fff" font-size="30" font-weight="700" text-anchor="middle">정보의 틈</text>
    </svg>
    <div id="s2-desc" class="s2-line">공공 영상 정보 접근성 검수 보조 도구</div>
    <div id="s2-sub" class="s2-line">정보 전달의 차이를 발견하다</div>"""
    return scene_page(2, scene["duration"], css, body, anim.text())


def icon(kind: str, color: str) -> str:
    return (f'<svg class="icon" width="52" height="52" viewBox="0 0 52 52"><circle cx="26" cy="26" r="26" fill="{color}"/>'
            f'<path d="{ICON_PATHS[kind]}" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round"/></svg>')


def scene7(scene: dict) -> str:
    rows = results_table()
    end_at = scene["endcard_at"]
    anim = Anim()
    anim.show("#s7-title", 0.2)
    for i in range(3):
        anim.show(f"#s7-card{i}", 0.7 + i * 0.5, y=18)
    anim.show("#s7-fp", 5.4)
    anim.show("#s7-table", 7.6, y=18, dur=0.5)
    anim.show("#s7-foot", 13.4)
    anim.show("#s7-end", end_at, y=0, dur=0.5)
    anim.show("#s7-slogan", end_at + 0.5, y=24, dur=0.6)
    anim.show("#s7-brand", end_at + 2.9)
    anim.show("#s7-credit", end_at + 1.2)
    for sel in ("#s7-title", "#s7-cards", "#s7-fp", "#s7-table", "#s7-foot", "#s7-head"):
        anim.lines.append(f'      tl.to("{sel}", {{opacity: 0, duration: 0.1}}, {end_at + 0.5:.3f});')
    cards = [("#276b54", "check", "2곳", "후보로 표시", "수강료 불일치 · 장소의 음성 미전달"),
             ("#a33335", "cross", "2곳", "미탐", "자막과 화면의 조건어 반전 각 1곳"),
             ("#54617a", "dash", "1곳", "점검 범위 밖", "화면에서만 시간 정보가 빠짐")]
    card_html = "".join(
        f'<div id="s7-card{i}" class="card" style="border-color:{c}"><div class="top">{icon(kind, c)}'
        f'<b style="color:{c}">{count}</b><span class="what">{what}</span></div>'
        f'<div class="why">{why}</div></div>' for i, (c, kind, count, what, why) in enumerate(cards))
    table = "".join(
        f'<tr><td>{r["video"]}</td><td class="mid">{r["srt"]}</td><td class="mid"><b>{r["count"]}건</b></td>'
        f'<td>{r["note"]}</td></tr>' for r in rows)
    css = header_css(7) + f"""
    #s7-title {{ position: absolute; left: 110px; top: 86px; font-size: 40px; font-weight: 800; opacity: 0; }}
    #s7-cards {{ position: absolute; left: 110px; top: 154px; width: 1700px; display: flex; gap: 28px; }}
    #s7-cards .card {{ flex: 1; background: #fff; border-radius: 14px; border-top: 10px solid; padding: 18px 26px 20px; opacity: 0; }}
    #s7-cards .top {{ display: flex; align-items: center; gap: 16px; }}
    #s7-cards b {{ font-size: 72px; line-height: 1.1; }}
    #s7-cards .what {{ font-size: 32px; font-weight: 700; }}
    #s7-cards .why {{ font-size: 24px; color: {MUTED}; font-weight: 600; margin-top: 6px; }}
    #s7-fp {{ position: absolute; left: 110px; top: 378px; width: 1700px; background: #fbf0d4; color: #5b3b05; border-radius: 10px;
      font-size: 26px; font-weight: 700; padding: 14px 24px; opacity: 0; }}
    #s7-table {{ position: absolute; left: 110px; top: 464px; width: 1700px; background: #fff; border-radius: 14px;
      padding: 8px 24px 12px; opacity: 0; }}
    #s7-table table {{ width: 100%; border-collapse: collapse; font-size: 26px; }}
    #s7-table th, #s7-table td {{ text-align: left; padding: 9px 14px; border-bottom: 2px solid {LINE}; line-height: 1.3; }}
    #s7-table th {{ color: {MUTED}; font-size: 22px; }}
    #s7-table .mid {{ text-align: center; }}
    #s7-foot {{ position: absolute; left: 110px; top: 894px; width: 1700px; font-size: 24px; color: {MUTED}; font-weight: 600; opacity: 0; }}
    #s7-end {{ position: absolute; left: 0; top: 0; width: {W}px; height: {H}px; background: {NAVY}; opacity: 0; }}
    .s7-endline {{ position: absolute; left: 0; width: {W}px; text-align: center; color: #fff; opacity: 0; }}
    #s7-slogan {{ top: 300px; font-size: 88px; font-weight: 800; letter-spacing: -.02em; }}
    #s7-brand {{ top: 470px; }}
    #s7-brand .n {{ font-size: 56px; font-weight: 800; }}
    #s7-brand .d {{ font-size: 30px; color: #dce4f3; margin-top: 12px; }}
    #s7-credit {{ top: 760px; font-size: 24px; color: #b8c4dc; line-height: 1.9; }}"""
    body = f"""    <div id="s7-bg"></div>
{header(7, scene["title"])}
    <div id="s7-title">의도적으로 넣은 오류 5곳의 분석 결과</div>
    <div id="s7-cards">{card_html}</div>
    <div id="s7-fp">정상본에서도 오탐이 나왔습니다. 장소 관련 후보는 정상본에도 있어, 이 실행만으로 탐지와 오탐을 가리기 어렵습니다.</div>
    <div id="s7-table" data-hold><table><thead><tr><th>영상 조건</th><th class="mid">외부 자막</th><th class="mid">검수 후보</th><th>관찰 결과</th></tr></thead><tbody>{table}</tbody></table></div>
    <div id="s7-foot">자체 제작 영상 2종을 입력 조건 6가지로 분석 · Apple Silicon Mac, CPU, 음성 인식 모델 small · 일반적인 탐지 정확도를 뜻하지 않습니다</div>
    <div id="s7-end" data-layout-allow-occlusion></div>
    <div id="s7-slogan" class="s7-endline">같은 영상에서, 같은 정보를.</div>
    <div id="s7-brand" class="s7-endline"><div class="n">영상의 틈</div><div class="d">공공 영상 정보 접근성 검수 보조 도구</div></div>
    <div id="s7-credit" class="s7-endline">앱 화면은 v0.2.3 실제 녹화 · 영상 속 기관·사업·행사는 가상 · 내레이션은 MeloTTS 합성 음성<br />음악: “Easy Lemon” Kevin MacLeod (incompetech.com) · CC BY 4.0</div>"""
    return scene_page(7, scene["duration"], css, body, anim.text())


def captions_page(cues: list[dict]) -> str:
    items = "\n".join(
        f'    <div id="cap{n:02d}" class="cap clip" data-start="{c["start"]}" data-duration="{c["end"] - c["start"]:.3f}" '
        f'data-track-index="1" data-layout-allow-caption-zone><span>{html.escape(c["text"])}</span></div>'
        for n, c in enumerate(cues))
    return f"""<template>
  <style>
{FONTFACE}
    [data-composition-id="captions"] {{ position: absolute; inset: 0; font-family: "Pretendard", sans-serif; word-break: keep-all; }}
    .cap {{ position: absolute; left: 0; top: {CAPTION_TOP}px; width: {W}px; height: {H - CAPTION_TOP}px;
      display: flex; align-items: center; justify-content: center; }}
    .cap span {{ color: #fff; font-size: 40px; font-weight: 600; white-space: nowrap; }}
  </style>
  <div id="root" data-composition-id="captions" data-width="{W}" data-height="{H}">
{items}
  </div>
  <script>
    (function () {{
      const tl = gsap.timeline({{ paused: true }});
      tl.set({{}}, {{}}, {TOTAL});
      window.__timelines = window.__timelines || {{}};
      window.__timelines["captions"] = tl;
    }})();
  </script>
</template>
"""


def index_page(with_captions: bool) -> str:
    hosts = "\n".join(
        f'      <div id="s{s["id"]}" data-composition-id="s{s["id"]}" data-composition-src="compositions/s{s["id"]}.html" '
        f'data-start="{STARTS[s["id"]]}" data-duration="{s["duration"]}" data-track-index="1" data-width="{W}" '
        f'data-height="{H}" style="z-index:1"></div>' for s in STORY["scenes"])
    captions = (f'      <div id="captions" data-composition-id="captions" data-composition-src="compositions/captions.html" '
                f'data-start="0" data-duration="{TOTAL}" data-track-index="3" data-track-kind="captions" '
                f'data-width="{W}" data-height="{H}" style="z-index:5"></div>') if with_captions else ""
    band_end = STARTS[7] + STORY["scenes"][6]["endcard_at"] + 0.5
    return f"""<!doctype html>
<html lang="ko">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <script src="assets/vendor/gsap.min.js"></script>
    <style>
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: {NAVY}; }}
      #band {{ position: absolute; left: 0; top: {CAPTION_TOP}px; width: {W}px; height: {H - CAPTION_TOP}px;
        background: #141c2b; border-top: 2px solid #34415c; z-index: 4; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{TOTAL}" data-width="{W}" data-height="{H}">
      <div id="band" class="clip" data-start="0" data-duration="{band_end}" data-track-index="2"></div>
{hosts}
{captions}
    </div>
    <script>
      window.__timelines = window.__timelines || {{}};
      const tl = gsap.timeline({{ paused: true }});
      tl.set({{}}, {{}}, {TOTAL});
      window.__timelines["main"] = tl;
    </script>
  </body>
</html>
"""


def thumb_page() -> str:
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="UTF-8" /><meta name="viewport" content="width={W}, height={H}" />
<script src="assets/vendor/gsap.min.js"></script>
<style>
{FONTFACE}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: {NAVY}; }}
#root {{ position: relative; width: {W}px; height: {H}px; font-family: "Pretendard", sans-serif; color: #fff; word-break: keep-all; }}
#brand {{ position: absolute; left: 110px; top: 92px; font-size: 52px; font-weight: 800; }}
#brand small {{ font-size: 30px; font-weight: 600; color: #a9bbe8; margin-left: 22px; }}
#head {{ position: absolute; left: 110px; top: 230px; font-size: 108px; font-weight: 800; line-height: 1.24; letter-spacing: -.03em; }}
#shot {{ position: absolute; left: 110px; top: 610px; width: 620px; height: 360px; border-radius: 20px; overflow: hidden; background: #f6f3ec; }}
#shot img {{ position: absolute; left: -110px; top: -215px; width: {W}px; height: {H}px; }}
.v {{ position: absolute; top: 610px; height: 360px; width: 520px; background: #fff; border-radius: 20px; padding: 56px 48px; color: {NAVY}; }}
.v .k {{ font-size: 40px; font-weight: 700; color: {MUTED}; }}
.v .n {{ font-size: 88px; font-weight: 800; margin-top: 30px; }}
.v .s {{ font-size: 30px; font-weight: 700; margin-top: 14px; }}
#voice {{ left: 756px; border: 12px solid {ISSUE}; padding-top: 44px; }}
#neq {{ left: 1300px; width: 510px; }}
</style></head>
<body><div id="root" data-composition-id="main" data-start="0" data-duration="1" data-width="{W}" data-height="{H}">
  <div id="brand">영상의 틈<small>공공 영상 정보 접근성 검수 보조 도구</small></div>
  <div id="head">같은 영상, 같은 정보가<br />전달되고 있나요?</div>
  <div id="shot"><img src="assets/clips/freeze.png" alt="" /></div>
  <div id="voice" class="v"><div class="k">음성</div><div class="n" style="color:{ISSUE}">50,000원</div><div class="s">화면과 다른 값</div></div>
  <div id="neq" class="v"><div class="k">화면 · 자막</div><div class="n">15,000원</div><div class="s">의도적 오류 시연 영상</div></div>
</div>
<script>window.__timelines = {{}}; const tl = gsap.timeline({{ paused: true }}); tl.set({{}}, {{}}, 1); window.__timelines["main"] = tl;</script>
</body></html>
"""


def project(path: Path, name: str, index: str) -> None:
    (path / "compositions").mkdir(parents=True, exist_ok=True)
    (path / "assets").mkdir(exist_ok=True)
    shutil.copytree(REPO / "assets" / "fonts", path / "assets" / "fonts", dirs_exist_ok=True)
    shutil.copytree(REPO / "assets" / "vendor", path / "assets" / "vendor", dirs_exist_ok=True)
    (path / "index.html").write_text(index)
    (path / "hyperframes.json").write_text(json.dumps({
        "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
        "paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
        "media": {"autoProxy": True},
    }, indent=2) + "\n")
    (path / "meta.json").write_text(json.dumps({"id": name, "name": name}, indent=2) + "\n")


def main() -> None:
    results_table()  # 수치가 분석 결과와 어긋나면 여기서 멈춘다
    if BUILD.exists():
        shutil.rmtree(BUILD)
    cues = caption_cues()
    project(BUILD / "captioned", "demo_captioned", index_page(True))
    rates = cut_clips(BUILD / "captioned" / "assets")
    pages = {}
    for scene in STORY["scenes"]:
        sid = scene["id"]
        builder = {1: scene1, 2: scene2, 7: scene7}.get(sid)
        pages[f"s{sid}.html"] = builder(scene) if builder else app_scene(scene, rates)
    pages["captions.html"] = captions_page(cues)
    for name, text in pages.items():
        (BUILD / "captioned" / "compositions" / name).write_text(text)
    project(BUILD / "clean", "demo_clean", index_page(False))
    shutil.copytree(BUILD / "captioned" / "compositions", BUILD / "clean" / "compositions", dirs_exist_ok=True)
    (BUILD / "clean" / "compositions" / "captions.html").unlink()
    shutil.copytree(BUILD / "captioned" / "assets" / "clips", BUILD / "clean" / "assets" / "clips")
    project(BUILD / "thumb", "demo_thumb", thumb_page())
    (BUILD / "thumb" / "assets" / "clips").mkdir(exist_ok=True)
    shutil.copy(BUILD / "captioned" / "assets" / "clips" / "freeze.png", BUILD / "thumb" / "assets" / "clips")

    mix_audio(BUILD / "audio_mix.wav")
    (BUILD / "cues.json").write_text(json.dumps(cues, ensure_ascii=False, indent=2))
    (BUILD / "timeline.json").write_text(json.dumps(
        {"total": TOTAL, "starts": STARTS, "voices": voice_times(), "rates": rates}, indent=2))
    write_srt(cues, FINAL / "video-teum-demo.srt")
    print(f"total {TOTAL}s, cues {len(cues)}, rates", {k: round(v, 2) for k, v in rates.items()})


if __name__ == "__main__":
    main()
