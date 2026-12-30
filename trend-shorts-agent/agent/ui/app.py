"""통합 제어판 (내 PC 에서 실행하는 프로그램 화면): `python -m agent app` 또는 바탕화면 아이콘.

서버 없이 이 PC 의 브라우저 창에서 열린다(localhost, 외부에서 접속 불가).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import time as dtime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402
from sqlalchemy import select  # noqa: E402

from agent.config import ENV_FILE, get_settings, read_env, save_env, save_local_settings  # noqa: E402
from agent.context import today  # noqa: E402
from agent.doctor import ready, run_checks  # noqa: E402
from agent.models import Production, Run, Script, Topic, session_scope  # noqa: E402
from agent.review.view import render_review  # noqa: E402
from agent.ui import jobs  # noqa: E402

st.set_page_config(page_title="트렌드 숏폼 에이전트", page_icon="🎬", layout="wide")
settings = get_settings()
session = session_scope(settings.db_url)

PAGES = ["🏠 홈", "✅ 후보 검토", "🎬 만든 영상", "⚙️ 설정", "⏰ 자동 실행", "🩺 점검"]
page = st.sidebar.radio("메뉴", PAGES, label_visibility="collapsed")
st.sidebar.divider()


def open_folder(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def job_panel() -> None:
    job = jobs.last(settings.data_dir)
    if not job:
        return
    running = job.returncode is None
    if running:
        st.info(f"⏳ 실행 중: **{job.label}** ({int(time.time() - job.started)}초 경과) — 창을 닫아도 계속 진행됩니다")
    elif job.returncode == 0:
        st.success(f"✔ 완료: {job.label}")
    elif job.returncode == -999:
        st.caption(f"지난 작업: {job.label}")
    else:
        st.error(f"✖ 실패: {job.label} — 아래 로그를 확인하세요")
    with st.expander("작업 로그", expanded=running or (job.returncode not in (0, -999))):
        st.code(jobs.tail(job.log) or "(아직 출력 없음)", language="log")
    if running:
        if st.button("⏹ 작업 중지"):
            jobs.stop()
        time.sleep(3)
        st.rerun()


def start_job(name: str, args: list[str]) -> None:
    try:
        jobs.start(name, args, settings.data_dir)
        st.rerun()
    except RuntimeError as e:
        st.warning(str(e))


# ================================================================ 홈
if page == PAGES[0]:
    st.title("🎬 트렌드 숏폼 에이전트")
    checks = run_checks(settings)
    if not ready(checks):
        missing = [c.name for c in checks if c.required and not c.ok]
        st.warning("아직 준비가 덜 됐습니다: " + ", ".join(missing) + " → **⚙️ 설정 / 🩺 점검** 메뉴에서 해결하세요")
    d = today(settings)
    from agent.pipeline import today_runs
    runs_today = today_runs(session, d)
    from agent.config import profile_label, profile_of
    general_runs = [r for r in runs_today if profile_of(r.date) == "general"]
    run = general_runs[0] if general_runs else None
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("오늘 날짜", d, help=f"오늘 실행 {len(runs_today)}회" if runs_today else None)
    STATUS_KO = {"started": "진행 중", "collected": "수집 완료", "clustered": "주제 정리 완료", "researched": "조사 완료",
                 "scripted": "대본 작성 완료", "checked": "팩트체크 완료", "pending_review": "검토 대기"}
    c2.metric(f"오늘 분석 ({len(general_runs)}회차)" if len(general_runs) > 1 else "오늘 분석",
              STATUS_KO.get(run.status, run.status) if run else "시작 전")
    pending = session.scalars(select(Script).where(Script.approval_status == "pending_review")).all()
    approved = session.scalars(select(Script).where(Script.approval_status == "approved")).all()
    c3.metric("검토 대기 / 승인", f"{len(pending)} / {len(approved)}")
    c4.metric("오늘 사용 비용" + (" (Gemini 무료)" if settings.llm.provider == "gemini" else ""),
              f"${sum(r.cost_usd or 0 for r in runs_today):.2f}",
              help=f"하루 상한 ${settings.budget.max_daily_cost_usd}")

    st.subheader("할 일")
    from agent.publish.youtube_upload import token_path as _yt_token
    one_shot = st.toggle("🚀 업로드까지 한 번에 (수집 → 대본 → 자동 승인 → 제작 → YouTube **비공개** 업로드)",
                         key="one_shot",
                         help=f"아래 분석 버튼을 누르면 사람 검토 없이 상위 {settings.review.auto_produce_top_n}개를 자동 승인해 "
                              "영상까지 만들고 비공개로 올립니다 (리스크 표시가 붙은 대본은 제외). 설정은 바뀌지 않습니다. "
                              "올라간 영상은 YouTube Studio 에서 확인 후 공개로 바꾸세요")
    if one_shot and not _yt_token().exists():
        st.warning("YouTube 계정이 아직 연결되지 않았습니다 — 영상은 만들어지지만 업로드는 안 됩니다 "
                   "(⚙️ 설정 ▸ 자동 업로드 설정 방법)")
    auto_flag = ["--auto"] if one_shot else []
    b1, b2, b3 = st.columns(3)
    finished = run is not None and run.status == "pending_review" and not run.error
    if finished:
        if b1.button("① 🔄 새로 한 번 더 (새 트렌드 수집)", type="primary", use_container_width=True,
                     help="오늘 앞에서 다룬 영상은 빼고 새로 수집 → 새 주제·대본을 만듭니다"):
            start_job("run-daily", ["run-daily", "--new", *auto_flag])
    elif b1.button("① 오늘 트렌드 분석 " + ("이어서 하기" if run else "시작"), type="primary",
                   use_container_width=True, help="YouTube 인기 영상 수집 → 주제 묶기 → 웹 조사 → 대본 작성 → 팩트체크"):
        start_job("run-daily", ["run-daily", *auto_flag] + (["--run", run.date] if run else []))
    if b2.button("🧒 어린이용 영상 만들기", use_container_width=True,
                 help="동물·과학·공룡·우주 등 어린이에게 좋은 인기 영상만 모아 쉬운 말로 대본을 씁니다 (아동용으로 표시)"):
        start_job("run-daily", ["run-daily", "--kids", *auto_flag])
    cartoon = b2.toggle("🎨 만화 스타일", value=settings.kids.style == "cartoon",
                        help="만화·애니메이션 클립과 일러스트, 만화 필터, 말풍선 자막으로 만듭니다 (어린이용 영상 제작 시 적용)")
    if cartoon != (settings.kids.style == "cartoon"):
        save_local_settings({"kids": {"style": "cartoon" if cartoon else "classic"}})
        st.rerun()
    if b2.button("⚽ 축구 숏츠 만들기", use_container_width=True,
                 help="축구 인기 영상만 모아 결과·기록·이적 소식으로 30~40초 대본 → 상단 제목 띠, 큰 단어 자막(숫자 노란 강조), "
                      "핵심 숫자 카드, 흔들림·'휙' 효과음, 진행 막대 (실제 경기 영상은 저작권 때문에 사용 안 함)"):
        start_job("run-daily", ["run-daily", "--soccer", *auto_flag])
    if b2.button("🇯🇵 일본 숏츠 만들기 (일본어)", use_container_width=True,
                 help="일본 YouTube 인기 영상 수집 → 일본 뉴스로 조사 → 일본어 대본·일본어 자막·일본어 음성(Nanami)으로 제작. "
                      "검토 화면에는 한국어 제목·요약이 함께 나옵니다"):
        start_job("run-daily", ["run-daily", "--japan", *auto_flag])
    st.caption("② 분석이 끝나면 **✅ 후보 검토** 메뉴에서 승인 → ③ 제작")
    if b3.button(f"③ 승인된 영상 {len(approved)}개 제작", use_container_width=True, disabled=not approved):
        start_job("produce", ["produce", "--approved"])
    st.subheader("🧩 어린이 그림자 퀴즈")
    from agent.quiz import THEMES
    qc1, qc2, qc3 = st.columns([2, 2, 2])
    qtheme = qc1.selectbox("주제", list(THEMES), format_func=lambda k: THEMES[k][0])
    qcount = qc2.slider("문제 수", 5, 10, 10)
    if qc3.button("🧩 퀴즈 영상 만들기", type="primary", use_container_width=True,
                  help="그림자(문제) → 3·2·1 → 컬러 사진과 정답 공개. 바로 영상까지 만들어 🎬 만든 영상에 올라갑니다"):
        start_job("quiz", ["quiz", "--theme", qtheme, "--count", str(qcount)])
    with st.expander("🖼️ 내 캐릭터 이미지로 퀴즈 만들기"):
        st.caption("파일 이름이 정답이 됩니다 (예: 01_냥냥이.png → '냥냥이'). 배경이 투명하거나 흰색이면 그림자로, "
                   "아니면 모자이크로 가려집니다. ⚠️ 인기 캐릭터(티니핑·뽀로로·포켓몬 등) 이미지는 저작권·상표가 있어 "
                   "허락 없이 쓰면 영상 삭제·채널 경고를 받을 수 있습니다.")
        ups = st.file_uploader("캐릭터 이미지 (3~10개)", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True)
        own = st.checkbox("직접 만들었거나 사용 허락을 받은 이미지입니다")
        if st.button("내 이미지로 퀴즈 영상 만들기", disabled=not (ups and own and len(ups) >= 3)):
            folder = settings.data_dir / "quiz_uploads" / time.strftime("%Y%m%d-%H%M%S")
            folder.mkdir(parents=True, exist_ok=True)
            for u in ups[:10]:
                (folder / Path(u.name).name).write_bytes(u.getvalue())
            start_job("quiz", ["quiz", "--folder", str(folder), "--count", str(min(len(ups), 10))])

    st.subheader("🎨 명화 · 🎬 고전 영화 하이라이트")
    st.caption("저작권이 끝난(퍼블릭 도메인) 명화·옛날 영화를 위키백과 해설과 함께 하이라이트로 만듭니다. "
               "그림은 장면마다 이야기하는 부분을 확대하고, 영화는 실제 장면을 잘라 씁니다 (원래 소리 대신 해설 + 직접 만든 음악).")
    from agent.classics import ARTWORKS, FILMS, label as clabel
    cl1, cl2 = st.columns(2)
    clang = st.radio("해설 언어", ["ja", "ko"], horizontal=True, key="cl_lang",
                     format_func={"ja": "🇯🇵 일본어", "ko": "🇰🇷 한국어"}.get)
    creview = st.checkbox("렌더 전에 대본·장면 확인하기 (✅ 후보 검토에서 승인 후 제작)", key="cl_review",
                          help="편집 기준의 '렌더 전 승인' 단계. 끄면 바로 영상까지 만듭니다")
    rv = ["--review"] if creview else []
    CL_FORMATS = {
        "loop": "🔁 반복 루프 (20~30초 · 0초에 실제 장면 · 질문 한 줄 · 답은 끝 2초 · 끝이 처음으로 이어짐)",
        "ab": "🆚 A/B 실험: 같은 작품으로 📺 기본(약 56초) + 🔁 루프(25초) 두 편",
        "standard": "📺 기본 (약 56초 해설)",
        "hook": "⚡ 결과 먼저 (25초 · 이모지 화면 · 색 자막 · 댓글 질문)",
    }
    cfmt = st.radio("영상 형식", list(CL_FORMATS), key="cl_format", format_func=CL_FORMATS.get,
                    help="계속 시청 비율 비교: 🆚 A/B 로 두 편을 올리고 YouTube 스튜디오에서 '계속 시청' 비율을 비교하세요. "
                         "25초 루프가 50% 를 넘으면 그 형식으로 가는 게 좋아요")
    rv += {"loop": ["--loop"], "ab": ["--ab"], "standard": ["--no-hook"], "hook": ["--hook"]}[cfmt]
    art = cl1.selectbox("🎨 명화", [""] + list(ARTWORKS), key="cl_art",
                        format_func=lambda k: "🎲 추천 (아직 안 만든 그림)" if not k else clabel("art", k))
    if cl1.button("🎨 명화 하이라이트 만들기", use_container_width=True):
        start_job("classic", ["classic", "art", "--lang", clang, *rv, *(["--work", art] if art else [])])
    from agent.classics import film_list, made_works, shuffle_film_list
    if cl2.button("🔄 다른 영화로 목록 바꾸기", use_container_width=True,
                  help="지금 목록과 이미 만든 영화를 빼고 새 영화 12편으로 바꿉니다"):
        shuffle_film_list(settings)
        st.session_state.pop("cl_film", None)
        st.rerun()
    fl, fmade = film_list(settings), made_works(settings, "film")
    film = cl2.selectbox(f"🎬 고전 영화 (목록 {len(fl)}편 · 전체 {len(FILMS)}편)", [""] + fl, key="cl_film",
                         format_func=lambda k: "🎲 추천 (이 목록에서 아직 안 만든 영화)" if not k else
                         clabel("film", k) + (" ⚠️" if FILMS[k][-1] else "") + (" ✅ 만듦" if k in fmade else ""))
    if film and FILMS[film][-1]:
        cl2.caption(f"⚠️ {FILMS[film][-1]} — 해당 지역 시청자에게 저작권 신고가 들어올 수 있어요")
    if cl2.button("🎬 고전 영화 하이라이트 만들기", use_container_width=True):
        start_job("classic", ["classic", "film", "--lang", clang, *rv, *(["--work", film] if film else [])])

    from agent.classics import ANIME_FILMS
    st.markdown("**🧸 옛날 애니메이션 (저작권이 끝난 작품 · 실제 영상이 나와요)**")
    amade = made_works(settings, "film")
    aleft = [k for k in ANIME_FILMS if k not in amade] or ANIME_FILMS
    old_anime = st.selectbox("🧸 옛날 애니메이션", [""] + ANIME_FILMS, key="cl_anime",
                             format_func=lambda k: "🎲 추천 (아직 안 만든 애니)" if not k else
                             clabel("film", k) + (" ⚠️" if FILMS[k][-1] else "") + (" ✅ 만듦" if k in amade else ""))
    if old_anime and FILMS[old_anime][-1]:
        st.caption(f"⚠️ {FILMS[old_anime][-1]}")
    if st.button("🧸 옛날 애니 하이라이트 만들기", use_container_width=True):
        import random as _rnd
        start_job("classic", ["classic", "film", "--lang", clang, *rv, "--work", old_anime or _rnd.choice(aleft)])

    from agent.classics import JIDAI_FILMS
    st.markdown("**🗡 일본 시대극 (저작권이 끝난 옛 사무라이·에도 영화 · 실제 영상이 나와요)**")
    st.caption("야마나카 사다오·미조구치 겐지·마키노 쇼조 감독의 1928~1941년 작품. 일본에서 저작권이 끝난 영화만 넣었어요 "
               "(구로사와 아키라 등 유명 시대극은 아직 보호 중이라 제외). 처음 만들 때 영화 파일(수백 MB)을 받느라 시간이 걸려요.")
    jleft = [k for k in JIDAI_FILMS if k not in amade] or JIDAI_FILMS
    jidai = st.selectbox("🗡 일본 시대극", [""] + JIDAI_FILMS, key="cl_jidai",
                         format_func=lambda k: "🎲 추천 (아직 안 만든 작품)" if not k else
                         f"{clabel('film', k)} · {FILMS[k][5]}" + (" ✅ 만듦" if k in amade else ""))
    if jidai:
        st.caption(f"ℹ️ {FILMS[jidai][-1]}")
    if st.button("🗡 시대극 하이라이트 만들기", use_container_width=True):
        import random as _rnd
        start_job("classic", ["classic", "film", "--lang", clang, *rv, "--work", jidai or _rnd.choice(jleft)])

    st.subheader("⚽ 일본 축구 명경기 복기")
    st.caption("일본이 뛴 명경기를 골 순서대로 다시 보여 줍니다. Wikimedia Commons 에서 **그 경기에서 찍힌 실제 사진·영상**"
               "(자유 라이선스)을 자동으로 찾아 넣고, 사진·영상이 모자란 경기는 건너뜁니다 — 사진 없는 영상은 만들지 않아요. "
               "영상이 있으면 영상을 먼저 씁니다 (원래 소리 대신 해설 + 직접 만든 음악). 촬영자·라이선스는 화면과 설명란에 자동 표기.")
    from agent.football import all_matches, cached_media, enough, made_matches
    fmade = made_matches(settings)
    FM = all_matches(settings)

    def _fb_count(k):
        md = cached_media(settings, k)
        if md:
            return md, False
        if FM[k].get("auto") or FM[k].get("files") is not None:      # Commons 경기 분류의 파일 수 (대략)
            return {"photos": [None] * int(FM[k].get("files") or 0), "videos": []}, True
        return None, False
    rows, okeys = [], []
    for k, m in sorted(FM.items(), key=lambda x: x[1]["date"], reverse=True):
        md, approx = _fb_count(k)
        ok = bool(md) and enough(md, settings)
        if ok:
            okeys.append(k)
        rows.append({"경기": m["ko"], "날짜": m["date"], "대회": m.get("comp", ""),
                     "사진": (f"약 {len(md['photos'])}" if approx else len(md["photos"])) if md else "?",
                     "영상": len(md["videos"]) if md else "?",
                     "만들 수 있음": ("✅" if ok else "❌") if md else "아직 안 찾음 (또는 접속 실패 → 다시 찾기)",
                     "골 기록": "✅" if m.get("goals") else "", "만듦": "✅" if k in fmade else ""})
    with st.expander(f"경기 목록 ({len(FM)}경기 · 만들 수 있음 {len(okeys)}) · 실제 사진·영상 수"):
        st.dataframe(rows, hide_index=True, use_container_width=True)
        st.caption("Commons 에서 찾은 경기는 사진 수가 대략값이에요 (선발 명단 그림 등이 섞여 있을 수 있음). "
                   "만들 때 실제 사진만 다시 세고, 모자라면 다음 경기로 넘어갑니다.")
    fb1, fb2 = st.columns(2)
    if fb1.button("📷 사진·영상 있는 경기 찾기", use_container_width=True,
                  help="경기마다 Commons 에서 사진·영상 수를 셉니다. 요청 제한을 피하려고 천천히 찾아서 10~20분 걸려요"):
        start_job("football-scan", ["football-scan", "--refresh"])
    fpick = fb2.selectbox("경기", [""] + okeys, key="fb_match",
                          format_func=lambda k: "🎲 자동 (사진·영상 있는 안 만든 경기)" if not k else
                          FM[k]["ko"] + (" ✅ 만듦" if k in fmade else ""))
    freview = st.checkbox("렌더 전에 대본 확인하기", key="fb_review")
    if st.button("⚽ 일본 경기 복기 쇼츠 만들기", use_container_width=True, type="primary"):
        start_job("football", ["football", *(["--match", fpick] if fpick else []),
                               *(["--review"] if freview else [])])
    st.caption("매일 자동으로 1편씩: 아래 🤖 완전 자동 모드의 '매일 만들 분야'에서 ⚽ 일본 경기 복기를 고르세요.")

    st.subheader("📺 애니 잡학 시리즈")
    st.caption("작품 이름을 넣으면 위키백과를 읽고 15~20편 기획표(등장인물·명장면·뒷이야기)를 만든 뒤, "
               "편마다 ⚡ 결과 먼저 쇼츠로 만듭니다. 애니 그림·영상은 쓰지 않고 자막·이모지·숫자 화면으로 만들어요. "
               "🎞 직접 준비한 클립을 올린 편에만 3초 인용으로 들어갑니다.")
    from agent.anime import (KIND_KO, episode_clips, list_series, made_episodes, save_clip, save_series)
    a1, a2, a3 = st.columns([3, 1, 1])
    awork = a1.text_input("작품 이름 (일본어 제목이 가장 정확해요)", "巨人の星", key="an_work")
    an = a2.number_input("편 수", 5, 25, 18, key="an_n")
    alang = a3.radio("언어", ["ja", "ko"], key="an_lang", format_func={"ja": "🇯🇵 일본어", "ko": "🇰🇷 한국어"}.get)
    if st.button("📝 기획표 만들기", use_container_width=True):
        start_job("anime-plan", ["anime-plan", awork, "--lang", alang, "--n", str(int(an))])
    sers = list_series(settings)
    if sers:
        pick = st.selectbox("기획표", [x["slug"] for x in sers], key="an_series",
                            format_func=lambda k: next(f"{x['work_ja']} ({x.get('work_ko', '')}) · {len(x['episodes'])}편"
                                                       for x in sers if x["slug"] == k))
        ser = next(x for x in sers if x["slug"] == pick)
        done = made_episodes(settings, pick)
        st.dataframe([{"편": e["idx"], "만듦": "✅" if e["idx"] in done else "",
                       "종류": KIND_KO.get(e.get("kind"), ""), "제목": e["title"], "한국어": e.get("title_ko", ""),
                       "0초 훅": e.get("hook_ko", ""), "클립": len(episode_clips(settings, pick, e["idx"])) or "",
                       "결말": "⚠️" if e.get("spoiler") else ""} for e in ser["episodes"]],
                     hide_index=True, use_container_width=True)
        ep_ids = [e["idx"] for e in ser["episodes"]]
        b1, b2 = st.columns(2)
        sel = b1.multiselect("만들 편", ep_ids, default=[i for i in ep_ids if i not in done][:1], key="an_eps")
        areview = b2.checkbox("렌더 전에 대본 확인하기", key="an_review")
        c1, c2 = st.columns(2)
        if c1.button("🎬 선택한 편 만들기", use_container_width=True, disabled=not sel):
            start_job("anime", ["anime-make", pick, *[a for i in sel for a in ("--ep", str(i))],
                                *(["--review"] if areview else [])])
        if c2.button("⏭ 다음 안 만든 편 1개 만들기", use_container_width=True):
            start_job("anime", ["anime-make", pick, "--next", *(["--review"] if areview else [])])
        with st.expander("🎞 인용 클립 넣기 (선택 · 직접 준비한 클립만)"):
            st.warning("일본 저작권법 제32조(引用) 요건에 맞춰 클립 하나 최대 3초, 영상의 20% 이하로 액자 안에 「引用」 표시와 "
                       "출처를 붙여 넣습니다. 그래도 YouTube Content ID 가 자동으로 잡아 수익이 원작사로 가거나 차단될 수 "
                       "있어요 → 처음 몇 편은 비공개로 올려 확인하세요. 유튜브 다운로드·DVD 복사 방지 해제로 얻은 클립은 "
                       "쓰지 마세요 (약관·법 위반).")
            credit = st.text_input("출처 표기 (예: 『巨人の星』©梶原一騎・川崎のぼる/講談社・TMS)", ser.get("credit", ""),
                                   key="an_credit")
            if credit != ser.get("credit", "") and st.button("출처 표기 저장"):
                ser["credit"] = credit
                save_series(settings, ser)
                st.success("저장했어요")
            cep = st.selectbox("클립을 넣을 편", ep_ids, key="an_clip_ep",
                               format_func=lambda i: f"{i}. " + next(e["title"] for e in ser["episodes"] if e["idx"] == i)
                               + f" — 추천 장면: {next(e.get('quote_hint', '') for e in ser['episodes'] if e['idx'] == i)}")
            ok = st.checkbox("합법적으로 준비한 클립이며, Content ID 등 위험을 이해했습니다", key="an_clip_ok")
            ups = st.file_uploader("클립 (mp4·mov·webm, 원하는 장면부터 시작하게 잘라서 · 3초 넘는 부분은 자동으로 잘림)",
                                   type=["mp4", "mov", "webm", "m4v", "mkv"], accept_multiple_files=True,
                                   key="an_clip_up", disabled=not ok)
            if ups and ok and st.button("클립 저장"):
                for u in ups:
                    save_clip(settings, pick, cep, u.name, u.getvalue())
                st.success(f"{len(ups)}개 저장 — 이 편을 (다시) 만들면 들어갑니다")
            have = episode_clips(settings, pick, cep)
            if have:
                st.caption("이 편의 클립: " + ", ".join(p.name.split("_", 1)[1] for p in have))
                if st.button("이 편의 클립 모두 지우기"):
                    for p_ in have:
                        p_.unlink(missing_ok=True)
                    st.rerun()

    st.subheader("📊 엑셀로 만들기")
    st.caption("한 줄 = 영상 하나. 대본을 적으면 그 문장 그대로 읽고(장면 화면만 AI 가 정함), 대본 없이 기사 링크만 적으면 "
               "기사를 읽고 대본을 새로 씁니다. '바로 제작'=Y 는 검토 없이 영상까지 만듭니다.")
    xc1, xc2 = st.columns([1, 2])
    tpl = settings.data_dir / "엑셀양식_숏폼.xlsx"
    try:
        from agent.excel_import import write_template
        if not tpl.exists():
            write_template(tpl)
        xc1.download_button("⬇ 엑셀 양식 받기", tpl.read_bytes(), file_name="엑셀양식_숏폼.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            use_container_width=True)
    except Exception as e:  # noqa: BLE001
        xc1.caption(f"양식 만들기 실패: {e}")
    xf = xc2.file_uploader("작성한 엑셀(.xlsx) 또는 CSV", type=["xlsx", "csv"], label_visibility="collapsed")
    st.caption("작업시트형 엑셀(episodes·scenes·facts 시트)도 그대로 올리면 됩니다: status='대본완료' 편만, "
               "scenes 의 narration 을 그대로 읽고 caption 을 자막으로, asset_query 로 영상을 찾고, facts 의 source_url 을 출처로 표기합니다.")
    xreview = st.checkbox("바로 만들지 않고 ✅ 후보 검토에 올리기", value=False, key="xl_review")
    if st.button("📊 엑셀로 영상 만들기", type="primary", disabled=xf is None):
        dest = settings.data_dir / "excel_uploads" / f"{time.strftime('%Y%m%d-%H%M%S')}{Path(xf.name).suffix.lower()}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(xf.getvalue())
        start_job("from-excel", ["from-excel", str(dest), *(["--review"] if xreview else [])])

    st.subheader("📰 기사 링크로 만들기")
    with st.form("from_url"):
        urls_txt = st.text_area("뉴스 기사 주소 (한 줄에 하나, 최대 5개)", height=100,
                                placeholder="https://www.yna.co.kr/view/AKR2026...\nhttps://news.naver.com/...")
        cc1, cc2 = st.columns([2, 1])
        prof = cc1.radio("분야", ["general", "kids", "soccer", "japan"], horizontal=True,
                         format_func={"general": "일반", "kids": "🧒 어린이", "soccer": "⚽ 축구",
                                      "japan": "🇯🇵 일본어"}.get)
        go = cc2.form_submit_button("📰 이 기사로 영상 만들기", type="primary", use_container_width=True)
    if go:
        urls = [u.strip() for u in urls_txt.splitlines() if u.strip().startswith("http")]
        if not urls:
            st.warning("http 로 시작하는 기사 주소를 넣어 주세요.")
        else:
            start_job("from-url", ["from-url", "--profile", prof, *urls[:5]])
    st.caption("기사 내용에서 사실만 뽑아 새로 대본을 씁니다 (문장 그대로 베끼지 않음). 같은 소식의 다른 기사로 교차 확인하고, "
               "원문 링크는 설명란 출처에 들어갑니다. 끝나면 ✅ 후보 검토에서 승인 → ③ 제작.")
    for r in runs_today[:3]:
        summary = settings.data_dir / "runs" / r.date / "summary.txt"
        if summary.exists():
            label = profile_label(r.date)
            st.info(f"**{label} 분석 결과** ({r.date})\n\n" + summary.read_text(encoding="utf-8").replace("\n", "\n\n"))
    if run:
        with st.expander("결과가 이상하면: 오늘 분석을 처음부터 다시"):
            st.write("수집부터 전부 다시 합니다 (YouTube 쿼터 약 300 사용, Gemini 무료).")
            if st.button("처음부터 다시 분석"):
                start_job("run-daily", ["run-daily", "--force", "--run", run.date])
    with st.expander("처음이라면: 키 없이 샘플 영상 만들어 보기"):
        st.write("API 키 없이 샘플 대본으로 영상 제작 과정을 시험합니다 (테스트 음성·글자 화면).")
        if st.button("샘플 영상 만들기"):
            start_job("sample", ["sample"])
    job_panel()

# ================================================================ 검토
elif page == PAGES[1]:
    render_review(settings, box=st.sidebar)

# ================================================================ 만든 영상
elif page == PAGES[2]:
    st.header("🎬 만든 영상")
    if st.button("🔧 소리 끊김 검사·고치기 (YouTube 에서 소리가 중간에 끊기는 영상)",
                 help="예전 버전으로 만든 영상 중 오디오에 3초씩 구멍이 난 것을 찾아, 화면은 그대로 두고 소리만 다시 붙입니다"):
        start_job("fix-audio", ["fix-audio"])
    rows = session.execute(select(Production, Script, Topic).join(Script, Production.script_id == Script.id)
                           .join(Topic, Script.topic_id == Topic.id).order_by(Production.id.desc())).all()
    if not rows:
        st.info("아직 만든 영상이 없습니다.")
    for prod, script, topic in rows:
        title = script.json.get("title", topic.title)
        icon = {"produced": "✅", "uploaded": "📤", "failed": "⚠️"}.get(prod.status, "⏳")
        with st.expander(f"{icon} #{prod.id} {title} · {prod.created_at:%m-%d %H:%M}", expanded=prod is rows[0][0]):
            if prod.status in ("produced", "uploaded") and prod.video_path and Path(prod.video_path).exists():
                vp = Path(prod.video_path)
                c1, c2 = st.columns([1, 1])
                with c1:
                    st.video(str(vp))
                with c2:
                    st.download_button("⬇ 영상 저장", vp.read_bytes(), file_name=f"{title[:30]}.mp4",
                                       mime="video/mp4", key=f"dl{prod.id}")
                    if st.button("📂 폴더 열기", key=f"of{prod.id}"):
                        open_folder(vp.parent)
                    meta = vp.parent / "meta.json"
                    m = {}
                    if meta.exists():
                        import json
                        m = json.loads(meta.read_text(encoding="utf-8"))
                        st.text_input("제목 (복사해서 업로드에 사용)", m.get("title", ""), key=f"t{prod.id}")
                        st.text_area("설명란 (출처·크레딧 포함)", m.get("description", ""), height=220, key=f"d{prod.id}")
                    st.caption(f"길이 {prod.duration:.0f}초")
                    notes = vp.parent / "편집노트.md"
                    if notes.exists():   # 🎬 명화·고전 영화: 장면표·자막표·검수 결과·확인할 시간
                        with st.expander("📋 편집노트 (검수 결과·확인할 시간)"):
                            st.markdown(notes.read_text(encoding="utf-8"))
                    ap = m.get("article_photos")
                    if ap:
                        if ap.get("used"):
                            st.caption(f"📷 기사 사진 {ap['used']}장 사용" + (" (미리보기)" if m.get("preview_only") else ""))
                        else:
                            st.info(f"📷 기사 사진이 들어가지 않은 이유: {ap.get('note') or '-'}")
                    st.markdown("**YouTube 에 올리기**")
                    if prod.youtube_id:
                        st.success(f"업로드됨 (비공개): https://youtu.be/{prod.youtube_id}")
                        st.link_button("YouTube Studio 에서 확인·공개 설정",
                                       f"https://studio.youtube.com/video/{prod.youtube_id}/edit")
                    else:
                        from agent.publish.youtube_upload import client_secret_path, token_path
                        ready_yt = client_secret_path().exists()
                        if m.get("preview_only"):
                            st.error("🚫 저작권 미확인 기사 사진이 들어간 **미리보기 영상**이라 업로드할 수 없습니다. "
                                     "설정 ▸ 기사 사진 사용을 '공공누리만'으로 바꾸고 다시 제작하세요.")
                            ready_yt = False
                        if st.button("📤 YouTube 에 비공개로 자동 업로드", key=f"up{prod.id}", disabled=not ready_yt,
                                     help=None if ready_yt else "⚙️ 설정 ▸ YouTube 업로드 에서 먼저 연결하세요"):
                            start_job("publish", ["publish", "--production-id", str(prod.id)])
                        if not ready_yt:
                            st.caption("자동 업로드는 ⚙️ 설정 ▸ YouTube 업로드 에서 한 번 연결하면 쓸 수 있습니다.")
                        st.link_button("📋 직접 올리기 (YouTube Studio 열기)", "https://www.youtube.com/upload")
                        st.caption("직접 올릴 땐: [영상 저장] → Studio 에 끌어다 놓기 → 위 제목·설명 붙여넣기 → "
                                   "'변경되거나 합성된 콘텐츠' = 예")
            elif prod.status == "failed":
                st.error("제작 실패 — 아래 내용을 그대로 복사해 문의하세요")
                st.code(prod.error or "", language="text")
    job_panel()

# ================================================================ 설정
elif page == PAGES[3]:
    st.header("⚙️ 설정")
    env = read_env()
    st.subheader("API 키")
    st.caption(f"키는 이 PC 의 `{ENV_FILE}` 파일에만 저장됩니다. 칸을 비워 두면 기존 값이 유지됩니다.")
    KEYS = [
        ("GEMINI_API_KEY", "Gemini API 키 (무료 — LLM 을 Gemini 로 쓸 때)", "https://aistudio.google.com/apikey"),
        ("GROQ_API_KEY", "Groq API 키 (무료 — AI 를 Groq 로 쓸 때)", "https://console.groq.com/keys"),
        ("OPENROUTER_API_KEY", "OpenRouter API 키 (무료 모델 — AI 를 OpenRouter 로 쓸 때)", "https://openrouter.ai/keys"),
        ("ANTHROPIC_API_KEY", "Claude API 키 (유료 — LLM 을 Claude 로 쓸 때)", "https://console.anthropic.com"),
        ("YOUTUBE_API_KEY", "YouTube Data API 키 (필수, 무료)", "https://console.cloud.google.com/apis/library/youtube.googleapis.com"),
        ("PIXABAY_API_KEY", "Pixabay 키 (무료 — 실사 영상, 이것 또는 Pexels 하나 필요)", "https://pixabay.com/api/docs/"),
        ("PEXELS_API_KEY", "Pexels 키 (무료 — 신규 발급이 중단돼 있을 수 있음)", "https://www.pexels.com/api/"),
        ("ELEVENLABS_API_KEY", "ElevenLabs 키 (음성)", "https://elevenlabs.io"),
        ("NAVER_CLIENT_ID", "네이버 검색 API Client ID (무료 — 뉴스 원문 링크·본문으로 조사)", "https://developers.naver.com/apps"),
        ("NAVER_CLIENT_SECRET", "네이버 검색 API Client Secret", "https://developers.naver.com/apps"),
        ("SLACK_WEBHOOK_URL", "Slack 웹훅 (선택, 알림)", "https://api.slack.com/messaging/webhooks"),
        ("TELEGRAM_BOT_TOKEN", "Telegram 봇 토큰 (선택, 알림)", "https://core.telegram.org/bots"),
        ("TELEGRAM_CHAT_ID", "Telegram 채팅 ID (선택)", ""),
    ]
    with st.form("keys"):
        vals = {}
        for k, label, url in KEYS:
            has = bool(env.get(k) or os.environ.get(k))
            vals[k] = st.text_input(f"{label} {'✅ 설정됨' if has else '❌ 없음'}", type="password", key=k,
                                    help=f"발급: {url}" if url else None)
        if st.form_submit_button("키 저장", type="primary"):
            save_env(vals)
            st.success("저장했습니다.")
            st.rerun()

    st.subheader("YouTube 업로드 (선택)")
    from agent.publish.youtube_upload import client_secret_path, token_path
    with st.expander("자동 업로드 설정 방법 (처음 한 번, 약 10분)", expanded=not client_secret_path().exists()):
        st.markdown("""
