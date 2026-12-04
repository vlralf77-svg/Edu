"""📊 엑셀(또는 CSV)로 만들기: 한 줄 = 영상 하나.

- 대본이 있으면 사용자가 쓴 문장 그대로 낭독 (AI 는 장면별 화면 문구·영상 검색어·인물만 정함)
- 대본이 비어 있고 기사 링크만 있으면 기사를 읽어 대본을 새로 씀 (📰 기사 링크로 만들기와 같음)
- 기사 링크는 출처 표기(설명란·화면 '자료: ○○')와 기사 사진 설정에 사용
- 바로 제작 = Y 면 검토 없이 승인 → 제작, N 이면 ✅ 후보 검토에 올림
"""
from __future__ import annotations

import csv
import hashlib
import logging
import re
from pathlib import Path

from .config import load_prompt

log = logging.getLogger(__name__)
COLUMNS = ["분야", "제목", "대본", "기사 링크", "화면 문구", "해시태그", "바로 제작"]
PROFILE_KO = {"일반": "general", "": "general", "general": "general", "어린이": "kids", "키즈": "kids", "kids": "kids",
              "축구": "soccer", "soccer": "soccer", "일본": "japan", "일본어": "japan", "japan": "japan"}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {"idx": {"type": "integer"}, "on_screen_text": {"type": "string"},
                           "visual_query": {"type": "string"}, "visual_subject": {"type": "string"}},
            "required": ["idx", "on_screen_text", "visual_query", "visual_subject"], "additionalProperties": False}},
    },
    "required": ["title", "hashtags", "scenes"], "additionalProperties": False,
}


