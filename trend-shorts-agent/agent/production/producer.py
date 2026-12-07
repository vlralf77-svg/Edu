"""Step 7. 승인된 대본 1개 → final.mp4 + meta.json."""
from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import soundfile as sf
from sqlalchemy import select

from ..models import BgmSeed, Production, Script
from ..notify import notify
from . import composer
from .bgm import generator, library
from .bgm.mood import analyze_mood
from .delivery import summary as tone_summary
from .fonts import find_font, family_name
from .subtitles import build_cues, write_ass, write_srt
from .tts.base import TTSResult, Word, get_provider, to_wav, wav_duration
from ..config import youtube_category
from .visuals import VisualFetcher, cta_overlay, source_credit, style_overlay, title_overlay  # noqa: F401

log = logging.getLogger(__name__)
SCENE_GAP = 0.25   # 장면 사이 숨 고르기
TAIL = 0.6         # 마지막 장면 뒤 여운


def describe_error(e: BaseException) -> str:
    """사람이 원인을 알 수 있게: 못 찾은 파일·프로그램 이름과 어느 코드에서 났는지."""
    import traceback
    msg = f"{type(e).__name__}: {e}"
    if isinstance(e, FileNotFoundError):
        target = e.filename or ""
        if not target and isinstance(e.args, tuple):
            target = next((str(a) for a in e.args if isinstance(a, str) and ("\\" in a or "/" in a)), "")
        msg += f"\n못 찾은 대상: {target or '(알 수 없음)'}"
        frames = [f for f in traceback.extract_tb(e.__traceback__) if "agent" in f.filename]
        if frames:
            f = frames[-1]
            msg += f"\n발생 위치: {f.filename.split('agent')[-1]}:{f.lineno} — {f.line}"
        if "subprocess" in "".join(traceback.format_tb(e.__traceback__)):
            msg += "\n→ 외부 프로그램 실행 실패입니다. 🩺 점검 화면에서 FFmpeg 상태를 확인하세요."
    from .. import __version__
    return msg + f"\n(프로그램 버전 {__version__})"


class ScriptTooLong(RuntimeError):
    pass


def _speed_adjust(results: list[TTSResult], speed: float, tmp_dir: Path) -> list[TTSResult]:
    """provider 가 속도 조절을 못 하면 atempo 로 후처리 (단어 타임스탬프도 같이 스케일)."""
    out = []
    for r in results:
        dst = tmp_dir / (r.audio_path.stem + "_fast.wav")
        to_wav(r.audio_path, dst, atempo=speed)
        out.append(TTSResult(dst, wav_duration(dst), [Word(w.text, w.start / speed, w.end / speed) for w in r.words],
                             r.chars))
    return out


def synthesize_scenes(ctx, scenes: list[dict], out_dir: Path, tts=None, tones: list[dict] | None = None) -> list[TTSResult]:
    """tones: 장면마다 🎙 분위기 말투 {speed, pitch, stability, style} (없으면 기본 말투)."""
    p = ctx.settings.production
    budget = ctx.settings.script.max_seconds
    tts = tts or get_provider(p.tts_provider, p.voice_id, model_id=p.elevenlabs_model, edge_voice=p.edge_voice,
                              chars_per_second=ctx.settings.script.chars_per_second)

    def run(speed: float) -> list[TTSResult]:
        res = []
        for i, sc in enumerate(scenes):
            tone = tones[i] if tones and i < len(tones) else None
            try:
                tts.tone = tone
            except AttributeError:
                pass
            k = tone["speed"] if tone and tts.supports_speed else 1.0
            r = tts.synthesize(sc["narration"], out_dir / f"tts_{sc['idx']:02d}.wav", speed=round(speed * k, 3))
            ctx.tracker.add(f"tts_chars:{tts.name}", r.chars)
            res.append(r)
        return res

    def total(rs):
        return sum(r.duration for r in rs) + SCENE_GAP * (len(rs) - 1) + TAIL

    results = run(1.0)
    t = total(results)
    if t > budget:
        need = t / (budget - 0.3)
        if need > p.max_tts_speed:
            raise ScriptTooLong(f"내레이션 {t:.1f}s — 말속도 {need:.2f}배가 필요해 상한({p.max_tts_speed})을 넘습니다. 대본 축약 필요")
        log.info("내레이션 %.1fs > %ds → 말속도 %.2f배", t, budget, need)
        results = run(need) if tts.supports_speed and tts.name != "dummy" else _speed_adjust(results, need, out_dir)
        if total(results) > budget:  # provider 가 요청 속도를 정확히 못 맞춘 경우 한 번 더 후처리
            results = _speed_adjust(results, total(results) / (budget - 0.3), out_dir)
    return results


