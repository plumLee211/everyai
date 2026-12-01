import os

# onnxruntime(말소리 탐지에 쓴다)에는 사용 환경 정보를 보내는 원격 측정 기능이 있다.
# 라이브러리를 불러오기 전에 정해야 하므로 어떤 하위 모듈보다 먼저 끈다.
# 앱의 설명과 맞아야 해서 밖에서 정한 값도 덮어쓴다.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

# pyproject.toml의 version과 같아야 한다(테스트가 확인한다). 분석마다 저장한다.
__version__ = "0.2.1"