# ---------------------------------------------------------------- 양식
def write_template(path: Path) -> Path:
    from .tools import ensure_package
    ensure_package("openpyxl", "openpyxl")
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "영상목록"
    ws.append(COLUMNS)
    ws.append(["축구", "공장 노동자가 깬 PL 기록",
               "2015년 11월 28일, 프리미어리그에 새 기록이 나왔어요.\n"
               "주인공은 한때 공장에서 일하던 제이미 바디였습니다.\n"
               "맨유전 전반 24분, 바디는 11경기 연속골을 터뜨렸어요.\n"
               "여러분이 기억하는 최고의 연속골 기록은 누구인가요?",
               "https://www.example.com/news/1", "2015.11.28 · 맨유전 전반 24분\n공장 노동자 출신\n11경기 연속골\n",
               "#EPL #바디 #축구", "Y"])
    ws.append(["일반", "", "", "https://www.example.com/news/2", "", "", "N"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3A5F")
    for col, w in zip("ABCDEFG", (8, 30, 60, 40, 30, 20, 9)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    g = wb.create_sheet("사용법")
    for line in [
        "한 줄 = 영상 하나. 첫 줄(제목 줄)은 지우지 마세요.",
        "분야: 일반 / 어린이 / 축구 (비우면 일반)",
        "제목: 비우면 AI 가 정합니다",
        "대본: 적으면 그 문장 그대로 읽습니다. 줄바꿈 = 장면 나눔 (4~7장면 권장, 60초 ≈ 300자)",
        "       비우면 '기사 링크'의 기사를 읽고 대본을 새로 씁니다",
        "기사 링크: 출처로 표기됩니다. 여러 개는 줄바꿈 또는 쉼표로 구분",
        "화면 문구: (선택) 장면마다 한 줄씩. 비우면 AI 가 정합니다",
        "해시태그: (선택) 예) #EPL #축구",
        "바로 제작: Y = 검토 없이 바로 영상 제작 / N(또는 빈칸) = ✅ 후보 검토에 올림",
        "※ 기사 문장을 그대로 베끼지 말고 직접 쓴 문장으로 적어 주세요 (저작권).",
    ]:
        g.append([line])
    g.column_dimensions["A"].width = 100
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# ---------------------------------------------------------------- 읽기
def _cell(v) -> str:
    return "" if v is None else str(v).strip()


def read_rows(path: Path) -> list[dict]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        text = path.read_bytes()
        for enc in ("utf-8-sig", "cp949"):
            try:
                raw = list(csv.reader(text.decode(enc).splitlines()))
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("CSV 파일의 글자 인코딩을 읽을 수 없습니다 (UTF-8 또는 CP949 로 저장해 주세요)")
    else:
        from .tools import ensure_package
        ensure_package("openpyxl", "openpyxl")
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb["영상목록"] if "영상목록" in wb.sheetnames else wb.worksheets[0]
        raw = [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
    if not raw:
        return []
    header = [h.replace(" ", "") for h in (_cell(x) for x in raw[0])]
    idx = {name: header.index(name.replace(" ", "")) for name in COLUMNS if name.replace(" ", "") in header}
    if "대본" not in idx and "기사링크" not in {k.replace(" ", "") for k in idx}:
        raise ValueError("첫 줄에 '대본' 또는 '기사 링크' 열이 없습니다. 제어판에서 받은 엑셀 양식을 사용해 주세요.")
    rows = []
    for n, r in enumerate(raw[1:], start=2):
        get = lambda k: _cell(r[idx[k]]) if k in idx and idx[k] < len(r) else ""  # noqa: E731
        row = {"row": n, "profile": PROFILE_KO.get(get("분야").lower() if get("분야").isascii() else get("분야"), None),
               "title": get("제목"), "script": get("대본"), "links": _links(get("기사 링크")),
               "labels": [x.strip() for x in get("화면 문구").splitlines() if x.strip()],
               "hashtags": [h if h.startswith("#") else "#" + h for h in re.split(r"[\s,]+", get("해시태그")) if h.strip("#")],
               "produce_now": get("바로 제작").upper() in ("Y", "YES", "O", "예", "네", "TRUE", "1")}
        if not row["script"] and not row["links"]:
            continue  # 빈 줄
        if row["profile"] is None:
            row["error"] = f"{n}번째 줄: 분야 '{get('분야')}' 를 알 수 없습니다 (일반/어린이/축구/일본)"
        rows.append(row)
    return rows


def _links(text: str) -> list[str]:
    return [u for u in re.split(r"[\s,]+", text or "") if u.startswith("http")][:5]


# ---------------------------------------------------------------- 장면 나누기
def split_scenes(script: str, max_scenes: int = 7) -> list[str]:
    """줄바꿈이 있으면 줄 = 장면, 없으면 문장 단위로 4~7장면."""
    lines = [x.strip() for x in re.split(r"\n+", script.strip()) if x.strip()]
    if len(lines) >= 2:
        while len(lines) > max_scenes:  # 너무 많으면 가장 짧은 이웃끼리 합침
            i = min(range(len(lines) - 1), key=lambda k: len(lines[k]) + len(lines[k + 1]))
            lines[i:i + 2] = [lines[i] + " " + lines[i + 1]]
        return lines
    sents = [s.strip() for s in re.split(r"(?<=[.?!。])\s+|(?<=[다요까죠])\.\s*", script.strip()) if s.strip()]
    sents = [s if s.endswith((".", "?", "!")) else s + "." for s in sents]
    if len(sents) <= 4:
        return sents
    total = sum(len(x) for x in sents)
    n = min(max(round(total / 55), 4), max_scenes, len(sents))   # 장면당 약 55자(10초 안팎)
    target = total / n
    scenes, buf = [], ""
    for k, s in enumerate(sents):
        remaining_sents = len(sents) - k
        remaining_slots = n - len(scenes)
        if buf and (len(buf) >= target * 0.8 or remaining_sents < remaining_slots) and remaining_slots > 1:
            scenes.append(buf.strip())
            buf = ""
        buf += " " + s
    if buf.strip():
        scenes.append(buf.strip())
    return scenes


def plan_visuals(llm, narrations: list[str], title: str, profile: str, articles: list[dict]) -> dict:
    """AI 에게 장면별 화면만 정하게 함 (내레이션은 그대로). 실패하면 간단한 기본값."""
    prompt = load_prompt("plan_scenes", profile={"general": "일반", "kids": "어린이", "soccer": "축구",
                                         "japan": "일본 (on_screen_text·title·hashtags 는 일본어로)"}[profile],
                         title=title or "(없음 — 정해 줘)",
                         articles=" / ".join(a.get("title", "") for a in articles if a.get("title")) or "-",
                         scenes="\n".join(f"{i + 1}. {t}" for i, t in enumerate(narrations)))
    try:
        data, _ = llm.complete_json(prompt, schema=PLAN_SCHEMA)
        return data
    except Exception as e:  # noqa: BLE001
        from .costs import BudgetExceeded
        if isinstance(e, BudgetExceeded):
            raise
        log.warning("장면 화면 정하기 실패(%s) → 기본값 사용", e)
        return {"title": title, "hashtags": [], "scenes": []}


def build_script(row: dict, plan: dict, narrations: list[str], cps: float, sources: list[str]) -> dict:
    from .writing.script_writer import normalize_script
    by_idx = {s.get("idx"): s for s in plan.get("scenes", [])}
    scenes = []
    for i, text in enumerate(narrations, start=1):
        p = by_idx.get(i, {})
        label = row["labels"][i - 1] if i - 1 < len(row["labels"]) else p.get("on_screen_text", "")
        scenes.append({"idx": i, "narration": text,                      # 사용자 문장 그대로
                       "on_screen_text": label or text[:16],
                       "visual_query": p.get("visual_query", ""), "visual_subject": p.get("visual_subject", ""),
                       "seconds": 0})
    script = {"title": row["title"] or plan.get("title") or narrations[0][:30],
              "hashtags": row["hashtags"] or plan.get("hashtags", []), "estimated_seconds": 0, "scenes": scenes,
              "sources": sources, "risk_notes": "사용자 작성 대본 (엑셀)", "user_written": True}
    return normalize_script(script, "", cps, set(sources))


# ---------------------------------------------------------------- 실행
def import_excel(path: Path, settings=None, fetch=None, searcher=None, produce: bool = True) -> dict:
    """엑셀 → 대본(검토 대기 또는 승인). 결과 요약 dict 반환. 바로 제작 대상은 'produce' 목록.

    episodes·scenes 시트가 있는 작업시트형 엑셀이면 그 구조대로 읽는다 (produce=False 면 전부 검토 대기)."""
    if is_episode_book(path):
        return import_episodes(path, settings, produce=produce)
    from .analysis.article import ArticleError, fetch_article
    from .config import get_settings
    from .context import RunContext
    from .models import Script, Topic
    from .pipeline import next_batch, run_from_urls
    from .writing.fact_checker import rule_flags
    from .writing.script_writer import source_details
    base = settings or get_settings()
    fetch = fetch or fetch_article
    rows = read_rows(path)
    out = {"rows": len(rows), "scripts": [], "produce": [], "errors": [], "runs": []}
    groups: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("error"):
            out["errors"].append(r["error"])
            continue
        groups.setdefault(r["profile"], []).append(r)
    for profile, items in groups.items():
        link_only = [r for r in items if not r["script"]]
        written = [r for r in items if r["script"]]
        if written:
            name = next_batch(base, profile=profile, suffix="excel")
            out["runs"].append(name)
            with RunContext(name, base) as ctx:
                s = ctx.settings
                for r in written:
                    articles = []
                    for u in r["links"]:
                        try:
                            a = fetch(u)
                            articles.append({"url": u, "title": a.get("title", ""), "publisher": a.get("publisher", ""),
                                             "published": a.get("published", ""), "images": a.get("images", [])[:6],
                                             "image_license": a.get("image_license", "")})
                        except (ArticleError, ValueError, OSError) as e:
                            from .analysis.research import publisher_of
                            articles.append({"url": u, "title": "", "publisher": publisher_of(u)})
                            log.warning("%d번째 줄 기사 열기 실패(출처로만 표기): %s", r["row"], e)
                    research = {"sources": [{"url": a["url"], "title": a["title"], "publisher": a["publisher"],
                                             "published_date": a.get("published", ""), "facts": []} for a in articles],
                                "articles": [a for a in articles if "images" in a], "confidence": "user",
                                "user_written": True}
                    narrations = split_scenes(r["script"])
                    plan = plan_visuals(ctx.llm, narrations, r["title"], profile, articles)
                    script = build_script(r, plan, narrations, s.script.chars_per_second, [a["url"] for a in articles])
                    key = "xl-" + hashlib.sha1(f"{r['row']}{r['script'][:50]}".encode()).hexdigest()[:8]
                    script["topic_id"] = key
                    script["source_details"] = source_details(script, research)
                    flags = sorted({f["type"] for f in rule_flags(" ".join(x["narration"] for x in script["scenes"]))})
                    if script["estimated_seconds"] > s.script.max_seconds * s.production.max_tts_speed:
                        flags.append("length")
                    t = Topic(run_id=ctx.run.id, key=key, title=script["title"], summary="엑셀로 입력", score=100 - r["row"],
                              research=research, confidence="user", status="checked")
                    ctx.session.add(t)
                    ctx.session.flush()
                    status = "approved" if r["produce_now"] else "pending_review"
                    row = Script(topic_id=t.id, version=1, json=script, char_count=script["char_count"],
                                 est_seconds=script["estimated_seconds"], risk_flags=flags, approval_status=status,
                                 reviewer_note="엑셀 입력" + (" · 바로 제작" if r["produce_now"] else ""))
                    ctx.session.add(row)
                    ctx.session.commit()
                    out["scripts"].append({"row": r["row"], "id": row.id, "title": script["title"],
                                           "seconds": script["estimated_seconds"], "flags": flags, "status": status})
                    if r["produce_now"]:
                        out["produce"].append(row.id)
                ctx.set_status("pending_review")
        if link_only:  # 대본 없이 링크만 → 기사 읽고 대본 새로 쓰기 (줄마다)
            for r in link_only:
                try:
                    name = run_from_urls(r["links"], profile=profile, settings=base, fetch=fetch, searcher=searcher)
                    out["runs"].append(name)
                    out["scripts"].append({"row": r["row"], "title": "(기사로 새로 쓴 대본)", "status": "pending_review",
                                           "run": name})
                    if r["produce_now"]:
                        from .models import Topic as T, session_scope
                        sess = session_scope(base.db_url)
                        from .models import Run
                        run = sess.query(Run).filter_by(date=name).one()
                        for t in sess.query(T).filter_by(run_id=run.id):
                            sc = max(t.scripts, key=lambda x: x.version) if t.scripts else None
                            if sc and sc.approval_status == "pending_review":
                                sc.approval_status = "approved"
                                out["produce"].append(sc.id)
                        sess.commit()
                        sess.close()
                except Exception as e:  # noqa: BLE001
                    out["errors"].append(f"{r['row']}번째 줄: {e}")
    return out


def summary_text(res: dict) -> str:
    lines = [f"엑셀 {res['rows']}{'편' if res.get('skipped') is not None else '줄'} → 대본 {len(res['scripts'])}개 "
             f"(바로 제작 {len(res['produce'])}개)"]
    for s in res["scripts"]:
        extra = f" · {s['seconds']:.0f}초" if s.get("seconds") else ""
        flags = f" · ⚠️ {', '.join(s['flags'])}" if s.get("flags") else ""
        where = s["row"] if isinstance(s["row"], str) else f"{s['row']}번째 줄"
        lines.append(f"- {where}: {s['title']}{extra} · {'바로 제작' if s['status'] == 'approved' else '검토 대기'}{flags}")
        if s.get("caution"):
            lines.append(f"    주의: {s['caution']}")
    if res.get("skipped"):
        lines.append(f"- 건너뜀(status 가 '대본완료'가 아님): {', '.join(res['skipped'])}")
    for e in res["errors"]:
        lines.append(f"- ❌ {e}")
    if any("length" in (s.get("flags") or []) for s in res["scripts"]):
        lines.append("※ 'length' 표시 대본은 60초를 넘어 제작이 실패할 수 있습니다. 대본을 줄여 주세요 (60초 ≈ 300자).")
    return "\n".join(lines)


# ---------------------------------------------------------------- 작업시트형 엑셀 (episodes·scenes·facts·references)
EP_READY = {"대본완료", ""}
CATEGORY_PROFILE = {"축구": "soccer", "스포츠·축구": "soccer", "어린이": "kids", "키즈": "kids", "일본": "japan",
                    "일본어": "japan"}
STOCK_TYPES = {"stock_video", "stock_image"}


def is_episode_book(path: Path) -> bool:
    path = Path(path)
    if path.suffix.lower() != ".xlsx":
        return False
    from .tools import ensure_package
    ensure_package("openpyxl", "openpyxl")
    from openpyxl import load_workbook
    names = {n.lower() for n in load_workbook(path, read_only=True).sheetnames}
    return {"episodes", "scenes"} <= names


def _sheet_dicts(wb, name: str) -> list[dict]:
    ws = next((wb[n] for n in wb.sheetnames if n.lower() == name), None)
    if ws is None:
        return []
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    head = [_cell(h).lower() for h in rows[0]]
    return [{h: _cell(v) for h, v in zip(head, r) if h} for r in rows[1:] if any(v is not None for v in r)]


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def read_episodes(path: Path) -> list[dict]:
    """episodes 시트 1행 = 영상 1편, scenes 시트의 같은 episode_id 행을 scene_order 순으로."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    scenes, facts, refs = _sheet_dicts(wb, "scenes"), _sheet_dicts(wb, "facts"), _sheet_dicts(wb, "references")
    out = []
    for e in _sheet_dicts(wb, "episodes"):
        eid = e.get("episode_id", "")
        if not eid:
            continue
        sc = sorted((s for s in scenes if s.get("episode_id") == eid), key=lambda s: _num(s.get("scene_order"), 99))
        ep = {"id": eid, "title": e.get("title", ""), "hook": e.get("hook_caption", ""),
              "category": e.get("category", ""), "profile": CATEGORY_PROFILE.get(e.get("category", ""), "general"),
              "hashtags": [h if h.startswith("#") else "#" + h
                           for h in re.split(r"[\s,]+", e.get("hashtags", "")) if h.strip("#")],
              "next_teaser": e.get("next_teaser", ""), "caution": e.get("caution", ""),
              "status": e.get("status", ""), "target_sec": _num(e.get("target_sec")),
              "scenes": [], "facts": [], "refs": []}
        for s in sc:
            if not s.get("narration"):
                continue
            dur = _num(s.get("end_sec")) - _num(s.get("start_sec"))
            ep["scenes"].append({"scene_id": s.get("scene_id", ""), "narration": s["narration"],
                                 "caption": s.get("caption", ""), "visual": s.get("visual", ""),
                                 "asset_type": s.get("asset_type", "").lower(), "asset_query": s.get("asset_query", ""),
                                 "asset_file": s.get("asset_file", ""), "planned_sec": dur if dur > 0 else 0})
        ep["facts"] = [{"fact": f.get("fact", ""), "url": f.get("source_url", "")}
                       for f in facts if f.get("episode_id") == eid and f.get("fact")]
        ep["refs"] = [r for r in refs if r.get("episode_id") == eid]
        if not ep["scenes"]:
            ep["error"] = f"{eid}: scenes 시트에 대본(narration)이 없습니다"
        out.append(ep)
    return out


def episode_script(ep: dict, plan: dict, cps: float) -> dict:
    """작업시트 → 대본 JSON. 내레이션·자막(caption)은 그대로, 화면 소스만 asset_type 에 맞게."""
    from .writing.script_writer import normalize_script
    by_idx = {s.get("idx"): s for s in plan.get("scenes", [])}
    scenes = []
    for i, s in enumerate(ep["scenes"], start=1):
        p = by_idx.get(i, {})
        kind = s["asset_type"]
        q = s["asset_query"]
        scene = {"idx": i, "narration": s["narration"], "on_screen_text": s["caption"] or p.get("on_screen_text", ""),
                 "visual_query": q, "visual_subject": "", "seconds": 0, "scene_id": s["scene_id"],
                 "asset_type": kind, "visual_note": s["visual"], "planned_sec": s["planned_sec"]}
        if s["asset_file"] and Path(s["asset_file"]).exists():
            scene["user_image"] = s["asset_file"]            # 직접 준비한 그림·영상 (권리 보유)
        elif kind == "text_card" or (kind in {"graphic", "illustration"} and not q):
            scene["card"] = True                                 # 큰 자막 카드 (만들 수 없는 그래픽은 카드로)
        elif kind in STOCK_TYPES or not kind:
            alt = p.get("visual_query", "")
            scene["visual_query"] = " | ".join(x for x in (q, alt) if x)
            scene["visual_subject"] = p.get("visual_subject", "")
        if kind == "stock_image":
            scene["photo_only"] = True
        scenes.append(scene)
    urls = list(dict.fromkeys(f["url"] for f in ep["facts"] if f["url"].startswith("http")))
    notes = "작업시트 입력 (엑셀)" + (f" · 주의: {ep['caution']}" if ep["caution"] else "")
    script = {"title": ep["title"] or ep["hook"], "hook": ep["hook"], "hashtags": ep["hashtags"],
              "estimated_seconds": 0, "scenes": scenes, "sources": urls, "risk_notes": notes,
              "user_written": True, "episode_id": ep["id"], "next_teaser": ep["next_teaser"],
              "caution": ep["caution"], "target_sec": ep["target_sec"]}
    return normalize_script(script, "", cps, set(urls))


def import_episodes(path: Path, settings=None, produce: bool = True) -> dict:
    from .config import get_settings
    from .context import RunContext
    from .models import Script, Topic
    from .pipeline import next_batch
    from .analysis.research import publisher_of
    from .writing.fact_checker import rule_flags
    from .writing.script_writer import source_details
    base = settings or get_settings()
    eps = read_episodes(path)
    out = {"rows": len(eps), "scripts": [], "produce": [], "errors": [], "runs": [], "skipped": []}
    groups: dict[str, list[dict]] = {}
    for ep in eps:
        if ep.get("error"):
            out["errors"].append(ep["error"])
        elif ep["status"] not in EP_READY:
            out["skipped"].append(f"{ep['id']} (status '{ep['status']}')")
        else:
            groups.setdefault(ep["profile"], []).append(ep)
    for profile, items in groups.items():
        name = next_batch(base, profile=profile, suffix="excel")
        out["runs"].append(name)
        with RunContext(name, base) as ctx:
            s = ctx.settings
            for ep in items:
                by_url: dict[str, list[str]] = {}
                for f in ep["facts"]:
                    by_url.setdefault(f["url"], []).append(f["fact"])
                research = {"sources": [{"url": u, "title": "", "publisher": publisher_of(u), "published_date": "",
                                         "facts": fs} for u, fs in by_url.items() if u.startswith("http")],
                            "key_facts": [f["fact"] for f in ep["facts"]], "articles": [], "confidence": "user",
                            "user_written": True}
                need_plan = any(sc["asset_type"] in STOCK_TYPES or not sc["asset_type"] for sc in ep["scenes"])
                plan = plan_visuals(ctx.llm, [sc["narration"] for sc in ep["scenes"]], ep["title"], profile,
                                    []) if need_plan else {"scenes": []}
                script = episode_script(ep, plan, s.script.chars_per_second)
                key = "xl-" + ep["id"].lower()
                script["topic_id"] = key
                script["source_details"] = source_details(script, research)
                flags = sorted({f["type"] for f in rule_flags(" ".join(x["narration"] for x in script["scenes"]))})
                if script["estimated_seconds"] > s.script.max_seconds * s.production.max_tts_speed:
                    flags.append("length")
                go = produce and not flags
                t = Topic(run_id=ctx.run.id, key=key, title=script["title"], summary=ep["hook"] or "엑셀 작업시트",
                          score=100, research=research, confidence="user", status="checked")
                ctx.session.add(t)
                ctx.session.flush()
                row = Script(topic_id=t.id, version=1, json=script, char_count=script["char_count"],
                             est_seconds=script["estimated_seconds"], risk_flags=flags,
                             approval_status="approved" if go else "pending_review",
                             reviewer_note=f"엑셀 {ep['id']}" + (f" · 주의: {ep['caution']}" if ep["caution"] else ""))
                ctx.session.add(row)
                ctx.session.commit()
                out["scripts"].append({"row": ep["id"], "id": row.id, "title": script["title"],
                                       "seconds": script["estimated_seconds"], "flags": flags,
                                       "status": row.approval_status, "caution": ep["caution"]})
                if go:
                    out["produce"].append(row.id)
            ctx.set_status("pending_review")
    return out
