"""라이브러리의 원격 측정 끄기. 앱은 영상·결과뿐 아니라 사용 환경 정보도 밖으로 보내지 않게 한다.

다른 테스트가 이미 라이브러리를 불러왔을 수 있어, 항상 새 프로세스에서 확인한다.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def _run(code: str, **env_changes: str) -> str:
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    env["PYTHONPATH"] = str(SRC)
    env.update(env_changes)
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


READ_ENV = "import os, barrierfree; print(os.environ.get('ORT_DISABLE_TELEMETRY'))"


def test_app_package_turns_off_onnxruntime_telemetry() -> None:
    assert _run(READ_ENV) == "1"


def test_value_set_outside_the_app_does_not_turn_telemetry_back_on() -> None:
    assert _run(READ_ENV, ORT_DISABLE_TELEMETRY="0") == "1"


@pytest.mark.skipif(sys.platform != "darwin", reason="파일이 생기는 위치를 macOS에서만 확인했다")
def test_loading_onnxruntime_after_the_app_writes_no_telemetry_files(tmp_path: Path) -> None:
    _run("import barrierfree, onnxruntime", HOME=str(tmp_path))
    written = [p.name for p in tmp_path.rglob("*") if p.is_file() and ".onnxruntime" in p.parts]
    assert written == []
