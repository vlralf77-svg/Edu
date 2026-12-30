"""CLI 진입점: python -m agent <command>"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Optional

import typer

from .config import PROJECT_ROOT, get_settings
from .logging_setup import setup_logging

app = typer.Typer(add_completion=False, help="트렌드 숏폼 자동 제작 AI 에이전트")
log = logging.getLogger("agent")

RunOpt = typer.Option(None, "--run", help="실행 날짜 YYYY-MM-DD (기본: 오늘)")
ForceOpt = typer.Option(False, "--force", help="이미 완료된 단계도 다시 실행")


@app.callback()
def _main(verbose: bool = typer.Option(False, "-v", "--verbose")):
    setup_logging("DEBUG" if verbose else "INFO")


def _ctx(run: Optional[str]):
    from .context import RunContext
    return RunContext(run)


@app.command("run-daily")
def run_daily(run: Optional[str] = RunOpt, force: bool = ForceOpt,
              new: bool = typer.Option(False, "--new", help="같은 날 새로 한 번 더 (새 트렌드 수집, 앞에서 쓴 영상 제외)"),
              kids: bool = typer.Option(False, "--kids", help="🧒 어린이용 (어린이에게 맞는 영상만 수집·대본)"),
              soccer: bool = typer.Option(False, "--soccer", help="⚽ 축구 (축구 관련 영상만 수집·대본)"),
              japan: bool = typer.Option(False, "--japan", help="🇯🇵 일본 (일본 인기 영상 수집 → 일본어 대본·자막·음성)"),
              auto: bool = typer.Option(False, "--auto", help="🚀 한 번에: 자동 승인 → 제작 → YouTube 비공개 업로드까지")):
    """1~6단계 전체 (수집→클러스터→조사→대본→팩트체크→후보 리스트). 제작은 승인 대기.
    --auto: 이번 한 번만 사람 검토 없이 상위 N개 자동 승인 → 제작 → 비공개 업로드 (설정은 바꾸지 않음)."""
    from .pipeline import next_batch, run_daily as _run
    st = get_settings()
    if new or kids or soccer or japan:
        run = next_batch(st, profile="kids" if kids else "soccer" if soccer else "japan" if japan
                         else "general")
        typer.echo(f"새 실행: {run}")
    if auto:
        st.review.require_approval = False
        st.publish.auto_upload = True
        st.publish.privacy = "private"
        typer.echo(f"🚀 한 번에 모드: 상위 {st.review.auto_produce_top_n}개 자동 승인 → 제작 → 비공개 업로드 "
                   f"(하루 최대 {st.publish.max_uploads_per_day}개)")
    d = _run(run, force, settings=st)
    summary = st.data_dir / "runs" / d / "summary.txt"
    if summary.exists():
        typer.echo("\n" + summary.read_text(encoding="utf-8"))
    typer.echo(f"\n후보 목록: data/runs/{d}/shortlist.md")
    if auto:
        _echo_run_results(st, d)


def _echo_run_results(st, run_date: str) -> None:
    """🚀 한 번에 모드 결과: 이번 실행에서 만든 영상·업로드 링크."""
    from .models import Production, Run, Script, Topic, session_scope
    ses = session_scope(st.db_url)
    rows = (ses.query(Production, Script).join(Script, Production.script_id == Script.id)
            .join(Topic, Script.topic_id == Topic.id).join(Run, Topic.run_id == Run.id)
            .filter(Run.date == run_date).order_by(Production.id).all())
    if not rows:
        typer.echo("\n⚠️ 만든 영상이 없습니다 — 자동 승인된 대본이 없었습니다 (리스크 표시가 붙은 대본은 자동 승인하지 않음). "
                   "✅ 후보 검토에서 직접 승인해 주세요.")
    for prod, script in rows:
        t = (script.json or {}).get("title", "")
        if prod.youtube_id:
            typer.echo(f"📤 비공개 업로드: {t} https://youtu.be/{prod.youtube_id} — YouTube Studio 에서 확인 후 공개하세요")
        elif prod.status == "produced":
            typer.echo(f"🎬 제작됨 (업로드 안 됨 — 위 로그의 이유 확인): {t}")
        else:
            typer.echo(f"⚠️ 제작 실패: {t} — {prod.error or prod.status}")
    ses.close()


@app.command()
def quiz(theme: str = typer.Option("animals", help="animals | dinosaurs | vehicles | sea | fruits"),
         count: int = typer.Option(10, help="문제 수 (3~10)"),
         folder: Optional[Path] = typer.Option(None, help="내 이미지 폴더 ('정답이름.png', 권리 보유 이미지만)")):
    """🧩 어린이 그림자 퀴즈 영상 (그림자 → 3·2·1 → 정답 공개)"""
    from .models import Production, session_scope
    from .quiz import make_quiz
    pid = make_quiz(theme, count, folder)
    p = session_scope(get_settings().db_url).get(Production, pid)
    typer.echo(f"{p.status}: {p.video_path or p.error}")


@app.command("from-excel")
def from_excel(path: Path = typer.Argument(..., help="엑셀(.xlsx) 또는 CSV 파일"),
               review: bool = typer.Option(False, "--review", help="바로 만들지 않고 전부 검토 대기로")):
    """📊 엑셀로 만들기: 한 줄 = 영상 하나 (대본 그대로 / 링크만 있으면 기사로 새로 씀), '바로 제작'=Y 는 바로 영상까지"""
    from .excel_import import import_excel, summary_text
    from .pipeline import produce as _p
    res = import_excel(path, produce=not review)
    typer.echo(summary_text(res))
    for sid in res["produce"]:
        p = _p(sid)
        typer.echo(f"제작 {p.status}: {p.video_path or p.error}")
    if not res["produce"]:
        typer.echo("\n✅ 후보 검토에서 확인·승인 후 제작하세요.")


@app.command("classic")
def classic(kind: str = typer.Argument("art", help="art(명화) | film(고전 영화)"),
            work: str = typer.Option("", "--work", help="작품 키 (비우면 추천: 아직 안 만든 작품)"),
            lang: str = typer.Option("ja", "--lang", help="ja(일본어) | ko(한국어)"),
            review: bool = typer.Option(False, "--review", help="바로 만들지 않고 검토 대기로"),
            hook: bool = typer.Option(None, "--hook/--no-hook", help="⚡ 결과 먼저 쇼츠 (비우면 설정값)"),
            loop: bool = typer.Option(False, "--loop", help="🔁 반복 루프 쇼츠 (20~30초 · 질문 하나 · 답은 끝 2초)"),
            ab: bool = typer.Option(False, "--ab", help="🆚 같은 작품으로 기본(약 56초) + 🔁 루프(25초) 두 버전")):
    """🎨 명화 · 🎬 고전 영화 하이라이트 (퍼블릭 도메인 작품 + 위키백과 해설)"""
    from .classics import make_classic
    from .pipeline import produce as _p
    versions = [dict(hook=False, loop=False), dict(loop=True)] if ab else [dict(hook=hook, loop=loop)]
    for opts in versions:
        res = make_classic(kind, work, lang, produce_now=not review, **opts)
        work = res.get("key", work)       # 🆚 두 번째 버전도 같은 작품으로
        fmt = {"loop": "🔁 루프", "hook": "⚡ 결과 먼저", "standard": "📺 기본"}.get(res.get("format", ""), "")
        typer.echo(f"{fmt} {res['work']} → 대본: {res['title']} ({res.get('title_ko', '')}) · {res['seconds']:.0f}초")
        if res.get("question"):
            typer.echo(f"   화면 질문: {res['question']}")
        if res.get("note"):
            typer.echo(f"⚠️ 저작권 참고: {res['note']}")
        if res["approved"]:
            p = _p(res["script_id"])
            typer.echo(f"제작 {p.status}: {p.video_path or p.error}")
        else:
            typer.echo("✅ 후보 검토에서 확인·승인 후 제작하세요." + (f" (⚠️ {', '.join(res['flags'])})" if res["flags"] else ""))


@app.command("anime-plan")
def anime_plan(work: str = typer.Argument(..., help="작품 이름 (예: 巨人の星)"),
               lang: str = typer.Option("ja", "--lang", help="ja | ko"),
               n: int = typer.Option(18, "--n", help="편 수 (5~25)")):
    """📺 애니 잡학 시리즈 기획표 만들기 (위키백과 사실 기반)"""
    from .anime import KIND_KO, plan_series
    s = plan_series(work, lang, n)
    typer.echo(f"{s['work_ja']} ({s.get('work_ko', '')}) — {len(s['episodes'])}편 기획표 (이름: {s['slug']})")
    for e in s["episodes"]:
        typer.echo(f"{e['idx']:2d}. [{KIND_KO.get(e['kind'], e['kind'])}] {e['title']} — {e.get('hook_ko', '')}"
                   + (" ⚠️결말" if e.get("spoiler") else ""))


@app.command("anime-make")
def anime_make(slug: str = typer.Argument(..., help="기획표 이름 (anime-plan 결과)"),
               ep: list[int] = typer.Option([], "--ep", help="만들 편 번호 (여러 번 가능)"),
               nxt: bool = typer.Option(False, "--next", help="아직 안 만든 다음 편 1개"),
               review: bool = typer.Option(False, "--review", help="바로 만들지 않고 검토 대기로")):
    """📺 애니 잡학 쇼츠 만들기 (⚡ 결과 먼저 · 🎞 올린 인용 클립이 있으면 넣음)"""
    from .anime import make_episode, next_episode
    from .config import get_settings
    from .pipeline import produce as _p
    eps = list(ep)
    if nxt:
        n_ = next_episode(get_settings(), slug)
        if n_ is None:
            typer.echo("모든 편을 이미 만들었어요")
            raise typer.Exit()
        eps.append(n_)
    if not eps:
        raise typer.BadParameter("--ep 번호 또는 --next 를 주세요")
    for i in eps:
        res = make_episode(slug, i, produce_now=not review)
        typer.echo(f"{i}편 → {res['title']} ({res.get('title_ko', '')}) · {res['seconds']:.0f}초"
                   + (f" · 🎞 인용 {res['quotes']}개" if res["quotes"] else ""))
        if res["approved"]:
            p = _p(res["script_id"])
            typer.echo(f"  제작 {p.status}: {p.video_path or p.error}")
        else:
            typer.echo("  ✅ 후보 검토에서 확인·승인 후 제작하세요.")


@app.command("football-scan")
def football_scan(refresh: bool = typer.Option(False, "--refresh", help="저장된 결과 무시하고 다시 찾기")):
    """⚽ 일본 경기마다 실제 사진·영상(Wikimedia Commons 자유 라이선스)이 몇 개 있는지 찾기"""
    from .config import get_settings
    from .football import scan
    rows = scan(get_settings(), refresh=refresh)
    for r in rows:
        mark = "✅" if r["ok"] else "❌"
        typer.echo(f"{mark} {r['key']:9s} 사진 {r['photos']:2d} · 영상 {r['videos']} {r['ko']}"
                   + (" (만듦)" if r["made"] else "") + (f" ⚠️ {r['error']}" if r["error"] else ""))
    typer.echo(f"만들 수 있는 경기: {sum(r['ok'] for r in rows)} / {len(rows)}")


@app.command("football")
def football(match: str = typer.Option("", "--match", help="경기 키 (비우면 자동: 사진·영상 있는 안 만든 경기)"),
             lang: str = typer.Option("", "--lang", help="ja | ko (비우면 설정값)"),
             review: bool = typer.Option(False, "--review", help="바로 만들지 않고 검토 대기로")):
    """⚽ 일본 축구 명경기 복기 쇼츠 (실제 사진·영상이 있는 경기만)"""
    from .football import make_match
    from .pipeline import produce as _p
    res = make_match(match, lang, produce_now=not review)
    typer.echo(f"{res['match']} → 대본: {res['title']} ({res.get('title_ko', '')}) · {res['seconds']:.0f}초 · "
               f"실제 영상 {res['videos']}장면 · 사진 {res['photos']}장면")
    if res["approved"]:
        p = _p(res["script_id"])
        typer.echo(f"제작 {p.status}: {p.video_path or p.error}")
    else:
        typer.echo("✅ 후보 검토에서 확인·승인 후 제작하세요.")


@app.command("classic-films")
def classic_films(new: bool = typer.Option(False, "--new", help="🔄 다른 영화로 목록 바꾸기")):
    """🎬 지금 고전 영화 목록 보기 (--new: 다른 영화로 바꾸기)"""
    from .classics import FILMS, film_list, label, made_works, shuffle_film_list
    from .config import get_settings
    s = get_settings()
    keys = shuffle_film_list(s) if new else film_list(s)
    made = made_works(s, "film")
    for k in keys:
        typer.echo(f"{k:20s} {label('film', k)}{' ✅ 만듦' if k in made else ''}")
    typer.echo(f"(목록 {len(keys)}편 · 전체 {len(FILMS)}편)")


@app.command("excel-template")
def excel_template(path: Path = typer.Argument(Path("data/엑셀양식_숏폼.xlsx"))):
    """📊 엑셀 양식 파일 만들기"""
    from .excel_import import write_template
    typer.echo(f"양식: {write_template(path)}")


@app.command("from-url")
def from_url(urls: list[str] = typer.Argument(..., help="뉴스 기사 주소 (최대 5개)"),
             profile: str = typer.Option("general", "--profile", help="general | kids | soccer | japan")):
    """📰 기사 링크로 영상 대본 만들기 (기사 사실 추출 → 대본 → 팩트체크 → 검토 후보)"""
    from .pipeline import run_from_urls
    d = run_from_urls(urls, profile)
    summary = get_settings().data_dir / "runs" / d / "summary.txt"
    if summary.exists():
        typer.echo("\n" + summary.read_text(encoding="utf-8"))
    typer.echo(f"\n✅ 후보 검토에서 승인 후 제작하세요 (실행: {d})")


@app.command()
def collect(run: Optional[str] = RunOpt, force: bool = ForceOpt):
    """YouTube 트렌드 영상 수집 → videos.json"""
    from .pipeline import step_collect
    with _ctx(run) as ctx:
        vids = step_collect(ctx, force)
        typer.echo(f"{len(vids)}개 영상 → {ctx.run_dir / 'videos.json'}")


@app.command()
def cluster(run: Optional[str] = RunOpt, force: bool = ForceOpt):
    """주제 클러스터링 → topics.json"""
    from .pipeline import step_cluster
    with _ctx(run) as ctx:
        topics = step_cluster(ctx, force)
        typer.echo(f"{len(topics)}개 주제 → {ctx.run_dir / 'topics.json'}")


@app.command()
def research(run: Optional[str] = RunOpt, force: bool = ForceOpt):
    """상위 주제 웹 조사 → research/{topic_id}.json"""
    from .pipeline import step_research
    with _ctx(run) as ctx:
        step_research(ctx, force)
        typer.echo(f"조사 결과 → {ctx.run_dir / 'research'}")


@app.command()
def write(run: Optional[str] = RunOpt, force: bool = ForceOpt):
    """대본 작성 + 팩트체크 + shortlist.md"""
    from .pipeline import step_shortlist, step_write
    with _ctx(run) as ctx:
        step_write(ctx, force)
        path, _ = step_shortlist(ctx)
        typer.echo(f"후보 리스트 → {path}")


@app.command()
def review(port: int = 8501):
    """Streamlit 검토 화면 실행"""
    app_path = Path(__file__).parent / "review" / "app.py"
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(app_path), "--server.port", str(port)],
                   cwd=PROJECT_ROOT)


@app.command()
def candidates(run: Optional[str] = RunOpt):
    """후보 목록 (터미널)"""
    from .context import today
    from .models import session_scope
    from .review.actions import candidates as _c
    st = get_settings()
    s = session_scope(st.db_url)
    for t, sc in _c(s, run or today(st)):
        typer.echo(f"[{sc.id:>4}] {sc.approval_status:<14} {t.score:6.1f}  {sc.est_seconds:4.0f}s  "
                   f"{','.join(sc.risk_flags or []) or '-':<20} {t.title}")


@app.command()
def decide(script_id: int, decision: str = typer.Argument(..., help="approve | reject | hold"), note: str = ""):
    """터미널에서 승인/반려/보류"""
    from .models import session_scope
    from .review.actions import decide as _d
    s = session_scope(get_settings().db_url)
    sc = _d(s, script_id, decision, note)
    typer.echo(f"script {script_id} → {sc.approval_status}")


@app.command()
def produce(script_id: Optional[int] = typer.Option(None, "--script-id"),
            approved: bool = typer.Option(False, "--approved", help="승인된 대본 전부 제작"),
            force: bool = ForceOpt):
    """승인된 대본으로 영상 제작"""
    from .pipeline import produce as _p, produce_approved
    if approved:
        res = produce_approved()
    elif script_id is not None:
        res = [_p(script_id, force=force)]
    else:
        raise typer.BadParameter("--script-id 또는 --approved 를 지정하세요")
    for p in res:
        typer.echo(f"production {p.id}: {p.status} {p.video_path or p.error or ''}")


@app.command()
def publish(production_id: int = typer.Option(..., "--production-id"), privacy: Optional[str] = None):
    """(선택) YouTube 비공개 업로드"""
    from .models import Production, session_scope
    from .publish.youtube_upload import upload
    st = get_settings()
    s = session_scope(st.db_url)
    prod = s.get(Production, production_id)
    if not prod or prod.status != "produced":
        raise typer.Exit(f"production {production_id} 은 업로드 가능한 상태가 아닙니다")
    vid = Path(prod.video_path)
    meta_file = vid.parent / "meta.json"
    if meta_file.exists() and json.loads(meta_file.read_text(encoding="utf-8")).get("preview_only"):
        raise typer.Exit("이 영상은 저작권 미확인 기사 사진이 들어간 '미리보기' 영상이라 업로드할 수 없습니다. "
                         "설정에서 기사 사진 사용을 '공공누리만' 으로 바꾸고 다시 제작하세요.")
    yt_id = upload(vid, vid.parent / "meta.json", privacy or st.publish.privacy)
    prod.youtube_id, prod.status = yt_id, "uploaded"
    s.commit()
    typer.echo(f"업로드 완료 (비공개): https://youtu.be/{yt_id}")
    typer.echo(f"YouTube Studio 에서 확인: https://studio.youtube.com/video/{yt_id}/edit")


@app.command("youtube-login")
def youtube_login():
    """YouTube 업로드용 구글 계정 연결 (처음 한 번, 브라우저 로그인)"""
    from .publish.youtube_upload import login
    typer.echo(f"연결 완료 — 업로드 채널: {login()}")


@app.command()
def schedule():
    """APScheduler 로 매일 settings.schedule.run_at 에 실행 (포그라운드)"""
    from .scheduler import start_scheduler
    start_scheduler()


@app.command("daily-job")
def daily_job(if_due: bool = typer.Option(False, "--if-due", help="예정 시각이 지났고 아직 안 돌았을 때만 (로그인 시 보충 실행용)")):
    """예약 작업용: 락 + 하루 1회 보장 후 run-daily"""
    from .scheduler import daily_job as _j
    d = _j(if_due=if_due)
    typer.echo(f"실행: {d}" if d else "건너뜀 (이미 실행됨/실행 중/실패 — 로그 확인)")


@app.command("app")
def control_panel(port: int = 8501, open_browser: bool = typer.Option(True, "--open/--no-open")):
    """통합 제어판 (프로그램 화면) 실행 — 준비되면 브라우저 창을 자동으로 엽니다"""
    from .ui.launcher import launch
    raise typer.Exit(launch(port, open_browser))


@app.command("schedule-install")
def schedule_install():
    """이 PC 의 예약 작업(Windows 작업 스케줄러 / crontab)에 매일 자동 실행 등록"""
    from .scheduler import install_schedule
    typer.echo(install_schedule())


@app.command("schedule-uninstall")
def schedule_uninstall():
    """자동 실행 해제"""
    from .scheduler import uninstall_schedule
    typer.echo(uninstall_schedule())


@app.command("fix-audio")
def fix_audio(check: bool = typer.Option(False, "--check", help="검사만 (고치지 않음)")):
    """🔧 만든 영상의 '소리 끊김'(오디오 구멍) 검사·고치기 — 화면은 그대로, 소리만 다시 붙임"""
    from .config import get_settings
    from .production.repair import fix_all
    res = fix_all(get_settings(), fix=not check)
    bad = [r for r in res if r["status"] != "정상"]
    for r in res:
        typer.echo(f"#{r['id']} [{r['status']}] {r['title']}" + (f" (구멍 {r['hole']}초)" if r.get("hole") else "")
                   + (" · 📤 이미 올린 영상 → 고친 파일로 다시 올리세요" if r.get("uploaded") and r["status"] == "고침" else ""))
    typer.echo(f"\n검사 {len(res)}편 · 문제 {len(bad)}편")


@app.command("setup-ffmpeg")
def setup_ffmpeg(force: bool = typer.Option(False, "--force")):
    """FFmpeg 가 없으면 내려받아 tools/ffmpeg 에 설치 (Windows)"""
    from .tools import find_tool, install_ffmpeg
    if find_tool("ffmpeg") and find_tool("ffprobe") and not force:
        typer.echo(f"FFmpeg 이미 있음: {find_tool('ffmpeg')}")
        return
    install_ffmpeg()
    typer.echo(f"설치 완료: {find_tool('ffmpeg')}")


@app.command("llm-test")
def llm_test():
    """AI(Gemini) 연결 테스트 — 모델마다 짧은 질문 1번, 되는 모델을 기본으로 저장"""
    from .config import save_local_settings
    from .llm_gemini import probe_models
    res = probe_models(get_settings())
    for r in res:
        typer.echo(f"{'OK ' if r['ok'] else 'X  '} {r['model']:<32} {r['status']} {r['message']}")
    good = [r["model"] for r in res if r["ok"]]
    if good:
        save_local_settings({"llm": {"gemini_model": good[0]}})
        typer.echo(f"\n→ '{good[0]}' 를 기본 모델로 저장했습니다.")


@app.command()
def doctor():
    """이 PC 에서 돌릴 준비가 됐는지 점검"""
    from .doctor import ready, run_checks
    checks = run_checks(get_settings())
    for c in checks:
        icon = "OK " if c.ok else ("X  " if c.required else "-  ")
        typer.echo(f"[{icon}] {c.name}: {c.detail}" + (f"\n       → {c.fix}" if not c.ok and c.fix else ""))
    typer.echo("\n준비 완료" if ready(checks) else "\n필수 항목이 아직 준비되지 않았습니다")


@app.command("crontab")
def crontab():
    """cron 등록용 한 줄 출력"""
    from .scheduler import crontab_line
    typer.echo(crontab_line(get_settings(), PROJECT_ROOT))


@app.command("bgm-samples")
def bgm_samples(seconds: float = 30, out: Path = typer.Option(Path("data/bgm_samples"))):
    """mood 8종 샘플 BGM WAV 생성"""
    from .production.bgm.generator import generate_bgm
    from .production.bgm.mood import MOODS
    st = get_settings()
    for i, mood in enumerate(MOODS):
        p, m = generate_bgm(mood, seconds, 1000 + i, out / mood, st.resolve(st.bgm.soundfont),
                            fade_in=st.bgm.fade_in_sec, fade_out=st.bgm.fade_out_sec)
        typer.echo(f"{mood:<10} {m['bpm']}bpm {m['key']:<9} {m['progression']:<14} → {p}")


@app.command()
def sample(tts: str = typer.Option("dummy", help="dummy | elevenlabs | google"),
           visuals: str = typer.Option("none", help="none(카드만) | all(설정의 visual_sources) | 쉼표로 소스 지정"),
           style: str = typer.Option("", help="classic | dynamic(요즘 숏츠) | cartoon(만화)")):
    """API 키 없이 샘플 대본 1개로 전체 제작 파이프라인 시연 (Phase 5 확인용)"""
    from .context import RunContext
    from .models import Script, Topic
    from .pipeline import produce as _p
    st = get_settings().model_copy(deep=True)
    st.production.tts_provider = tts
    if style:
        st.production.style = style
    if visuals != "all":
        st.production.visual_sources = [] if visuals == "none" else visuals.split(",")
    script = json.loads((Path(__file__).parent / "samples" / "sample_script.json").read_text(encoding="utf-8"))
    from .writing.script_writer import normalize_script
    script = normalize_script(script, script["topic_id"], st.script.chars_per_second, set(script["sources"]))
    with RunContext("0000-sample", st) as ctx:
        topic = Topic(run_id=ctx.run.id, key=f"sample-{len(ctx.run.topics) + 1}", title=script["title"], score=0)
        ctx.session.add(topic)
        ctx.session.flush()
        row = Script(topic_id=topic.id, json=script, char_count=script["char_count"],
                     est_seconds=script["estimated_seconds"], approval_status="approved")
        ctx.session.add(row)
        ctx.session.commit()
        sid = row.id
    prod = _p(sid, settings=st)
    typer.echo(f"{prod.status}: {prod.video_path or prod.error}")


if __name__ == "__main__":
    app()
