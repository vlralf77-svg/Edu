"""검토 화면 본문 (단독 검토 앱과 통합 제어판에서 같이 사용)."""
from __future__ import annotations

import json
from pathlib import Path

import streamlit as st
from sqlalchemy import select

from agent.models import Run, session_scope
from agent.review.actions import BLOCKING_FLAGS, candidates, decide, edit_script


def render_review(settings, box=None) -> None:
    box = box or st.sidebar
    session = session_scope(settings.db_url)

    dates = [r.date for r in session.scalars(select(Run).order_by(Run.id.desc()))]
    if not dates:
        st.info("아직 실행 기록이 없습니다. 홈에서 [오늘 트렌드 분석 시작] 을 눌러 주세요.")
        return

    from agent.config import PROFILES, profile_label, profile_of
    run_date = box.selectbox("실행 날짜", dates, format_func=lambda d: f"{PROFILES[profile_of(d)][0]} {d}".strip())
    run = session.scalar(select(Run).where(Run.date == run_date))
    box.metric("이 run 비용", f"${run.cost_usd:.2f}")
    box.metric("YouTube 쿼터", f"{run.quota_used:,}")
    status_filter = box.multiselect("상태", ["pending_review", "approved", "rejected", "on_hold"],
                                           default=["pending_review", "on_hold"])

    st.header(f"✅ 숏폼 후보 검토 — {run_date}" + (f" {profile_label(run_date)}" if profile_of(run_date) != "general" else ""))
    items = [(t, s) for t, s in candidates(session, run_date) if s.approval_status in status_filter]
    if not items:
        st.write("해당 상태의 후보가 없습니다.")

    for rank, (topic, script) in enumerate(items, 1):
        j = script.json
        blocking = set(script.risk_flags or []) & BLOCKING_FLAGS
        head = f"{rank}. {topic.title} · 점수 {topic.score:.1f} · {script.est_seconds:.0f}초 · `{script.approval_status}`"
        with st.expander(("⚠️ " if blocking else "") + head, expanded=rank <= 3):
            c1, c2 = st.columns([3, 2])
            with c1:
                st.subheader(j.get("title", ""))
                if j.get("title_ko") or j.get("summary_ko"):   # 🇯🇵 일본어 대본: 한국어 번역·요약
                    st.info(f"🇰🇷 {j.get('title_ko', '')}\n\n{j.get('summary_ko', '')}")
                st.caption(" ".join(j.get("hashtags", [])))
                edited_scenes = []
                for sc in j.get("scenes", []):
                    k = f"{script.id}-{sc['idx']}"
                    txt = st.text_area(f"장면 {sc['idx']} · [{sc['on_screen_text']}]", sc["narration"], key=f"n-{k}",
                                       height=70)
                    if sc.get("visual_reason"):   # 이 화면이 문장을 무엇으로 보여 주는지 (명화·고전 영화)
                        st.caption(f"🖼 {sc['visual_reason']}")
                    with st.expander(f"🖼 장면 {sc['idx']} 화면 바꾸기 — 🎞 {sc.get('visual_query', '')[:40]}"
                                     + (f" · 👤 {sc['visual_subject']}" if sc.get("visual_subject") else "")
                                     + (" · 📎 내 이미지" if sc.get("user_image") else "")):
                        q = st.text_input("영상 검색어 (영문, ' | ' 로 여러 개, 구체적인 것부터)", sc.get("visual_query", ""),
                                          key=f"q-{k}")
                        subj = st.text_input("보여줄 인물·기관·장소 (영문 위키백과 제목 — 대표 사진이 자동으로 들어감)",
                                             sc.get("visual_subject", ""), key=f"s-{k}")
                        user_img = sc.get("user_image", "")
                        up = st.file_uploader("또는 내 이미지 올리기 (직접 찍었거나 사용 허락을 받은 이미지만)",
                                              type=["png", "jpg", "jpeg", "webp"], key=f"u-{k}")
                        if up is not None:
                            d = settings.data_dir / "user_visuals" / str(script.topic_id)
                            d.mkdir(parents=True, exist_ok=True)
                            dest = d / f"scene_{sc['idx']:02d}{Path(up.name).suffix.lower()}"
                            dest.write_bytes(up.getvalue())
                            user_img = str(dest)
                        if user_img and Path(user_img).exists():
                            st.image(user_img, width=160)
                            if st.checkbox("내 이미지 빼기", key=f"rm-{k}"):
                                user_img = ""
                        st.caption("바꾼 뒤 아래 [💾 수정 저장] 을 눌러야 반영됩니다.")
                    edited_scenes.append({**sc, "narration": txt, "visual_query": q.strip(), "visual_subject": subj.strip(),
                                          "user_image": user_img})
            with c2:
                st.markdown(f"**리스크 플래그**: {', '.join(script.risk_flags or []) or '없음'}")
                for f in j.get("fact_check", {}).get("flags", []):
                    st.warning(f"{f['type']}: {f['sentence']} — {f['note']}")
                st.markdown(f"**신뢰도**: {topic.confidence or '-'}")
                st.markdown("**📰 참고 기사**")
                details = j.get("source_details") or [{"url": u} for u in j.get("sources", [])]
                for dd in details:
                    label = " · ".join(x for x in (dd.get("publisher"), dd.get("title")) if x) or dd["url"]
                    st.markdown(f"- [{label}]({dd['url']})" + (" ✅ 본문 확인" if dd.get("read_full") else ""))
                st.markdown("**근거 영상** (트렌드 파악용)")
                for v in topic.videos[:5]:
                    st.markdown(f"- [{v.title}](https://youtu.be/{v.video_id}) · {v.view_count:,}회")
            note = st.text_input("메모", script.reviewer_note or "", key=f"note-{script.id}")
            b1, b2, b3, b4 = st.columns(4)
            if b1.button("✅ 승인", key=f"a-{script.id}"):
                decide(session, script.id, "approve", note)
                st.rerun()
            if b2.button("⏸ 보류", key=f"h-{script.id}"):
                decide(session, script.id, "hold", note)
                st.rerun()
            if b3.button("❌ 반려", key=f"r-{script.id}"):
                decide(session, script.id, "reject", note)
                st.rerun()
            if b4.button("💾 수정 저장", key=f"e-{script.id}"):
                new = edit_script(session, script.id, {**j, "scenes": edited_scenes}, settings.script.chars_per_second)
                st.success(f"새 버전 v{new.version} 저장 (검토 대기)")
                st.rerun()
            with st.popover("JSON"):
                st.code(json.dumps(j, ensure_ascii=False, indent=2), language="json")
