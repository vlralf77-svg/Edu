"""🤖 완전 자동 모드: 매일 수집 → 자동 승인 → 자동 제작 → 자동 업로드."""
import json

import httpx
import pytest

from agent.context import RunContext, today
from agent.models import Production, Script, Topic, session_scope
from agent.pipeline import auto_publish
from agent.scheduler import daily_job

from .conftest import NOW, FakeLLM


def test_daily_job_runs_each_profile(settings):
    settings.schedule.profiles = ["general", "kids", "soccer"]
    names = []
    assert daily_job(settings, run_fn=lambda d, settings: names.append(d)) is not None
    d = today(settings)
    assert names == [d, f"{d}-kids", f"{d}-soccer"]


def test_daily_job_one_profile_failure_does_not_block_others(settings, monkeypatch):
    settings.schedule.profiles = ["general", "kids"]
    settings.schedule.retry_count = 0
    sent, names = [], []
    monkeypatch.setattr("agent.scheduler.notify", lambda t, e=True: sent.append(t))

    def run(d, settings):
        names.append(d)
        if "kids" not in d:
            raise RuntimeError("503")
    assert daily_job(settings, run_fn=run) is not None
    assert len(names) == 2 and sent and "general" in sent[0]


def _produced(settings, run_date, n, preview_idx=(), tmp=None):
    ids = []
    with RunContext(run_date, settings) as ctx:
        for i in range(n):
            t = Topic(run_id=ctx.run.id, key=f"k{i}", title=f"t{i}")
            ctx.session.add(t)
            ctx.session.flush()
            s = Script(topic_id=t.id, json={}, approval_status="produced")
            ctx.session.add(s)
            ctx.session.flush()
            d = tmp / f"p{i}"
            d.mkdir()
            (d / "final.mp4").write_bytes(b"x")
            (d / "meta.json").write_text(json.dumps({"title": f"영상{i}", "preview_only": i in preview_idx}),
                                         encoding="utf-8")
            p = Production(script_id=s.id, status="produced", video_path=str(d / "final.mp4"))
            ctx.session.add(p)
            ctx.session.flush()
            ids.append(p.id)
        ctx.session.commit()
    return ids


def test_auto_publish_skips_preview_and_respects_limit(settings, tmp_path, monkeypatch):
    settings.publish.max_uploads_per_day = 2
    ids = _produced(settings, "2026-12-03", 4, preview_idx=(1,), tmp=tmp_path)
    calls = []
    monkeypatch.setattr("agent.publish.youtube_upload.upload",
                        lambda v, m, privacy, interactive=True: calls.append((v, privacy, interactive)) or f"YT{len(calls)}")
    res = auto_publish(settings, ["2026-12-03"])
    assert [r.get("youtube") for r in res if r.get("youtube")] == ["https://youtu.be/YT1", "https://youtu.be/YT2"]
    assert any("미리보기" in (r.get("skipped") or "") for r in res)
    assert any("하루 업로드" in (r.get("skipped") or "") for r in res)
    assert all(c[1] == "private" and c[2] is False for c in calls)      # 무인 실행: 브라우저 안 띄움
    s = session_scope(settings.db_url)
    assert s.get(Production, ids[0]).status == "uploaded" and s.get(Production, ids[1]).status == "produced"


def test_auto_publish_stops_when_login_needed(settings, tmp_path, monkeypatch):
    from agent.publish.youtube_upload import NeedsLogin
    _produced(settings, "2026-12-03", 2, tmp=tmp_path)
    calls = []

    def up(*a, **k):
        calls.append(1)
        raise NeedsLogin("연결 끊김")
    monkeypatch.setattr("agent.publish.youtube_upload.upload", up)
    res = auto_publish(settings, ["2026-12-03"])
    assert len(calls) == 1 and "연결 끊김" in res[0]["error"]


def test_credentials_non_interactive_never_opens_browser(monkeypatch, tmp_path):
    from agent.publish import youtube_upload as yu
    try:
        import google_auth_oauthlib  # noqa: F401
    except ImportError:
        pytest.skip("google 패키지 없음")
    secret = tmp_path / "secret.json"
    secret.write_text('{"installed": {"client_id": "x", "client_secret": "y", "auth_uri": "a", "token_uri": "b"}}')
    monkeypatch.setattr(yu, "client_secret_path", lambda: secret)
    monkeypatch.setattr(yu, "token_path", lambda: tmp_path / "none.json")
    with pytest.raises(yu.NeedsLogin):
        yu._credentials(interactive=False)


@pytest.mark.slow
def test_full_auto_end_to_end(settings, yt_transport, monkeypatch):
    """수집 → 자동 승인(리스크 없는 상위 1개) → 자동 제작 → 자동 업로드."""
    from agent.collectors.youtube import QuotaManager, YouTubeClient, collect
    from agent.pipeline import run_daily
    settings.review.require_approval = False
    settings.review.auto_produce_top_n = 1
    settings.publish.auto_upload = True
    settings.production.tts_provider = "dummy"
    settings.production.visual_sources = []
    monkeypatch.setattr("agent.context.RunContext.llm", FakeLLM())

    def fake_collect(ctx, force=False, client=None):
        return collect(ctx, YouTubeClient("k", QuotaManager(10000, .8), http=httpx.Client(transport=yt_transport)),
                       now=NOW)
    monkeypatch.setattr("agent.pipeline.step_collect", fake_collect)
    uploaded = []
    monkeypatch.setattr("agent.publish.youtube_upload.upload",
                        lambda v, m, privacy, interactive=True: uploaded.append(str(v)) or "AUTO1")
    run_daily("2026-11-25", settings=settings)
    s = session_scope(settings.db_url)
    prods = s.query(Production).all()
    assert len(prods) == 1 and prods[0].status == "uploaded" and prods[0].youtube_id == "AUTO1"
    assert uploaded and uploaded[0].endswith("final.mp4")


def test_run_daily_auto_flag_one_shot(settings, monkeypatch):
    """🚀 업로드까지 한 번에: 이번 실행만 자동 승인·제작·비공개 업로드 (저장된 설정은 그대로)."""
    from typer.testing import CliRunner

    from agent.__main__ import app
    settings.publish.privacy = "public"
    seen = {}

    def fake_run(run, force, settings=None):
        seen.update(approval=settings.review.require_approval, up=settings.publish.auto_upload,
                    privacy=settings.publish.privacy, run=run)
        return "2026-12-30-japan"
    monkeypatch.setattr("agent.__main__.get_settings", lambda: settings.model_copy(deep=True))
    monkeypatch.setattr("agent.pipeline.run_daily", fake_run)
    monkeypatch.setattr("agent.pipeline.next_batch", lambda s, profile="": f"2026-12-30-{profile}")
    res = CliRunner().invoke(app, ["run-daily", "--japan", "--auto"])
    assert res.exit_code == 0, res.output
    assert seen == {"approval": False, "up": True, "privacy": "private", "run": "2026-12-30-japan"}
    assert "만든 영상이 없습니다" in res.output                   # 자동 승인된 대본이 없을 때 안내
    assert settings.review.require_approval and not settings.publish.auto_upload   # 원래 설정은 그대로
    res = CliRunner().invoke(app, ["run-daily", "--japan"])
    assert seen["approval"] is True and seen["up"] is False                       # 스위치 끄면 예전처럼 검토 대기
