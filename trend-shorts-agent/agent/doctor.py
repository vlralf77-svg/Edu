"""환경 점검: 이 PC 에서 에이전트를 돌릴 준비가 됐는지 항목별로 확인하고 해결 방법을 알려준다."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

from .config import Settings
from .tools import find_tool


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    required: bool = True


def _ffmpeg_has_filters() -> bool:
    try:
        from .tools import find_tool
        out = subprocess.run([find_tool("ffmpeg") or "ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                             timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return " ass " in out and " zoompan " in out and " loudnorm " in out


def run_checks(settings: Settings) -> list[Check]:
    win, mac = sys.platform.startswith("win"), sys.platform == "darwin"
    ff_fix = ("🩺 점검 화면의 [FFmpeg 자동 설치] 버튼을 누르세요" if win
              else "brew install ffmpeg" if mac else "sudo apt install ffmpeg")
    from . import __version__
    checks = [
        Check("프로그램 버전", True, __version__),
        Check("Python 3.11 이상", sys.version_info >= (3, 11), sys.version.split()[0]),
        Check("FFmpeg (영상 합성)", bool(find_tool("ffmpeg")), find_tool("ffmpeg") or "없음", ff_fix),
        Check("FFprobe (결과 검증)", bool(find_tool("ffprobe")), find_tool("ffprobe") or "없음", ff_fix),
    ]
    if find_tool("ffmpeg"):
        checks.append(Check("FFmpeg 자막·효과 필터", _ffmpeg_has_filters(), "ass / zoompan / loudnorm",
                            "자막 기능이 포함된 전체 빌드가 필요합니다 (" + ff_fix + ")"))
    try:
        from .production.fonts import find_font
        path, _ = find_font(settings.production.font_path)
        checks.append(Check("한글 폰트", True, str(path)))
    except RuntimeError as e:
        checks.append(Check("한글 폰트", False, str(e), "assets/fonts 폴더에 Pretendard 또는 Noto Sans KR 폰트 파일을 넣으세요"))
    from .production.bgm.generator import fluidsynth_available
    sf = fluidsynth_available(settings.resolve(settings.bgm.soundfont))
    checks.append(Check("배경음악 고급 음원(fluidsynth)", sf is not None,
                        f"사용: {sf}" if sf else "없음 → 내장 신시사이저로 생성 (동작에는 문제 없음)",
                        "선택 사항: fluidsynth 와 FluidR3_GM.sf2 를 설치하면 악기 소리가 더 자연스러워집니다", required=False))

    def key(name: str, label: str, url: str, required: bool = True):
        v = os.environ.get(name, "")
        checks.append(Check(label, bool(v), "설정됨" if v else "없음", f"설정 탭에 입력 ({url})", required))

    if settings.llm.provider == "gemini":
        key("GEMINI_API_KEY", "Gemini API 키 (분석·대본, 무료)", "aistudio.google.com/apikey")
    elif settings.llm.provider == "groq":
        key("GROQ_API_KEY", "Groq API 키 (분석·대본, 무료)", "console.groq.com/keys")
    elif settings.llm.provider == "openrouter":
        key("OPENROUTER_API_KEY", "OpenRouter API 키 (분석·대본, 무료 모델)", "openrouter.ai/keys")
    else:
        key("ANTHROPIC_API_KEY", "Claude API 키 (분석·대본, 유료)", "console.anthropic.com")
    key("YOUTUBE_API_KEY", "YouTube Data API 키 (트렌드 수집)", "console.cloud.google.com")
    # 실사 영상 클립: Pixabay 또는 Pexels 중 하나만 있으면 됨 (Pexels 는 신규 키 발급이 중단된 상태일 수 있음)
    has_stock = bool(os.environ.get("PIXABAY_API_KEY") or os.environ.get("PEXELS_API_KEY"))
    checks.append(Check("실사 영상 키 (Pixabay 또는 Pexels 중 하나)", has_stock,
                        "설정됨" if has_stock else "없음",
                        "설정 탭에 Pixabay 키 입력 (무료: pixabay.com 가입 → pixabay.com/api/docs 페이지에 키 표시)"))
    key("PIXABAY_API_KEY", "Pixabay 키", "pixabay.com/api/docs", required=False)
    key("NAVER_CLIENT_ID", "네이버 뉴스 검색 키 (원문 기사 링크·본문)", "developers.naver.com/apps", required=False)
    key("PEXELS_API_KEY", "Pexels 키", "pexels.com/api", required=False)
    tts = settings.production.tts_provider
    if tts == "elevenlabs":
        key("ELEVENLABS_API_KEY", "ElevenLabs 키 (음성)", "elevenlabs.io")
        checks.append(Check("ElevenLabs 보이스 ID", bool(settings.production.voice_id),
                            settings.production.voice_id or "비어 있음 → 첫 제작 때 계정 목소리 자동 선택",
                            "원하는 목소리가 있으면 설정 탭 > ElevenLabs 보이스 ID", required=False))
    elif tts == "edge":
        checks.append(Check("음성(TTS)", True, "Microsoft Edge 음성 (무료·키 불필요, 비공식 — 상업적 이용 조건 불명확)",
                            required=False))
    elif tts == "dummy":
        checks.append(Check("음성(TTS)", False, "테스트용 dummy (실제 목소리 아님)", "설정 탭에서 음성 서비스를 선택하세요"))
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        (settings.data_dir / ".write_test").write_text("ok")
        (settings.data_dir / ".write_test").unlink()
        checks.append(Check("데이터 폴더 쓰기", True, str(settings.data_dir)))
    except OSError as e:
        checks.append(Check("데이터 폴더 쓰기", False, str(e)))
    return checks


def ready(checks: list[Check]) -> bool:
    return all(c.ok for c in checks if c.required)
