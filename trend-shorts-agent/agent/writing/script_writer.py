"""Step 4. 대본 작성 (조사 사실만 사용) + 글자 수 기반 길이 검증/재작성."""
from __future__ import annotations

import json
import logging
import re

from sqlalchemy import select

from ..config import load_prompt
from ..models import Script, Topic

log = logging.getLogger(__name__)

SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "idx": {"type": "integer"},
        "narration": {"type": "string"},
        "on_screen_text": {"type": "string"},
        "visual_query": {"type": "string"},
        "visual_subject": {"type": "string"},
        "seconds": {"type": "number"},
    },
    "required": ["idx", "narration", "on_screen_text", "visual_query", "visual_subject", "seconds"],
    "additionalProperties": False,
}

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "estimated_seconds": {"type": "number"},
        "scenes": {"type": "array", "items": SCENE_SCHEMA},
        "sources": {"type": "array", "items": {"type": "string"}},
        "risk_notes": {"type": "string"},
    },
    "required": ["title", "hashtags", "estimated_seconds", "scenes", "sources", "risk_notes"],
    "additionalProperties": False,
}


SCRIPT_SCHEMA_JA = {  # 🇯🇵 일본어 대본: 검토용 한국어 제목·요약 추가
    **SCRIPT_SCHEMA,
    "properties": {**SCRIPT_SCHEMA["properties"], "title_ko": {"type": "string"}, "summary_ko": {"type": "string"}},
    "required": SCRIPT_SCHEMA["required"] + ["title_ko", "summary_ko"],
}


def narration_text(script: dict) -> str:
    return " ".join(s["narration"].strip() for s in script.get("scenes", []))


def char_count(script: dict) -> int:
    """낭독 글자 수 (공백·줄바꿈 제외)."""
    return len(re.sub(r"\s+", "", narration_text(script)))


def length_ok(n: int, target: int) -> bool:
    return target * 0.8 <= n <= target * 1.1


def normalize_script(script: dict, topic_key: str, cps: float, allowed_sources: set[str]) -> dict:
    script["topic_id"] = topic_key
    script["title"] = script.get("title", "")[:40]
    tags = []
    for h in script.get("hashtags", []):
        h = "#" + h.lstrip("#").replace(" ", "")
        if len(h) > 1 and h not in tags:
            tags.append(h)
    script["hashtags"] = tags[:6]
    for i, sc in enumerate(script.get("scenes", []), 1):
        sc["idx"] = i
        sc["on_screen_text"] = sc.get("on_screen_text", "")[:24]
        sc["seconds"] = round(len(re.sub(r"\s+", "", sc["narration"])) / cps, 1)
    # 대본 출처는 조사 자료에 있는 URL로 제한 (모든 사실 주장에 출처를 남김)
    srcs = [u for u in script.get("sources", []) if u in allowed_sources] or sorted(allowed_sources)
    script["sources"] = srcs
    script["char_count"] = char_count(script)
    script["estimated_seconds"] = round(script["char_count"] / cps, 1)
    return script


def source_details(script: dict, research: dict | None) -> list[dict]:
    """대본 출처 URL → 언론사·기사 제목 (설명란·화면 자막 표기용). 본문을 직접 읽은 기사를 앞에."""
    research = research or {}
    by_url = {s["url"]: s for s in research.get("sources", [])}
    read = {a["url"] for a in research.get("articles", [])}
    out = []
    for u in script.get("sources", []):
        s = by_url.get(u, {})
        out.append({"url": u, "title": s.get("title", ""), "publisher": s.get("publisher", ""),
                    "published": s.get("published_date", ""), "read_full": u in read})
    out.sort(key=lambda d: not d["read_full"])
    return out


def cta_instruction(sc) -> str:
    if sc.cta_style == "direct":
        return f"마지막 장면 끝 문장은 반드시 시청자에게 좋아요와 구독을 부탁하는 말로 끝낸다 (예: \"{sc.cta_text}\")."
    if sc.cta_style == "soft":
        return f"마지막 장면은 다정한 마무리 인사로 끝낸다 (예: \"{sc.cta_soft_text}\"). 구독·좋아요를 조르지 않는다."
    return "마지막 장면은 한 줄 정리로 끝낸다."


