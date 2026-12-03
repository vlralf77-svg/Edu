"""FFmpeg 찾기·자동 설치 (Windows WinError 2 대응)."""
import io
import zipfile

import httpx
import pytest

from agent import tools


def test_find_tool_prefers_project_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "LOCAL_DIR", tmp_path)
    tools.find_tool.cache_clear()
    exe = tmp_path / ("ffmpeg.exe" if tools.IS_WIN else "ffmpeg")
    exe.write_text("x")
    assert tools.find_tool("ffmpeg") == str(exe)
    tools.find_tool.cache_clear()


def test_missing_tool_gives_korean_guidance(monkeypatch):
    monkeypatch.setattr(tools, "find_tool", lambda name: None)
    monkeypatch.setattr(tools, "IS_WIN", False)
    with pytest.raises(tools.ToolMissing, match="찾을 수 없습니다"):
        tools.tool("ffmpeg")


def test_windows_auto_installs_when_missing(tmp_path, monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ffmpeg-8.0-essentials_build/bin/ffmpeg.exe", b"FF")
        z.writestr("ffmpeg-8.0-essentials_build/bin/ffprobe.exe", b"FP")
        z.writestr("ffmpeg-8.0-essentials_build/doc/readme.txt", b"doc")
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=buf.getvalue())))
    monkeypatch.setattr(tools, "LOCAL_DIR", tmp_path)
    out = tools.install_ffmpeg(http=http)
    assert sorted(p.name for p in out.iterdir()) == ["ffmpeg.exe", "ffprobe.exe"]
    assert (tmp_path / "ffprobe.exe").read_bytes() == b"FP"
    tools.find_tool.cache_clear()


def test_describe_error_names_missing_program():
    import subprocess
    from agent.production.producer import describe_error
    try:
        subprocess.run(["no-such-program-xyz", "-v"])
    except FileNotFoundError as e:
        msg = describe_error(e)
    assert "no-such-program-xyz" in msg and "외부 프로그램" in msg and "버전" in msg


def test_decode_output_korean_windows():
    from agent.tools import decode_output
    ko = "작업 이름: \\TrendShortsAgent\n상태: 준비"
    assert decode_output(ko.encode("cp949")) == ko          # 한국어 Windows 명령 출력
    assert decode_output(ko.encode("utf-8")) == ko
    assert decode_output(ko.encode("utf-16")) == ko
    assert decode_output(None) == "" and decode_output(b"") == ""


def test_schedule_status_never_crashes(monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from agent import scheduler
    monkeypatch.setattr(scheduler, "IS_WINDOWS", True)
    # schtasks 가 CP949 로 출력 → 예전엔 stdout 이 None 이 되어 .strip() 에서 오류
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="작업 이름: TrendShortsAgent".encode("cp949"), stderr=None))
    assert "TrendShortsAgent" in scheduler.schedule_status()

    def boom(*a, **k):
        raise ValueError("이상한 오류")
    monkeypatch.setattr(subprocess, "run", boom)
    assert scheduler.schedule_status() is None
