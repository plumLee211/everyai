# 평가 도구

정확도는 사람이 정한 정답과 비교해서 잰다. 영상과 정답 파일은 `input/`(git 제외)에 둔다.
아래 명령은 저장소 루트에서 `.venv`를 활성화하고, `pip install -e .`가 되어 있어야 한다
(아니면 앞에 `PYTHONPATH=src`를 붙인다).

## 1. 정답 자막 만들기

```bash
python -m tests.eval.draft 영상.mp4 input/results/이름/draft.srt   # large-v3 초안(처음엔 약 3GB 내려받음)
cp input/results/이름/draft.srt input/results/이름/reference.srt
```

`reference.srt`를 영상을 들으며 고친다. **고치기 전의 초안은 정답이 아니다.**

- 들리는 말을 그대로 적는다. 숫자·날짜·고유명사는 특히 확인한다.
- 화면에만 보이는 글자는 넣지 않는다.
- 알아들을 수 없는 구간은 적지 말고 따로 기록한다.

## 2. 틀린 자막과 정답 지적 목록 만들기 (M1)

```bash
python -m tests.eval.inject input/results/이름/reference.srt input/results/이름/m1 \
  --video 영상.mp4 --type "정책 안내" --values 2 --drops 2 --swaps 1 --seed 1
```

만들어진 `.srt`를 자막 파일로 넣어 앱에서 분석한 뒤 채점한다. 실수를 넣지 않은 `reference.srt`로도
분석해, 맞는 자막을 틀렸다고 하는 수를 함께 본다.

```bash
python -m tests.eval.score input/results/이름/m1 <앱 데이터 폴더>
```

채점은 같은 영상의 **가장 최근** 분석 1건을 쓴다. seed마다 분석하고 바로 채점한다.

## 3. 화면 글자 미탐률

화면에 나온 글자를 사람이 `screen.json`에 적는다(보인 시각을 0.1초 단위까지).

```json
{"screen_texts": [{"start_s": 1.0, "end_s": 2.5, "text": "신청 기간 3월 15일"}]}
```

```bash
BARRIERFREE_OCR_DIR=input/results/이름/ocr python -m barrierfree     # 분석하면 OCR 결과 SRT가 남는다
python -m tests.eval.screen_recall input/results/이름/screen.json input/results/이름/ocr/<파일>.srt
```

## 4. 한 번에 측정하기 (GUI 없이)

`input/`에 영상과 같은 이름의 정답 자막(`영상.mp4`, `영상.srt`)을 둔다.

```bash
python -m tests.eval.stt_eval            # 모델별 CER·숫자 재현율·시간비, 받아쓰기 저장
python -m tests.eval.m1_eval             # 저장한 받아쓰기로 M1 거짓 경보·탐지율
```

- 영상 이름은 저장소에 넣지 않는다. `input/eval/videos.json`에 적는다.

  ```json
  {"holdout": ["검증용 영상 이름"], "ocr_default": ["개발용 영상 이름"], "repeat_pairs": ["small:개발용 영상 이름"]}
  ```

  `holdout`은 꼭 있어야 한다. 없거나 비어 있거나, 적은 이름의 영상이 하나라도 `input/`에 없으면 `dev`와
  `holdout`을 고를 때 멈춘다(검증용이 개발용에 섞이지 않게 한다). `ocr_default`와 `repeat_pairs`는 `--videos`, `--pair`의 기본값이다.
- 기본 대상은 개발용(`--set dev`)이다. 검증용 영상(`videos.json`의 `holdout`)은 개선을 끝낸 뒤
  `--set holdout`으로 한 번 확인한다. 미리 보고 조정하면 검증이 아니게 된다.
- 결과는 `input/results/`에 남는다. 받아쓰기를 다시 만들려면 `results/stt/<모델>/`을 지운다.
- `m1_eval`의 `oracle`은 정답 자막을 받아쓰기로 쓴 것이다. 규칙 문제와 음성 인식 문제를 가른다.

### 원인 확인과 전후 비교 도구

| 명령(`python -m tests.eval.…`) | 하는 일 | 모델 실행 |
|---|---|---|
| `m1_causes` | 서로 다른 실수의 결과, 놓친 원인 분류 | 없음 |
| `stt_checks overlap` / `repeat` | 정답과 받아쓰기의 시간 대조 / 반복 실행 | `repeat`만 |
| `omission vad` / `words` / `variants` | 누락 신호와 원인 후보 비교 | `words`, `variants` |
| `ocr_dump capture` / `report` | 병합 전 OCR 관측 저장 / 저장한 관측으로 병합 재실행과 검수량 계산 | `capture`만 |

- 병합 규칙을 고칠 때는 `ocr_dump report`를 전후로 실행해 비교한다. `report`는 `results/ocr_report.json`을
  **덮어쓴다.** `--passes`로 일부만 계산하면 나머지 행은 파일에서 빠진다. 비교할 이전 결과는 따로 둔다.
- `ocr_dump capture`는 있는 관측 파일을 덮어쓰지 않는다. `report`는 관측을 만든 영상과 파일이 다르면 멈춘다.
- `stt_checks`와 `omission`의 결과 파일(`stt_*.json`, `omission_*.json`)도 실행할 때마다 **덮어쓴다.**
  `--pair`, `--models`를 일부만 주면 이전 행이 빠진다. 모델을 돌린 결과를 비교하려면 먼저 복사해 둔다.
- `omission`의 확인된 누락 구간과 확인용 문구는 `input/eval/omissions.json`에 둔다(문구는 영상 내용이라
  저장소에 넣지 않는다). 형식은 `omission.py` 머리말에 있다.
- 재현한 결함은 `tests/test_known_defects.py`에 있다. 고쳐서 `xfail`이 통과하면 전체 테스트가 실패하므로
  그 사례의 표시를 지운다.

## 한계

- 실수를 넣어 만든 정답은 실제 편집 실수의 분포와 다르다. 형식이 다른 영상의 실제 사례로 보완한다.
- M2(화면 정보)의 정답 지적은 이 도구로 만들 수 없어 사람이 직접 적는다(`score.py`의 JSON 형식).
