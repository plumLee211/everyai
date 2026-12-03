# Video Teum 제품 시연 영상(제출용)

7개 장면(문제 제기 → 제품 소개 → 등록·분석 → 검수 → 개선 지원 → 입력 조건 → 실증 결과), 159.3초, 1920x1080 30fps.
앱 화면은 릴리스 v0.2.3(커밋 `e6494a2`)을 실제로 실행해 녹화했다. `demo-video/` 밖에는 파일을 쓰지 않는다.

## 산출물 (`out/final/`, git 제외)

| 파일 | 내용 |
|---|---|
| `video-teum-demo.mp4` | 자막을 화면에 입힌 영상 |
| `video-teum-demo_nocaption.mp4` | 하단 자막이 없는 영상(SRT와 함께 사용) |
| `video-teum-demo.srt` | 자막 34개 |
| `thumbnail.png` | 1920x1080 |

## 다시 만들기

`demo-video/` 폴더에서 실행한다. `<everyai>`는 앱 저장소 루트(`..`)다. `demo-video/README.md`의 준비(`.venv`, `node_modules`)와 예시 영상 렌더링이 먼저다.

```bash
.venv/bin/python product_demo/scripts/tts_demo.py   # 내레이션 합성(캐시가 있으면 재사용)
product_demo/scripts/render_demo.sh                 # 빌드 → 렌더링 → 오디오 결합 → 썸네일
python3 product_demo/scripts/verify_demo.py         # 규격·음량·SRT·화면 수치와 근거 대조
<everyai>/.venv/bin/python -I product_demo/scripts/verify_media.py --models <모델 폴더>  # 발음·자막 OCR
```

`render_demo.sh`는 `out/recordings/`의 녹화를 쓴다. 녹화가 없으면 아래를 먼저 한다.

### 앱 화면 다시 녹화하기

macOS 전용이다. 녹화하는 동안 Mac을 쓰지 않고 방해 금지 모드를 켠다. 터미널에 화면 기록 권한이 필요하다.

1. 릴리스 코드를 푼다: `mkdir -p product_demo/out/app_src && git -C <everyai> archive v0.2.3 src | tar -x -C product_demo/out/app_src`
2. `/Users/Shared/videoteum-demo/`에 `A_digital_edu_{error,normal}.mp4`, `A_digital_edu_error.srt`, `B_culture_event_music.mp4`를 둔다.
3. 분석 모델은 `/Users/Shared/videoteum-qa/models`에서 읽는다(`record_app.py`의 `MODELS`).
4. `product_demo/scripts/record_all.sh` → `python3 product_demo/scripts/sync.py`

저장 위치 `/Users/Shared/videoteum-demo/export/`에 CSV가 남는다. 다시 녹화하기 전에 지운다(검증이 2개를 기대한다).

`verify_demo.py`는 새 녹화의 분석 결과를 `data/evidence/`와 후보 id만 빼고 대조한다. 다르게 나오면 FAIL이며, 이때는
`out/recordings/{a,b,c}/{issues,notices}.json`을 `data/evidence/{a-e-s,a-n-o,b-m}.*.json`으로 복사하고 화면 문구(`storyboard.json`, `claims.json`)를 새 결과에 맞춘다.

## 어디를 고치나

| 파일 | 내용 |
|---|---|
| `data/narration.json` | 내레이션 원문(`text`), 읽기형(`tts`), 자막 나눔(`cues`) |
| `data/storyboard.json` | 장면 길이, 녹화 구간, 확대·강조, 안내 문구 |
| `data/evidence/` | 입력 조건 6가지의 분석 결과(후보·안내) |
| `data/claims.json` | 화면의 결과 문구와 근거 연결 |
| `scripts/build_demo.py` | 화면 구성(HyperFrames HTML), 자막, 오디오 믹스 |

장면 안에 음성이 다 들어가지 않거나 안내 문구 구간이 겹치면 빌드가 멈춘다.

## 영상에서 편집한 것

- 파일 열기·저장 시스템 창은 정해 둔 경로를 돌려주는 방식으로 생략했다. 영상에 표기했다.
- 분석 대기 구간은 잘라 내거나 배속했다. 영상에 표기했다.
- 내레이션 길이에 맞추려고 다른 녹화 구간도 재생 속도를 바꿨다(약 0.6~1.5배, 표기하지 않음). 실제 값은 `build/timeline.json`.
- 장면 4·5는 녹화 순서(재생 → 대조 보기 → 확정)와 달리 대조 보기를 재생보다 먼저 보여 준다. 영상에 표기했다.
- 음악본의 자막 영역 확인 창(`영상에 자막 없음` 선택)은 생략했다. 영상에 표기했다.
- 커서 이동, 클릭, 대조 보기와 상세 패널의 스크롤은 스크립트가 실행했다. 대상은 앱의 실제 위젯이다.
- 확대, 강조 외곽선, 클릭 표시, 장면 위 안내 문구는 편집에서 더했다.
- 장면 2의 트랙 그림과 장면 3의 처리 과정 그림은 설명 그래픽이며 앱 화면이 아니다.
- 장면 1은 오류 삽입 영상의 원본 음성과 화면이다. 5초 인용 뒤에는 정지 화면 위에 설명을 올렸다.
- 발음을 위해 읽기형 문장의 쉼표와 `PC → 피씨`를 조정했다. 자막과 SRT는 원문이다.

## 실증 수치를 읽는 법

- 자체 제작 영상 2종을 입력 조건 6가지로 분석한 결과다. 독립 영상 6편이 아니며 탐지 정확도를 뜻하지 않는다.
- 의도한 오류 5곳 중 후보 2, 미탐 2, 점검 범위 밖 1.
- 정상본에서도 오탐이 나왔고, 장소 관련 후보는 정상본에도 있어 탐지와 오탐을 가리기 어렵다.
- 이번에 새로 녹화하며 분석한 것은 3개 조건(오류본+SRT, 정상본 SRT 없음, 음악본)이다. 나머지 3개 조건은 2026-12-02에 같은 커밋(`e6494a2`), CPU, `small` 모델로 분석해 둔 결과를 쓴다(원본: `<everyai>/.journey-qa/runs/20261202-intro/`, git 제외).

## 확인하지 못한 것

- 사람이 처음부터 끝까지 듣고 확인하지 않았다. 발음은 받아쓰기(faster-whisper), 음량은 측정값으로만 확인했다.
- MeloTTS 한국어 모델과 `kykim/bert-kor-base`의 라이선스(`../docs/LICENSES.md`).