def build_narration(results: list[TTSResult], out: Path, tail: float = TAIL) -> tuple[list[float], list[float], list[Word], float]:
    """장면 음성을 이어 붙이고 장면 시작/길이, 전체 단어 타임라인을 돌려준다. tail: 마지막 말 뒤 유지 시간."""
    chunks, starts, durs, words = [], [], [], []
    t = 0.0
    for i, r in enumerate(results):
        audio, sr = sf.read(str(r.audio_path), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        pad = tail if i == len(results) - 1 else SCENE_GAP
        seg = np.concatenate([audio, np.zeros(int(pad * sr), dtype=np.float32)])
        starts.append(t)
        durs.append(len(seg) / sr)
        words += [Word(w.text, w.start + t, w.end + t) for w in r.words]
        chunks.append(seg)
        t += len(seg) / sr
    sf.write(str(out), np.concatenate(chunks), 44100, subtype="PCM_16")
    return starts, durs, words, t


def recent_bgm_keys(session, days: int) -> set[str]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    return {r.key for r in session.scalars(select(BgmSeed).where(BgmSeed.used_at >= since))}


def script_mood(ctx, script: dict) -> dict:
    """대본 분위기 (배경음악·🎙 내레이션 말투에 같이 씀)."""
    try:
        llm = ctx.llm
    except Exception as e:  # API 키 없음 등 → 키워드 휴리스틱으로 대체
        log.warning("LLM 사용 불가(%s) → mood 휴리스틱", e)
        llm = None
    mood = analyze_mood(llm, script)
    from ..config import allowed_moods
    allowed = allowed_moods(ctx.settings)
    if allowed and mood["mood"] not in allowed:
        from .bgm.mood import clamp
        alt = ("calm" if mood["mood"] in ("sad", "news") else "funny") if ctx.settings.profile == "kids" else allowed[0]
        mood = clamp({**mood, "mood": alt, "reason": f"{ctx.settings.profile} — '{mood['mood']}' 대신 {alt}"})
    return mood


def make_bgm(ctx, script: dict, duration: float, out_dir: Path, mood: dict | None = None) -> tuple[Path | None, dict]:
    b = ctx.settings.bgm
    mood = mood or script_mood(ctx, script)
    (out_dir / "mood.json").write_text(json.dumps(mood, ensure_ascii=False, indent=2), encoding="utf-8")
    if mood["mood"] == "sad" and b.sad_disable:
        return None, {"type": "none", "reason": "sad 주제 — 설정에 따라 BGM 없음", "mood": mood}
    used = recent_bgm_keys(ctx.session, b.avoid_repeat_days)
    path, meta = None, {}
    if b.mode in ("library", "hybrid"):
        tracks, _rej = library.scan(ctx.settings.resolve(b.library_dir))
        tr = library.choose(tracks, mood["mood"], mood["tempo_bpm"], {k[6:] for k in used if k.startswith("track:")})
        if tr:
            path, meta = library.prepare(tr, duration, out_dir, b.fade_in_sec, b.fade_out_sec)
            ctx.session.add(BgmSeed(key=f"track:{tr.path}"))
        elif b.mode == "library":
            log.warning("라이브러리에 %s 분위기 곡이 없어 BGM 없이 진행", mood["mood"])
            return None, {"type": "none", "reason": "라이브러리에 맞는 곡 없음", "mood": mood}
    if path is None:
        seed = generator.seed_for(ctx.run_date, script.get("topic_id", ""))
        while f"seed:{seed}" in used:  # 같은 시드 재사용 금지
            seed = (seed + 7919) % 2**32
        path, meta = generator.generate_bgm(
            mood["mood"], duration, seed, out_dir, ctx.settings.resolve(b.soundfont), tempo_bpm=mood["tempo_bpm"],
            key=mood.get("key", ""), energy=mood.get("energy"), fade_in=b.fade_in_sec, fade_out=b.fade_out_sec)
        ctx.session.add(BgmSeed(key=f"seed:{seed}"))
    meta["mood_analysis"] = mood
    return path, meta


def article_images(script_row, mode: str, fetch=None) -> tuple[list[dict], str]:
    """대본의 조사 자료에서 기사 사진 목록과 (안 될 때) 이유.
    kogl_only: 공공누리 제1유형만 / preview: 전부 / off: 없음.
    예전에 만든 대본처럼 사진 정보가 없으면 기사 페이지를 지금 다시 열어 사진을 찾는다."""
    if mode == "off":
        return [], "설정에서 기사 사진 '사용 안 함'"
    research = (script_row.topic.research if script_row.topic else None) or {}
    articles = list(research.get("articles", []))
    if not articles:  # 기사 링크로 만든 예전 대본 / 출처 링크라도 있으면 원문으로 시도
        urls = [research.get("origin_article")] if research.get("origin_article") else []
        urls += [s["url"] for s in research.get("sources", []) if "news.google.com" not in s.get("url", "")]
        articles = [{"url": u, "publisher": ""} for u in dict.fromkeys(u for u in urls if u)][:3]
    if not articles:
        return [], ("본문을 열 수 있는 기사 링크가 없음 — 구글 뉴스 중계 주소만 있는 경우입니다. "
                    "⚙️ 설정에 네이버 검색 키를 넣거나 📰 기사 링크로 만들기를 쓰세요")
    if fetch is None:
        from ..analysis.article import fetch_article as fetch
    out, tried = [], 0
    for a in articles:
        if "images" not in a:
            tried += 1
            try:
                art = fetch(a["url"])
                a = {**a, "images": art.get("images", []), "image_license": art.get("image_license", ""),
                     "publisher": a.get("publisher") or art.get("publisher", "")}
            except Exception as e:  # noqa: BLE001
                log.warning("기사 사진 찾기용 기사 열기 실패 %s: %s", a["url"], e)
                continue
        lic = a.get("image_license", "")
        if mode == "kogl_only" and lic != "kogl1":
            continue
        for u in a.get("images", []):
            out.append({"url": u, "article_url": a["url"], "publisher": a.get("publisher", ""), "license": lic})
    if out:
        return out, ""
    if mode == "kogl_only":
        return [], ("공공누리 제1유형 사진이 있는 기사가 없음 — ⚙️ 설정 ▸ 📷 기사 사진 사용을 "
                    "'모든 기사 사진 — 미리보기'로 바꾸면 언론사 사진도 넣어 볼 수 있습니다")
    return [], f"기사 {len(articles)}건에서 쓸 만한 사진을 찾지 못함 (사진이 없거나 사이트가 막음)"


def credit_text(script: dict, lang: str = "ko") -> str:
    """화면 출처 표기: '자료: 연합뉴스·KBS 외' (일본어: '出典: NHK・朝日新聞 ほか')."""
    pubs = []
    for d in script.get("source_details", []):
        p = (d.get("publisher") or "").strip()
        if p and p not in pubs and "news.google" not in p:
            pubs.append(p)
    if not pubs:
        return ""
    if lang == "ja":
        return "出典: " + "・".join(pubs[:2]) + (" ほか" if len(pubs) > 2 else "")
    return "자료: " + "·".join(pubs[:2]) + (" 외" if len(pubs) > 2 else "")


DESC_TEXT = {
    "ko": {"cta": "👍 영상이 도움이 됐다면 좋아요와 구독, 🔔 알림 설정 부탁드려요!", "kids": "👨‍👩‍👧 보호자와 함께 시청해 주세요.",
           "articles": "📰 이 영상은 아래 기사를 참고해 제작했습니다", "sources": "📚 출처", "photo": "사진",
           "original": "원문", "credits": "🎞 영상·이미지 출처", "music": "🎵 음악",
           "ai": "※ 이 영상은 AI 도구(대본 작성·음성 합성)를 활용해 제작되었습니다."},
    "ja": {"cta": "👍 役に立ったら高評価とチャンネル登録、🔔 通知設定をお願いします！", "kids": "👨‍👩‍👧 保護者の方と一緒にご覧ください。",
           "articles": "📰 この動画は以下の記事を参考に制作しました", "sources": "📚 出典", "photo": "写真",
           "original": "元記事", "credits": "🎞 映像・画像の出典", "music": "🎵 音楽",
           "ai": "※ この動画はAIツール（台本作成・音声合成）を活用して制作しています。"},
}


def build_description(script: dict, visuals: list[dict], bgm_meta: dict, cta_style: str = "direct",
                      kids: bool = False, lang: str = "ko") -> str:
    T = DESC_TEXT.get(lang, DESC_TEXT["ko"])
    lines = [script.get("title", ""), ""]
    if cta_style == "direct":
        lines += [T["cta"], ""]
    if kids:
        lines += [T["kids"], ""]
    details = [d for d in script.get("source_details", []) if d.get("url")]
    if details:
        lines += [T["articles"]]
        for d in details:
            head = " ".join(x for x in (d.get("publisher", ""), f"「{d['title']}」" if d.get("title") else "") if x)
            lines.append(f"- {head} {d['url']}".replace("-  ", "- "))
    else:
        lines += [T["sources"]] + [f"- {u}" for u in script.get("sources", [])]
    credits = []
    for v in [x for v_ in visuals for x in [v_, *v_.get("also", [])]]:   # also: 한 장면에 쓴 사진 여러 장 (⚽ 경기 복기)
        if v.get("source") == "wikimedia_commons":  # CC BY/BY-SA 는 저작자·라이선스 표기 의무
            c = f"\"{v.get('title', '').removeprefix('File:')}\" by {v.get('author')}, {v.get('license')}, via Wikimedia Commons {v.get('page', '')}"
        elif v.get("source") == "article":
            c = f"{T['photo']}: {v.get('author', '')} — {v.get('license', '')} ({T['original']} {v.get('page', '')})"
        elif v.get("source") == "quote":   # 🎞 인용 클립 출처 (저작권법 제32조: 출처 명시)
            c = f"{'引用' if lang == 'ja' else '인용'}: {v.get('credit') or v.get('title', '')}"
        elif v.get("source") in ("pexels", "pixabay"):
            c = f"{v['source'].capitalize()} — {v.get('author', '')} {v.get('page', '')}"
        else:
            continue
        if c.strip() not in credits:
            credits.append(c.strip())
    if credits:
        lines += ["", T["credits"]] + [f"- {c}" for c in credits]
    if bgm_meta.get("type") == "library" and bgm_meta.get("attribution"):
        lines += ["", f"{T['music']}: {bgm_meta['attribution']}"]
    lines += ["", T["ai"], "", " ".join(script.get("hashtags", []))]
    return "\n".join(lines)


def produce_script(ctx, script_row: Script, tts=None, stock_search=None) -> Production:
    s = ctx.settings
    p = s.production
    size = tuple(p.resolution)
    prod = Production(script_id=script_row.id, status="producing")
    ctx.session.add(prod)
    ctx.session.commit()
    out_dir = ctx.run_dir / "production" / f"script_{script_row.id}"
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    import copy
    from ..writing.script_writer import ensure_cta
    script = ensure_cta(copy.deepcopy(script_row.json), s.script)  # 수정본 등에서 빠졌어도 마무리 문장 보장
    scenes = script["scenes"]
    try:
        # 0) 분위기 → 🎙 내레이션 말투 (배경음악도 같은 분위기)
        mood = script_mood(ctx, script)
        tones = None
        if p.mood_narration:
            from .delivery import scene_tones
            tones = scene_tones(mood["mood"], scenes, hook=bool(script.get("hook")))
            log.info("내레이션 말투: %s (%s)", tones[0]["label"] if tones else "", mood["mood"])
        # 1) TTS
        results = synthesize_scenes(ctx, scenes, work, tts, tones)
        narration = work / "narration.wav"
        ed = script.get("edit") or {}   # 🎬 고전 영화·명화: 편집 기준 (전환·끝 화면 유지·음량·편집노트)
        starts, durs, words, total = build_narration(results, narration, tail=float(ed.get("tail", TAIL)))
        xd = float(ed.get("xfade", 0.4)) if ed.get("transitions") and len(scenes) > 1 else 0.0
        # 2) 비주얼 + 상단 타이틀
        visuals, clips = [], []
        lang = s.script.language
        credit = credit_text(script, lang) if p.show_source_credit else ""
        fetcher = VisualFetcher(p.visual_sources, size, p.font_path, clients=stock_search,
                                max_per_subject=p.commons_max_per_subject, max_clip_mb=p.max_clip_mb)
        fetcher.article_images, photo_reason = article_images(script_row, p.article_images)
        photo_candidates = len(fetcher.article_images)
        if photo_candidates:
            log.info("기사 사진 후보 %d장 (%s)", photo_candidates, p.article_images)
        else:
            log.info("기사 사진 없음: %s", photo_reason)
        hook = bool(script.get("hook"))   # ⚡ 결과 먼저 쇼츠
        loop = script.get("loop") or {}    # 🔁 반복 루프 쇼츠: 템플릿 하나 (위 질문 한 줄 + 화면 대부분 장면)
        loop_band = None
        if loop:
            from .. import loop as L
            loop_band = L.band(size)
            loop_bg = work / "loop_bg.png"
            L.background(loop.get("question", ""), size, loop_bg, p.font_path)
        for sc, dur in zip(scenes, durs):
            ov = work / f"title_{sc['idx']:02d}.png"
            qc = sc.get("quote_clip") or {}
            if qc and Path(qc.get("path", "")).exists():   # 🎞 인용 클립 (제작자가 준비, 최대 3초·액자·「引用」 표시)
                from ..anime import quote_media
                msize = (1920, 1080) if p.style == "frame" else size
                vis = quote_media(Path(qc["path"]), qc.get("credit", ""), dur + xd, msize,
                                  work / f"scene_{sc['idx']:02d}.mp4", p.font_path,
                                  caption=sc.get("on_screen_text", ""), lang=lang)
            elif hook and sc.get("emoji"):   # 🤔·🤫·💬 장면: 검은 화면 + 큰 이모지 + 한 줄 (강조어 색)
                from ..hook import emoji_card
                # 자막이 켜져 있으면 문구는 자막이 보여 주므로 이모지만 (같은 글이 두 번 보이지 않게)
                text = "" if p.burn_subtitles else (sc.get("on_screen_text") or sc["narration"][:20])
                vis = emoji_card(sc["emoji"], text, sc.get("highlight", []),
                                 size, work / f"scene_{sc['idx']:02d}.jpg", p.font_path)
            else:
                vis = fetcher.fetch(sc, work / f"scene_{sc['idx']:02d}", dur)
            visuals.append(vis)
            if loop:   # 글자는 질문 한 줄뿐: 출처·구독 버튼·화살표 없음 (출처는 설명란에)
                clip = work / f"clip_{sc['idx']:02d}.mp4"
                composer.render_scene(Path(vis["path"]), loop_bg, dur, clip, sc["idx"], size, p.fps,
                                      kind=vis["kind"], band=loop_band, align_end=sc is scenes[-1])
                clips.append(clip)
                continue
            # 타이포그래피 카드는 화면 텍스트를 이미 크게 보여주므로 상단 타이틀 생략
            style_overlay(p.style, script.get("title", ""), sc.get("on_screen_text", ""), size, ov, p.font_path,
                          show_card=vis.get("kind") != "card")
            if credit:
                source_credit(ov, credit, p.font_path, y_ratio=0.657 if p.style == "frame" else 0.205,
                              left=p.style == "frame")
            top = None
            if hook and sc.get("pointer") in ("arrow", "circle") and vis.get("kind") != "card":
                from ..hook import draw_pointer
                if p.style == "frame":   # 액자형: 영상 위에 따로 얹음 (가운데 띠 안 위치)
                    from .visuals import FRAME_BAND_H, FRAME_BAND_Y
                    sy = size[1] / 1920
                    top = work / f"pointer_{sc['idx']:02d}.png"
                    draw_pointer(top, sc["pointer"], sc.get("pointer_x", .5), sc.get("pointer_y", .5), size,
                                 (0, int(FRAME_BAND_Y * sy), size[0], int(FRAME_BAND_H * sy)))
                else:
                    draw_pointer(ov, sc["pointer"], sc.get("pointer_x", .5), sc.get("pointer_y", .5), size)
            if sc is scenes[-1] and s.script.cta_style != "none" and not hook:  # 마지막 장면: 구독·좋아요(또는 인사) 그래픽
                if p.style == "frame":  # 액자형은 영상 위에 따로 얹음 (배경에 그리면 영상에 가려짐)
                    from PIL import Image as _Img
                    top = work / "cta_top.png"
                    _Img.new("RGBA", size, (0, 0, 0, 0)).save(top)
                    cta_overlay(top, s.script.cta_style, p.font_path, y_ratio=0.572, lang=lang)
                else:
                    cta_overlay(ov, s.script.cta_style, p.font_path, lang=lang)
            clip = work / f"clip_{sc['idx']:02d}.mp4"
            dur_r = dur + (xd if sc is not scenes[0] else 0)   # 전환으로 겹치는 만큼 더 길게
            composer.render_scene(Path(vis["path"]), ov, dur_r, clip, sc["idx"], size, p.fps, kind=vis["kind"],
                                  style=p.style, cartoonize=p.style == "cartoon" and not vis.get("cartoon_native")
                                  and vis.get("kind") != "card", top=top)
            clips.append(clip)
        video_only = work / "video_only.mp4"
        transitions, trans_times = [], []
        if xd:
            transitions = composer.pick_transitions(len(clips) - 1, seed=script_row.id)
            trans_times = composer.xfade_concat(clips, [d + (xd if i else 0) for i, d in enumerate(durs)],
                                                transitions, xd, video_only, p.fps)
        else:
            composer.concat_videos(clips, video_only)
        # 3) 자막 (한 덩어리가 두 장면에 걸치지 않게)
        from .subtitles import STYLE_SUB
        sub_style = "loop" if loop else p.style
        cues = build_cues(words, min(p.subtitle_max_chars, STYLE_SUB.get(sub_style, STYLE_SUB["classic"])[0]),
                          breaks=starts[1:])
        write_srt(cues, out_dir / "subtitles.srt")
        ass = None
        if p.burn_subtitles and (not loop or s.script.loop_subtitles):
            ass = work / "subtitles.ass"
            marks = None
            if hook:   # 자막 덩어리가 속한 장면의 강조어
                import bisect
                marks = [scenes[max(0, bisect.bisect_right(starts, c.start + 1e-3) - 1)].get("highlight", [])
                         for c in cues]
            write_ass(cues, ass, family_name(p.font_path), size, style=sub_style, marks=marks)
        # 4) BGM (🔁 루프는 끝에서 길게 줄어들지 않게 — 바로 처음으로 이어지도록)
        fades = (s.bgm.fade_in_sec, s.bgm.fade_out_sec)
        if loop:
            s.bgm.fade_in_sec, s.bgm.fade_out_sec = 0.05, 0.25
        try:
            bgm_path, bgm_meta = make_bgm(ctx, script, total, work, mood=mood)
        finally:
            s.bgm.fade_in_sec, s.bgm.fade_out_sec = fades
        if bgm_path:
            shutil.copy(bgm_path, out_dir / "bgm.wav")
            shutil.copy(work / "bgm_meta.json", out_dir / "bgm_meta.json")
        mood = bgm_meta.get("mood_analysis", bgm_meta.get("mood", {})) or {}
        volume = s.bgm.sad_volume if mood.get("mood") == "sad" else s.bgm.volume
        segs = composer.speech_segments([(w.start, w.end) for w in words])
        mix = work / "mix.wav"
        mix_info = composer.mix_audio(narration, bgm_path, segs, mix, total, volume, s.bgm.ducking_db)
        sfx_times = []
        if xd:  # 전환마다 '휙'(음 없는 바람 소리) — 정점이 전환 한가운데보다 1프레임 뒤
            sfx_times = [round(t + xd / 2 + 1 / p.fps - 0.025, 3) for t in trans_times]
            composer.add_sfx(mix, sfx_times, "whoosh", gain_db=-14)
        elif p.style in ("dynamic", "cartoon") and not loop:  # 장면 전환 효과음: 축구 '휙', 만화 '뽁'
            composer.add_sfx(mix, starts[1:], "whoosh" if p.style == "dynamic" else "pop")
        # 5) 최종 합성
        final = out_dir / "final.mp4"
        font_file, _ = find_font(p.font_path)
        composer.finalize(video_only, mix, final, total, ass, font_file.parent, p.fps,
                          progress_bar=p.style in ("dynamic", "frame") and not loop, size=size,
                          bar_color="0xE8323C" if p.style == "frame" else "0xFFD400",
                          bar_h=10 if p.style == "frame" else 14, loudness=float(ed.get("loudness", -14.0)))
        preview_only = any(v.get("preview_only") for v in visuals)
        # 저작권 미확인 기사 사진이 들어가도 화면 배너는 넣지 않음 (업로드만 막음: meta.preview_only)
        # 6) 메타
        meta = {
            "title": script.get("title", ""),
            "description": build_description(script, visuals, bgm_meta, s.script.cta_style, s.profile == "kids",
                                             lang=s.script.language),
            "language": s.script.language,
            "hashtags": script.get("hashtags", []),
            "sources": script.get("sources", []),
            "visuals": visuals,
            "bgm": bgm_meta,
            "mix": mix_info,
            "narration_tone": tone_summary(tones or []),
            "synthetic_media": True,   # YouTube '변경되거나 합성된 콘텐츠' 공개
            "made_for_kids": s.profile == "kids",   # 어린이용: YouTube '아동용' 표시 (COPPA)
            "category_id": youtube_category(s),
            "profile": s.profile,
            "style": "loop" if loop else p.style,
            "loop": loop or None,
            "preview_only": preview_only,
            "article_photos": {
                "mode": p.article_images, "candidates": photo_candidates,
                "used": sum(1 for v in visuals if v.get("source") == "article"),
                "note": photo_reason or ("후보 사진을 받지 못함 (사이트가 외부 사용을 막았거나 사진이 너무 작음)"
                                         if photo_candidates and not any(v.get("source") == "article" for v in visuals)
                                         else "")},
            "script_id": script_row.id,
        }
        (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        # 7) 검증
        info = composer.probe(final)
        errs = composer.validate(info, s.script.max_seconds, size)
        if errs:
            raise RuntimeError("산출물 검증 실패: " + "; ".join(errs))
        if ed.get("notes"):
            from .edit_notes import write_notes
            try:
                write_notes(out_dir, script, scenes, visuals, starts, durs, cues, transitions, trans_times, sfx_times,
                            bgm_meta, composer.measure_loudness(final), info, p, ed)
            except Exception as e:  # noqa: BLE001  (노트 실패로 영상이 실패하지 않게)
                log.warning("편집노트 작성 실패: %s", e)
        prod.status, prod.video_path, prod.duration = "produced", str(final), info["duration"]
        script_row.approval_status = "produced"
        log.info("제작 완료: %s (%.1fs) → %s", script.get("title"), info["duration"], final)
        notify(f"🎬 제작 완료: {script.get('title')} ({info['duration']:.0f}초)\n{final}", s.notify.enabled)
    except Exception as e:
        from ..costs import BudgetExceeded
        log.exception("제작 실패: script %d", script_row.id)
        prod.status, prod.error = "failed", describe_error(e)
        ctx.save()
        if isinstance(e, BudgetExceeded):
            raise
        notify(f"⚠️ 제작 실패: {script.get('title')} — {e}", s.notify.enabled)
        return prod
    ctx.save()
    return prod