1. [Google Cloud 콘솔](https://console.cloud.google.com) 에서 **YouTube 키를 만든 프로젝트**를 선택
2. **API 및 서비스 ▸ 라이브러리** 에서 **YouTube Data API v3** 가 '사용' 상태인지 확인
3. **OAuth 동의 화면**: 사용자 유형 **외부** → 앱 이름·이메일 입력 → **테스트 사용자**에 업로드할 채널의 구글 계정 추가
4. **사용자 인증 정보 ▸ 사용자 인증 정보 만들기 ▸ OAuth 클라이언트 ID** → 애플리케이션 유형 **데스크톱 앱** → 만들기 → **JSON 다운로드**
5. 아래에 그 JSON 파일을 올리고 **[YouTube 계정 연결]** → 브라우저에서 채널 계정으로 로그인·허용

⚠️ **YouTube 정책상, 심사(API 감사)를 받지 않은 개인 프로젝트로 올린 영상은 '비공개'로 잠깁니다.**
공개하려면 YouTube API 규정 준수 심사를 신청하거나(무료, 시간 소요), 🎬 만든 영상의 **[직접 올리기]** 를 사용하세요.
업로드 1회에 YouTube API 쿼터 약 1,600 (하루 10,000) 을 씁니다.
""")
        up = st.file_uploader("OAuth 클라이언트 JSON (client_secret_….json)", type=["json"])
        if up is not None:
            import json as _json
            try:
                data = _json.loads(up.getvalue().decode("utf-8"))
                if "installed" not in data:
                    st.error("'데스크톱 앱' 유형의 OAuth 클라이언트 JSON 이 아닙니다. 4번에서 유형을 '데스크톱 앱'으로 만들어 주세요.")
                else:
                    client_secret_path().parent.mkdir(parents=True, exist_ok=True)
                    client_secret_path().write_bytes(up.getvalue())
                    st.success("저장했습니다. 이제 [YouTube 계정 연결] 을 누르세요.")
            except ValueError:
                st.error("JSON 파일을 읽을 수 없습니다")
        c1, c2 = st.columns(2)
        st.caption(f"OAuth 파일: {'✅ 있음' if client_secret_path().exists() else '❌ 없음'} · "
                   f"계정 연결: {'✅ 됨' if token_path().exists() else '❌ 안 됨'}")
        if c1.button("🔗 YouTube 계정 연결", disabled=not client_secret_path().exists()):
            start_job("youtube-login", ["youtube-login"])
        if c2.button("연결 해제", disabled=not token_path().exists()):
            token_path().unlink(missing_ok=True)
            st.rerun()
    job_panel()

    st.subheader("동작 설정")
    s = settings
    MODELS = {"claude-opus-5-5": "Opus 5.5 (품질 우선)", "claude-sonnet-5-5": "Sonnet 5.5 (균형)",
              "claude-haiku-5-5": "Haiku 5.5 (비용 최소)"}
    VIS = {"wiki_lead": "위키백과 대표 사진 (인물·기관 정확한 사진)", "commons": "인물·기관 실제 사진 (Wikimedia)",
           "pexels_video": "Pexels 실사 영상", "pixabay_video": "Pixabay 실사 영상",
           "pixabay_video_anim": "Pixabay 애니메이션 영상", "pixabay_illust": "Pixabay 일러스트",
           "pexels": "Pexels 사진", "pixabay": "Pixabay 사진"}
    with st.form("settings"):
        c1, c2 = st.columns(2)
        with c1:
            topics = st.slider("하루 주제 수 (많을수록 비용↑)", 1, 15, s.topics.max_topics_per_day)
            cost = st.number_input("하루 비용 상한 (달러, 넘으면 자동 중단)", 0.1, 50.0, float(s.budget.max_daily_cost_usd), 0.1)
            PROV = {"gemini": "Google Gemini (무료)", "groq": "Groq (무료)", "openrouter": "OpenRouter (무료 모델)",
                    "claude": "Anthropic Claude (유료)"}
            provider = st.radio("분석·대본 AI", list(PROV), index=list(PROV).index(s.llm.provider),
                                format_func=PROV.get, horizontal=True)
            gmodel = st.text_input("Gemini 모델 이름", s.llm.gemini_model,
                                   help="없어진 이름이면 사용 가능한 flash 모델로 자동 전환됩니다")
            model = st.selectbox("Claude 모델 (Claude 선택 시)", list(MODELS), index=list(MODELS).index(s.llm.model)
                                 if s.llm.model in MODELS else 0, format_func=MODELS.get)
            run_at = st.time_input("매일 실행 시각", value=dtime(*map(int, s.schedule.run_at.split(":"))))
            approval = st.toggle("사람이 승인한 것만 제작 (권장)", s.review.require_approval)
            auto_n = st.number_input("승인 없이 자동 제작할 개수 (위 옵션 끈 경우)", 1, 10, s.review.auto_produce_top_n)
        with c2:
            TTS = {"edge": "Microsoft Edge 음성 (무료·키 불필요, 비공식)", "elevenlabs": "ElevenLabs",
                   "google": "Google Cloud TTS", "dummy": "테스트용(실제 목소리 아님)"}
            tts = st.selectbox("음성 서비스", list(TTS), index=list(TTS).index(s.production.tts_provider)
                               if s.production.tts_provider in TTS else 0, format_func=TTS.get)
            from agent.production.tts.edge import KOREAN_VOICES
            evoice = st.selectbox("Edge 목소리 (Edge 선택 시)", list(KOREAN_VOICES),
                                  index=list(KOREAN_VOICES).index(s.production.edge_voice)
                                  if s.production.edge_voice in KOREAN_VOICES else 0, format_func=KOREAN_VOICES.get)
            voice = st.text_input("ElevenLabs 보이스 ID", s.production.voice_id)
            # 목록에 없는 값이 저장돼 있으면 화면 전체가 오류로 멈추므로 선택지에 있는 것만 기본값으로
            vis = st.multiselect("화면 소스 (위에서부터 우선)", list(VIS),
                                 [v for v in s.production.visual_sources if v in VIS], format_func=VIS.get)
            CATS = [25, 24, 28, 17, 10, 20, 22, 26]
            cats = st.multiselect("수집 카테고리 (비우면 전체)", CATS,
                                  [c for c in s.collect.category_ids if c in CATS],
                                  format_func={25: "뉴스·정치", 24: "엔터테인먼트", 28: "과학기술", 17: "스포츠",
                                               10: "음악", 20: "게임", 22: "인물·블로그", 26: "노하우·스타일"}.get)
            excl = st.text_input("제외 키워드 (쉼표로 구분)", ", ".join(s.collect.exclude_keywords))
            RP = {"auto": "자동 (Gemini면 구글 뉴스, Claude면 AI 검색)", "news": "구글 뉴스 RSS (무료·키 불필요)",
                  "llm": "AI 내장 웹 검색 (Gemini 무료는 한도 매우 작음)", "tavily": "Tavily (키 필요)", "serper": "Serper (키 필요)"}
            rprov = st.selectbox("웹 조사 방식", list(RP), index=list(RP).index(s.research.provider)
                                 if s.research.provider in RP else 0, format_func=RP.get)
            notify_on = st.toggle("Slack/Telegram 알림 보내기", s.notify.enabled)
            ART = {"kogl_only": "공공누리 제1유형 사진만 (업로드 가능, 출처 표기)",
                   "preview": "모든 기사 사진 — 미리보기 (업로드 금지)", "off": "사용 안 함"}
            art_mode = st.selectbox("📷 기사 사진 사용", list(ART), index=list(ART).index(s.production.article_images)
                                    if s.production.article_images in ART else 0, format_func=ART.get,
                                    help="언론사 사진은 저작권이 있어 미리보기로만 확인하세요")
            STY = {"frame": "액자형 (위 제목 · 가운데 영상 · 아래 자막 상자)", "classic": "기본 (상단 제목 + 문장 자막)",
                   "dynamic": "요즘 숏츠 (제목 띠·큰 단어 자막·효과음·진행 막대)"}
            gstyle = st.selectbox("일반 영상 화면 스타일", list(STY), index=list(STY).index(s.production.style)
                                  if s.production.style in STY else 0, format_func=STY.get)
            sstyle = st.selectbox("⚽ 축구 영상 화면 스타일", list(STY), index=list(STY).index(s.soccer.style)
                                  if s.soccer.style in STY else 0, format_func=STY.get)
            CTA = {"direct": "구독·좋아요 요청 + 버튼 그래픽", "soft": "다정한 마무리 인사만", "none": "없음"}
            cta = st.selectbox("일반 영상 마무리", list(CTA), index=list(CTA).index(s.script.cta_style)
                               if s.script.cta_style in CTA else 0, format_func=CTA.get)
            cta_text = st.text_input("구독 요청 문장", s.script.cta_text)
            hook_on = st.checkbox("⚡ 결과 먼저 쇼츠 (모든 영상에 적용)", s.script.hook_mode,
                                  help="0초에 결과 → 의심🤔 → 증거 → 비밀🤫 → 댓글 질문💬. 짧게, 핵심 단어 색 자막, "
                                       "이모지 화면, 빨간 화살표·동그라미. 마무리는 구독 요청 대신 댓글 질문")
            hook_sec = st.slider("⚡ 결과 먼저 쇼츠 길이 (초)", 15, 40, int(s.script.hook_seconds))
            JV = {"ja-JP-NanamiNeural": "나나미 (여성, 밝은 뉴스톤)", "ja-JP-KeitaNeural": "케이타 (남성, 차분한 톤)"}
            jvoice = st.selectbox("🇯🇵 일본 영상 음성 (Edge 무료 음성일 때. ElevenLabs 는 같은 목소리로 일본어를 읽음)", list(JV),
                                  index=list(JV).index(s.japan.edge_voice) if s.japan.edge_voice in JV else 0,
                                  format_func=JV.get)
            kcta = st.selectbox("🧒 어린이 영상 마무리 (아이에게 구독을 조르는 표현은 YouTube 어린이 콘텐츠 품질 기준상 불이익 가능)",
                                list(CTA), index=list(CTA).index(s.kids.cta_style) if s.kids.cta_style in CTA else 1,
                                format_func=CTA.get)
        if st.form_submit_button("설정 저장", type="primary"):
            save_local_settings({
                "topics": {"max_topics_per_day": topics}, "budget": {"max_daily_cost_usd": float(cost)},
                "llm": {"provider": provider, "gemini_model": gmodel.strip(), "model": model}, "schedule": {"run_at": run_at.strftime("%H:%M")},
                "review": {"require_approval": approval, "auto_produce_top_n": int(auto_n)},
                "production": {"tts_provider": tts, "voice_id": voice.strip(), "visual_sources": vis,
                               "edge_voice": evoice, "style": gstyle, "article_images": art_mode},
                "collect": {"category_ids": cats, "exclude_keywords": [x.strip() for x in excl.split(",") if x.strip()]},
                "notify": {"enabled": notify_on},
                "research": {"provider": rprov},
                "script": {"cta_style": cta, "cta_text": cta_text.strip() or s.script.cta_text,
                           "hook_mode": hook_on, "hook_seconds": hook_sec},
                "kids": {"cta_style": kcta},
                "soccer": {"style": sstyle},
                "japan": {"edge_voice": jvoice},
            })
            st.success("저장했습니다. (실행 시각을 바꿨다면 ⏰ 자동 실행에서 다시 등록하세요)")
            st.rerun()

# ================================================================ 자동 실행
elif page == PAGES[4]:
    from agent.scheduler import install_schedule, is_due, local_hhmm, schedule_status, uninstall_schedule
    st.header("⏰ 자동 실행")
    st.write(f"매일 **{settings.schedule.run_at}** ({settings.schedule.timezone}) = 이 PC 시각 **{local_hhmm(settings)}** 에 "
             "트렌드 분석을 자동으로 실행합니다. 서버 없이 이 PC 의 예약 작업 기능을 사용합니다.")
    st.info("PC 가 그 시각에 꺼져 있었다면, 다음에 PC 를 켜고 로그인할 때 자동으로 보충 실행됩니다. "
            "사람 승인 모드에서는 분석까지만 자동이고, 영상 제작은 검토 후 버튼으로 진행합니다.")
    status = schedule_status()
    if status:
        st.success("✅ 자동 실행이 등록되어 있습니다")
        with st.expander("등록 내용"):
            st.code(status)
    else:
        st.warning("자동 실행이 등록되어 있지 않습니다")
    c1, c2 = st.columns(2)
    if c1.button("자동 실행 등록 / 다시 등록", type="primary"):
        try:
            st.success(install_schedule(settings))
        except Exception as e:  # noqa: BLE001
            st.error(f"등록 실패: {e}")
    if c2.button("자동 실행 해제", disabled=not status):
        st.success(uninstall_schedule())
    st.caption(f"오늘 실행 필요 여부: {'예' if is_due(settings) else '아니오 (이미 실행했거나 예정 시각 전)'}")

    st.subheader("🤖 완전 자동 모드")
    st.caption("매일 정해진 시각: 수집 → 대본 → 팩트체크 → **자동 승인**(리스크 표시 없는 상위 N개) → **자동 제작** → **자동 업로드**")
    from agent.publish.youtube_upload import client_secret_path, token_path
    full_now = (not settings.review.require_approval) and settings.publish.auto_upload
    with st.form("fullauto"):
        PROF = {"general": "일반 트렌드", "kids": "🧒 어린이", "soccer": "⚽ 축구", "japan": "🇯🇵 일본 (일본어)",
                "jpfootball": "⚽ 일본 경기 복기 (실제 사진·영상)"}
        profs = st.multiselect("매일 만들 분야", list(PROF),
                               [p for p in settings.schedule.profiles if p in PROF] or ["general"],
                               format_func=PROF.get)
        auto_approve = st.toggle("자동 승인 (사람 검토 없이 제작)", not settings.review.require_approval,
                                 help="명예훼손·의료·투자·신뢰도 낮음 등 리스크 표시가 있는 대본은 자동 승인하지 않습니다")
        top_n = st.number_input("분야마다 자동 제작할 영상 수", 1, 5, int(settings.review.auto_produce_top_n))
        auto_up = st.toggle("자동 업로드", settings.publish.auto_upload,
                            help="YouTube 계정 연결이 되어 있어야 합니다. 미리보기(기사 사진) 영상은 올리지 않습니다")
        PRIV = {"private": "비공개 (추천 — 확인 후 Studio 에서 공개)", "unlisted": "일부 공개", "public": "공개"}
        priv = st.selectbox("업로드 공개 상태", list(PRIV), index=list(PRIV).index(settings.publish.privacy)
                            if settings.publish.privacy in PRIV else 0, format_func=PRIV.get)
        max_up = st.number_input("하루 최대 업로드 수 (1회 ≈ YouTube 쿼터 1,600)", 1, 5,
                                 int(settings.publish.max_uploads_per_day))
        if st.form_submit_button("저장", type="primary"):
            save_local_settings({"schedule": {"profiles": profs or ["general"]},
                                 "review": {"require_approval": not auto_approve, "auto_produce_top_n": int(top_n)},
                                 "publish": {"auto_upload": auto_up, "privacy": priv,
                                             "max_uploads_per_day": int(max_up)}})
            st.success("저장했습니다. 자동 실행이 등록되어 있지 않다면 위의 [자동 실행 등록] 을 눌러 주세요.")
            st.rerun()
    if full_now:
        st.success(f"🤖 완전 자동 모드 켜짐 — 매일 {settings.schedule.run_at} · 분야: "
                   f"{', '.join(settings.schedule.profiles)} · 분야마다 {settings.review.auto_produce_top_n}개 · "
                   f"{settings.publish.privacy} 업로드")
    warns = []
    if settings.publish.auto_upload and not token_path().exists():
        warns.append("YouTube 계정이 연결되어 있지 않아 자동 업로드가 되지 않습니다 (⚙️ 설정 ▸ YouTube 업로드)")
    if settings.publish.auto_upload and settings.publish.privacy != "private":
        warns.append("심사(API 감사)를 받지 않은 프로젝트로 올린 영상은 YouTube 가 '비공개'로 잠급니다")
    if settings.publish.auto_upload and settings.production.article_images == "preview":
        warns.append("기사 사진 '미리보기' 모드라 해당 영상은 업로드되지 않습니다 (⚙️ 설정 ▸ 📷 기사 사진 사용)")
    for w in warns:
        st.warning(w)
    st.caption("PC 가 켜져 있어야 실행됩니다. 결과는 Slack/Telegram 알림(설정 시)과 🎬 만든 영상에서 확인하세요.")

# ================================================================ 점검
elif page == PAGES[5]:
    st.header("🩺 환경 점검")
    checks = run_checks(settings)
    for c in checks:
        icon = "✅" if c.ok else ("❌" if c.required else "➖")
        st.markdown(f"{icon} **{c.name}** — {c.detail}")
        if not c.ok and c.fix:
            st.caption(f"　 해결: {c.fix}")
    st.divider()
    if ready(checks):
        st.success("필수 항목이 모두 준비됐습니다.")
    if settings.llm.provider == "gemini" and st.button("🤖 AI(Gemini) 연결 테스트 — 어떤 모델이 되는지 바로 확인"):
        from agent.llm_gemini import probe_models
        with st.spinner("모델마다 짧은 질문을 1번씩 보내는 중..."):
            try:
                results = probe_models(settings)
            except Exception as e:  # noqa: BLE001
                results = [{"model": "-", "ok": False, "status": 0, "message": str(e)}]
        for r in results:
            st.markdown(f"{'✅' if r['ok'] else '❌'} `{r['model']}` — {r['status']} {r['message']}")
        good = [r["model"] for r in results if r["ok"]]
        if good:
            save_local_settings({"llm": {"gemini_model": good[0]}})
            st.success(f"'{good[0]}' 모델이 동작합니다. 기본 모델로 저장했습니다. 이제 홈에서 분석을 시작하세요.")
        else:
            st.error("동작하는 Gemini 모델이 없습니다. 위 메시지를 확인하거나, 설정에서 AI 를 Groq(무료)로 바꿔 보세요.")
    from agent.tools import find_tool
    if not (find_tool("ffmpeg") and find_tool("ffprobe")) and st.button("🔧 FFmpeg 자동 설치 (약 100MB 다운로드)"):
        start_job("setup-ffmpeg", ["setup-ffmpeg"])
    if st.button("YouTube 수집만 시험해 보기 (비용 없음)"):
        start_job("collect", ["collect"])
    job_panel()

from agent import __version__  # noqa: E402
st.sidebar.caption(f"버전 {__version__}")
st.sidebar.caption(f"데이터 폴더: {settings.data_dir}")
