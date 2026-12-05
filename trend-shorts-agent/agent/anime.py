"""📺 애니 잡학 시리즈 + 🎞 인용 클립.

1) 작품 이름 → 위키백과(일본어·영어)를 읽고 15~20편 기획표 (등장인물·명장면·뒷이야기)
2) 편마다 ⚡ 결과 먼저 쇼츠 대본 (위키백과 사실만) → 영상
   화면: 애니 그림은 쓰지 않는다. 큰 자막·이모지 화면·숫자 카드·일반 스톡 사진(검색어에 작품·캐릭터 없음)
3) 🎞 인용 클립 (선택): 제작자가 **직접 합법적으로 준비한** 클립을 올린 편에만,
   일본 저작권법 제32조(引用) 요건에 맞춰 넣는다:
   · 클립 하나 최대 3초, 영상 전체의 20% 이하  · 화면을 꽉 채우지 않고 액자 안 + 「引用」 표시 + 출처
   · 원래 소리는 빼고 해설이 계속 흐름  · 설명란에 출처 자동 표기
   프로그램은 애니 영상을 인터넷에서 받거나 DVD 에서 뽑지 않는다 (약관·법 위반).
   ⚠️ 요건을 지켜도 YouTube Content ID 가 자동으로 잡을 수 있다 → 처음 몇 편은 비공개로 확인.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path

from .config import load_prompt

log = logging.getLogger(__name__)

QUOTE_MAX_SEC = 3.0       # 인용 클립 하나 최대 길이
QUOTE_MAX_SHARE = 0.20    # 영상 전체에서 인용 비율 상한
CLIP_EXT = (".mp4", ".mov", ".webm", ".m4v", ".mkv")

SERIES_SCHEMA = {
    "type": "object",
    "properties": {
        "work_ja": {"type": "string"}, "work_ko": {"type": "string"}, "summary_ko": {"type": "string"},
        "episodes": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "title_ko": {"type": "string"},
                           "kind": {"type": "string", "enum": ["character", "scene", "trivia"]},
                           "hook": {"type": "string"}, "hook_ko": {"type": "string"}, "angle": {"type": "string"},
                           "quote_hint": {"type": "string"}, "spoiler": {"type": "boolean"}},
            "required": ["title", "title_ko", "kind", "hook", "hook_ko", "angle", "quote_hint", "spoiler"],
            "additionalProperties": False}},
    },
    "required": ["work_ja", "work_ko", "summary_ko", "episodes"],
    "additionalProperties": False,
}
KIND_KO = {"character": "등장인물", "scene": "명장면", "trivia": "뒷이야기"}


def slugify(work: str) -> str:
    return re.sub(r"[^\w]+", "_", work.strip()).strip("_")[:40] or "anime"


def series_dir(settings, slug: str) -> Path:
    return Path(settings.data_dir) / "anime" / slug


def list_series(settings) -> list[dict]:
    root = Path(settings.data_dir) / "anime"
    out = []
    for p in sorted(root.glob("*/series.json")) if root.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            continue
    return out


def load_series(settings, slug: str) -> dict:
    return json.loads((series_dir(settings, slug) / "series.json").read_text(encoding="utf-8"))


def save_series(settings, series: dict) -> Path:
    d = series_dir(settings, series["slug"])
    d.mkdir(parents=True, exist_ok=True)
    p = d / "series.json"
    p.write_text(json.dumps(series, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _wiki_info(pages: list[dict], limit: int = 6000) -> str:
    return "\n\n".join(f"[위키백과 {p['lang']}: {p['title']}] {p['url']}\n{p['text'][:limit]}" for p in pages)


def plan_series(work: str, lang: str = "ja", n: int = 18, settings=None, wiki=None, llm=None) -> dict:
    """작품 이름 → 기획표 (data/anime/<slug>/series.json)."""
    from .classics import WikiClient, gather_sources
    from .config import get_settings
    s = settings or get_settings()
    wiki = wiki or WikiClient()
    pages = gather_sources(wiki, "", work) if re.search(r"[぀-ヿ一-鿿]", work) else gather_sources(wiki, work, work)
    if llm is None:
        from .llm import make_llm
        llm = make_llm(s)
    n = min(max(int(n), 5), 25)
    data, _ = llm.complete_json(load_prompt("anime_series_plan", work=work, n=n, info=_wiki_info(pages),
                                            language="일본어" if lang == "ja" else "한국어"), schema=SERIES_SCHEMA)
    eps = [e for e in data.get("episodes", []) if e.get("title")][:n]
    eps.sort(key=lambda e: bool(e.get("spoiler")))            # 결말(스포일러) 편은 뒤로
    for i, e in enumerate(eps, 1):
        e["idx"] = i
    title = data.get("work_ja") or work
    series = {"slug": slugify(work), "work": work, "work_ja": title, "work_ko": data.get("work_ko", ""),
              "summary_ko": data.get("summary_ko", ""), "lang": lang, "episodes": eps,
              "credit": f"『{title}』", "sources": [{"url": p["url"], "title": p["title"], "lang": p["lang"]} for p in pages],
              "created": datetime.now().isoformat(timespec="seconds")}
    old = series_dir(s, series["slug"]) / "series.json"
    if old.exists():   # 다시 기획해도 제작자가 적은 출처 표기는 유지
        try:
            series["credit"] = json.loads(old.read_text(encoding="utf-8")).get("credit") or series["credit"]
        except Exception:  # noqa: BLE001
            pass
    save_series(s, series)
    log.info("기획표: %s %d편", title, len(eps))
    return series


# ---------------------------------------------------------------- 인용 클립
def clips_dir(settings, slug: str) -> Path:
    return series_dir(settings, slug) / "clips"


def episode_clips(settings, slug: str, idx: int) -> list[Path]:
    d = clips_dir(settings, slug)
    return sorted(p for p in d.glob(f"ep{idx:02d}_*") if p.suffix.lower() in CLIP_EXT) if d.exists() else []


def save_clip(settings, slug: str, idx: int, name: str, data: bytes) -> Path:
    d = clips_dir(settings, slug)
    d.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.\-]+", "_", Path(name).name)
    p = d / f"ep{idx:02d}_{safe}"
    p.write_bytes(data)
    return p


def assign_quotes(scenes: list[dict], clips: list[Path], est_seconds: float, credit: str) -> list[dict]:
    """인용 클립을 장면에 배정: AI 가 quote=true 로 고른 장면 → 없으면 이모지 아닌 장면 순.
    영상 길이의 20% 이하 (클립 하나 3초)."""
    if not clips:
        for sc in scenes:
            sc.pop("quote_clip", None)
        return scenes
    allowed = max(1, int(est_seconds * QUOTE_MAX_SHARE // QUOTE_MAX_SEC))
    want = [sc for sc in scenes if sc.get("quote") and not sc.get("emoji")]
    want += [sc for sc in scenes if not sc.get("emoji") and sc not in want]
    for sc, clip in zip(want[:min(allowed, len(clips))], clips):
        sc["quote_clip"] = {"path": str(clip), "credit": credit}
    return scenes


def quote_media(clip: Path, credit: str, duration: float, size: tuple[int, int], out: Path, font_path: str = "",
                caption: str = "", lang: str = "ja") -> dict:
    """인용 장면 화면: 검은 바탕 액자 안에 클립(최대 3초, 소리 없음) + 「引用」·출처 표시, 이후는 문구 화면."""
    from PIL import Image, ImageDraw
    from .production.composer import probe, run_ffmpeg
    from .production.visuals import font
    w, h = size
    try:
        clip_len = float(probe(clip).get("duration") or QUOTE_MAX_SEC)
    except Exception:  # noqa: BLE001
        clip_len = QUOTE_MAX_SEC
    L = round(max(0.5, min(QUOTE_MAX_SEC, clip_len, duration)), 2)
    vertical = h > w
    bw = int(w * (0.86 if vertical else 0.66)) // 2 * 2
    bh = int(bw * 9 / 16) // 2 * 2
    bx, by = (w - bw) // 2, int(h * (0.36 if vertical else 0.16))
    u = min(w, h) / 1080
    # 바탕 (클립이 끝난 뒤에도 보임): 검정 + 장면 문구
    bg = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(bg)
    if caption:
        f = font(int(86 * u), font_path)
        tw = d.textlength(caption, font=f)
        d.text(((w - tw) / 2, by + bh / 2 - 50 * u), caption, font=f, fill="white", stroke_width=4, stroke_fill="black")
    bgp = out.with_name(out.stem + "_bg.png")
    bg.save(bgp)
    # 「引用」 표시 + 출처 (클립이 나오는 동안만)
    lab = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(lab)
    d.rectangle((bx - 6, by - 6, bx + bw + 5, by + bh + 5), outline=(255, 255, 255), width=max(2, int(4 * u)))
    tag = "引用" if lang == "ja" else "인용"
    ft = font(int(44 * u), font_path)
    tw = d.textlength(tag, font=ft)
    d.rectangle((bx, by - 70 * u, bx + tw + 36 * u, by - 10 * u), fill=(232, 50, 60))
    d.text((bx + 18 * u, by - 66 * u), tag, font=ft, fill="white")
    fc_ = font(int(32 * u), font_path)
    src = (credit or "").strip()
    d.text((bx, by + bh + 18 * u), (src + (" より" if lang == "ja" else " 중에서")) if src else "", font=fc_,
           fill=(230, 230, 230))
    labp = out.with_name(out.stem + "_label.png")
    lab.save(labp)
    fc = (f"[1:v]trim=0:{L},setpts=PTS-STARTPTS,scale={bw}:{bh}:force_original_aspect_ratio=decrease,"
          f"pad={bw}:{bh}:(ow-iw)/2:(oh-ih)/2:black,setsar=1[c];"
          f"[0:v][c]overlay={bx}:{by}:eof_action=pass:enable='lt(t,{L})'[a];"
          f"[a][2:v]overlay=0:0:enable='lt(t,{L})',format=yuv420p[v]")
    run_ffmpeg(["-loop", "1", "-i", str(bgp), "-i", str(clip), "-loop", "1", "-i", str(labp), "-filter_complex", fc,
                "-map", "[v]", "-an", "-t", f"{duration:.2f}", "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "20", str(out)])
    return {"source": "quote", "kind": "video", "path": str(out), "credit": src, "quote_seconds": L,
            "title": clip.name, "license": "引用 (著作権法第32条) — 제작자가 준비한 클립"}


# ---------------------------------------------------------------- 편 만들기
def made_episodes(settings, slug: str) -> set[int]:
    from .models import Topic, session_scope
    try:
        with session_scope(settings.db_url) as ses:
            keys = [t.key for t in ses.query(Topic).filter(Topic.key.like(f"anime-{slug}-%"))]
    except Exception:  # noqa: BLE001
        return set()
    return {int(k.rsplit("-", 1)[1]) for k in keys if k.rsplit("-", 1)[1].isdigit()}


def next_episode(settings, slug: str) -> int | None:
    done = made_episodes(settings, slug)
    for e in load_series(settings, slug)["episodes"]:
        if e["idx"] not in done:
            return e["idx"]
    return None


def make_episode(slug: str, idx: int, settings=None, wiki=None, llm=None, produce_now: bool = True) -> dict:
    """기획표의 한 편 → ⚡ 결과 먼저 쇼츠 대본 (+ 인용 클립이 있으면 배정) → 바로 제작 또는 검토 대기."""
    from . import hook as H
    from .classics import WikiClient, gather_sources
    from .config import get_settings
    from .context import RunContext
    from .models import Script, Topic
    from .pipeline import next_batch
    from .writing.script_writer import SCRIPT_SCHEMA_JA, normalize_script, source_details
    base = settings or get_settings()
    series = load_series(base, slug)
    ep = next(e for e in series["episodes"] if e["idx"] == idx)
    lang = series.get("lang", "ja")
    wiki = wiki or WikiClient()
    name = next_batch(base, profile="japan" if lang == "ja" else "general", suffix="anime")
    with RunContext(name, base, llm=llm) as ctx:
        s = ctx.settings
        pages = gather_sources(wiki, "", series["work_ja"]) if lang == "ja" or re.search(r"[぀-ヿ]", series["work_ja"]) \
            else gather_sources(wiki, series["work"], series["work_ja"])
        target = H.target_chars(s)
        schema = H.extend_schema(SCRIPT_SCHEMA_JA)
        schema["properties"]["scenes"]["items"]["properties"]["quote"] = {"type": "boolean"}
        schema["properties"]["scenes"]["items"]["required"].append("quote")
        prompt = load_prompt("anime_episode", work=series["work_ja"], idx=idx, title=ep["title"],
                             kind=KIND_KO.get(ep.get("kind"), ep.get("kind", "")), hook=ep.get("hook", ""),
                             angle=ep.get("angle", ""), info=_wiki_info(pages, 5000),
                             language="일본어" if lang == "ja" else "한국어",
                             tone="です・ます調" if lang == "ja" else "해요체(~해요, ~이에요)")
        prompt += H.rules(lang, s.script.hook_seconds, target)
        data, _ = ctx.llm.complete_json(prompt, schema=schema)
        data = H.finish_script(data)
        sources = [p["url"] for p in pages]
        for sc in data.get("scenes", []):
            sc["visual_subject"] = ""           # 인물·작품 이름으로 사진 검색 안 함 (애니 그림이 섞이지 않게)
            sc["photo_only"] = True
        data["sources"] = sources
        data["risk_notes"] = f"애니 잡학 「{series['work_ja']}」 {idx}편" + (" · ⚠️ 결말 포함" if ep.get("spoiler") else "")
        topic_key = f"anime-{slug}-{idx}"
        script = normalize_script(data, topic_key, s.script.chars_per_second, set(sources))
        script["hook"] = True
        script["anime"] = {"slug": slug, "idx": idx, "work": series["work_ja"], "kind": ep.get("kind")}
        script["edit"] = {"transitions": True, "xfade": 0.35, "tail": 0.8, "loudness": -15.0, "notes": True}
        clips = episode_clips(base, slug, idx)
        assign_quotes(script["scenes"], clips, script["estimated_seconds"], series.get("credit", ""))
        research = {"sources": [{"url": p["url"], "title": p["title"], "publisher": "Wikipedia", "published_date": "",
                                 "facts": []} for p in pages], "articles": [], "confidence": "user"}
        script["source_details"] = source_details(script, research)
        flags = ["quote_clip"] if any(sc.get("quote_clip") for sc in script["scenes"]) else []
        t = Topic(run_id=ctx.run.id, key=topic_key, title=f"{series['work_ja']} #{idx} {ep['title']}",
                  summary=script.get("summary_ko", ""), score=100, research=research, confidence="user",
                  status="checked")
        ctx.session.add(t)
        ctx.session.flush()
        go = produce_now
        row = Script(topic_id=t.id, version=1, json=script, char_count=script["char_count"],
                     est_seconds=script["estimated_seconds"], risk_flags=flags,
                     approval_status="approved" if go else "pending_review",
                     reviewer_note=f"📺 애니 잡학 {idx}편" + (" · 🎞 인용 클립" if flags else ""))
        ctx.session.add(row)
        ctx.set_status("pending_review")
        ctx.session.commit()
        return {"run": name, "script_id": row.id, "title": script["title"], "title_ko": script.get("title_ko", ""),
                "seconds": script["estimated_seconds"], "approved": go, "quotes": len([1 for sc in script["scenes"]
                                                                                     if sc.get("quote_clip")])}