def ensure_cta(script: dict, sc) -> dict:
    """AI 가 빼먹었으면 마지막 장면에 행동 유도 문장을 붙인다 (⚡ 결과 먼저 쇼츠는 댓글 질문으로 끝나므로 붙이지 않음)."""
    if sc.cta_style == "none" or not script.get("scenes") or script.get("hook") or script.get("loop"):
        return script
    last = script["scenes"][-1]
    n = last.get("narration", "")
    ja = getattr(sc, "language", "ko") == "ja"
    has_direct = ("登録" in n and "高評価" in n) if ja else ("구독" in n and "좋아요" in n)
    has_soft = any(w in n for w in (("また", "会いましょう", "次の動画") if ja else ("만나요", "안녕", "다음에")))
    if sc.cta_style == "direct" and not has_direct:
        last["narration"] = (n.rstrip() + " " + sc.cta_text).strip()
    elif sc.cta_style == "soft" and not has_soft:
        last["narration"] = (n.rstrip() + " " + sc.cta_soft_text).strip()
    script["cta_style"] = sc.cta_style
    return script


def research_brief(research: dict) -> str:
    lines = []
    for s in research.get("sources", []):
        lines.append(f"* {s.get('publisher') or s.get('title')} ({s.get('published_date', '')}) {s['url']}")
        lines += [f"  - {f}" for f in s.get("facts", [])]
    if research.get("key_facts"):
        lines.append("핵심 사실:")
        lines += [f"  - {f}" for f in research["key_facts"]]
    if research.get("contradictions"):
        lines.append("출처 간 상충(단정하지 말 것):")
        lines += [f"  - {c}" for c in research["contradictions"]]
    return "\n".join(lines)


def write_for_topic(ctx, topic: Topic) -> dict:
    sc = ctx.settings.script
    hook = sc.hook_mode
    from .. import hook as H
    target = H.target_chars(ctx.settings) if hook else sc.target_chars_ko
    allowed = {s["url"] for s in (topic.research or {}).get("sources", [])}
    feedback = ""
    script: dict = {}
    for attempt in range(sc.max_rewrites + 1):
        prompt = load_prompt(
            "write_script" if ctx.settings.profile == "general" else f"write_script_{ctx.settings.profile}",
            max_seconds=sc.hook_seconds if hook else sc.max_seconds,
            min_chars=int(target * 0.93), max_chars=int(target * 1.07),
            cta=H.comment_cta(sc.language) if hook else cta_instruction(sc), tone=sc.tone, topic=topic.title,
            angles=" / ".join(topic.angle_ideas or []),
            research=research_brief(topic.research or {}), feedback=feedback)
        ja = sc.language == "ja"
        schema = SCRIPT_SCHEMA_JA if ja else SCRIPT_SCHEMA
        if hook:
            prompt += H.rules(sc.language, sc.hook_seconds, target)
            schema = H.extend_schema(schema)
        data, _ = ctx.llm.complete_json(prompt, schema=schema)
        if hook:
            data = H.finish_script(data)
        script = normalize_script(data, topic.key, sc.chars_per_second, allowed)
        n = script["char_count"]
        if length_ok(n, target):
            break
        direction = "줄여" if n > target else "늘려"
        feedback = (f"\n[재작성 요청] 직전 대본은 낭독 {n}자였다. 목표 {target}자 안팎으로 {direction}서 다시 써라. "
                    f"직전 대본: {json.dumps(data.get('scenes', []), ensure_ascii=False)}\n")
        log.info("길이 재작성 %d/%d: %s (%d자)", attempt + 1, sc.max_rewrites, topic.title, n)
    script["length_ok"] = length_ok(script["char_count"], target)
    script["source_details"] = source_details(script, topic.research)
    return script


def save_script(ctx, topic: Topic, script: dict, status: str, risk_flags: list[str] | None = None) -> Script:
    version = len(topic.scripts) + 1
    row = Script(topic_id=topic.id, version=version, json=script, char_count=script["char_count"],
                 est_seconds=script["estimated_seconds"], risk_flags=risk_flags or [], approval_status=status)
    ctx.session.add(row)
    topic.scripts.append(row)
    ctx.save()
    return row


def write(ctx) -> list[Script]:
    topics = list(ctx.session.scalars(
        select(Topic).where(Topic.run_id == ctx.run.id, Topic.status == "researched").order_by(Topic.score.desc())))
    out = []
    for t in topics:
        try:
            script = write_for_topic(ctx, t)
        except Exception as e:
            from ..costs import BudgetExceeded
            if isinstance(e, BudgetExceeded):
                raise
            log.exception("대본 작성 실패: %s", t.title)
            t.status = "failed"
            continue
        row = save_script(ctx, t, script, "scripted")
        t.status = "scripted"
        ctx.write_json(f"scripts/{t.key}.v{row.version}.json", script)
        out.append(row)
        log.info("대본: %s (%d자, %.0f초)", script["title"], script["char_count"], script["estimated_seconds"])
    ctx.set_status("scripted")
    return out
