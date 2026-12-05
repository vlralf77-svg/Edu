"""⚡ '결과 먼저' 쇼츠 모드.

잘 되는 쇼츠의 공식 (참고 영상 분석):
  0초에 결과부터 (인사·제목 화면 없음) → 약속 → 의심 질문 🤔 → 증거·사실 → 반전·비밀 🤫 → 댓글 질문 💬
  · 20~30초로 짧게 (끝까지 보고 다시 보게) · 마지막 문장이 첫 장면으로 이어짐
  · 가운데 큰 자막, 핵심 단어만 노랑·빨강 · 검은 화면 + 이모지 + 한 줄 · 빨간 화살표·동그라미로 볼 곳 짚기
남의 영상·채널 화면은 쓰지 않는다 (저작권). 화면은 기존처럼 직접 만든 것·자유 이용 소스만.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

YELLOW = (255, 212, 0)
RED = (232, 50, 60)
POINTER_KINDS = ("none", "arrow", "circle")

HOOK_SCENE_PROPS = {
    "emoji": {"type": "string"},
    "highlight": {"type": "array", "items": {"type": "string"}},
    "pointer": {"type": "string"},
    "pointer_x": {"type": "number"},
    "pointer_y": {"type": "number"},
}

RULES = {
    "ko": """
[⚡ 결과 먼저 쇼츠 규칙 — 위 규칙보다 우선]
- 전체 {seconds}초 안팎(낭독 {min_chars}~{max_chars}자), 장면 6~8개, 장면마다 1~2문장으로 짧게
- 인사말·채널 소개·"오늘은 ~를 알아볼게요" 같은 도입 금지. **1번 장면 첫마디에 결과(가장 놀라운 사실·장면)를 바로 던진다**
- 흐름: ① 결과(0~1초) ② 무엇을 알려 줄지 약속 ③ 시청자가 품을 의심을 질문으로("진짜 그럴까요?") ④ 증거·사실(숫자·연도·이름)
  ⑤ 반전·핵심 비밀 ⑥ 마지막: 댓글로 답하고 싶어지는 질문 하나 (구독·좋아요 부탁은 하지 않는다)
- 마지막 문장은 1번 장면으로 자연스럽게 다시 이어지게 (끝까지 본 사람이 처음부터 다시 보게)
- emoji: ③ 의심 장면은 "🤔", ⑤ 비밀 장면은 "🤫", ⑥ 댓글 장면은 "💬" 처럼 이모지 1개 (그 장면은 검은 화면 + 이모지 + 화면 문구).
  나머지 장면은 "" (영상·그림을 보여 줌). 이모지 장면은 전체의 1/3 이하
- highlight: 그 장면 narration 에 **그대로 들어 있는** 핵심 단어 1~2개 (숫자·결과·반전 단어). 자막에서 노랑·빨강으로 칠해진다
- pointer: 화면에서 볼 곳을 짚을 때만 "arrow"(빨간 화살표) 또는 "circle"(빨간 동그라미), 아니면 "none".
  pointer_x·pointer_y 는 그 위치 (0~1, 화면 왼쪽 위가 0,0). 화살표·동그라미는 영상 전체에서 2~3번만
- on_screen_text: 10자 이내, 결과·숫자 위주
""",
    "ja": """
[⚡ 結果ファースト・ショート規則 — 上の規則より優先]
- 全体 {seconds}秒前後(読み上げ {min_chars}~{max_chars}字)、場面 6~8個、各場面 1~2文で短く
- 挨拶・チャンネル紹介・「今日は〜を紹介します」などの導入は禁止。**1番の場面の最初の一言で結果(いちばん驚く事実・場面)を出す**
- 流れ: ① 結果 ② 何を教えるかの約束 ③ 視聴者が抱く疑問を質問で(「本当でしょうか?」) ④ 証拠・事実(数字・年・名前)
  ⑤ どんでん返し・核心の秘密 ⑥ 最後: コメントで答えたくなる質問ひとつ (登録・高評価のお願いはしない)
- 最後の文は1番の場面に自然につながるように (最後まで見た人がもう一度最初から見るように)
- emoji: ③疑問の場面は "🤔"、⑤秘密の場面は "🤫"、⑥コメントの場面は "💬" のように絵文字1つ (その場面は黒い画面+絵文字+画面文字)。
  他の場面は "" (映像・絵を見せる)。絵文字の場面は全体の1/3以下
- highlight: その場面の narration に**そのまま入っている**キーワード1~2個 (数字・結果・意外な言葉)。字幕で黄色・赤になる
- pointer: 画面の見どころを指すときだけ "arrow"(赤い矢印) か "circle"(赤い丸)、それ以外は "none"。
  pointer_x・pointer_y はその位置 (0~1、画面左上が0,0)。矢印・丸は動画全体で2~3回だけ
- on_screen_text: 10字以内、結果・数字中心
""",
}


def target_chars(settings) -> int:
    s = settings.script
    return int(round(s.hook_seconds * s.chars_per_second * 0.92))


def rules(lang: str, seconds: int, chars: int) -> str:
    return RULES["ja" if lang == "ja" else "ko"].format(seconds=seconds, min_chars=int(chars * 0.85),
                                                        max_chars=int(chars * 1.1))


def comment_cta(lang: str) -> str:
    return ("最後は、コメントで答えたくなる質問ひとつで終える。登録・高評価のお願いはしない。" if lang == "ja" else
            "마지막 장면은 댓글로 답하고 싶어지는 질문 하나로 끝낸다. 구독·좋아요 부탁은 하지 않는다.")


def extend_schema(schema: dict, path: tuple = ("scenes",)) -> dict:
    """대본 JSON 스키마의 장면에 emoji·highlight·pointer 칸을 더한다 (원본은 그대로)."""
    import copy
    out = copy.deepcopy(schema)
    node = out["properties"][path[0]]["items"]
    node["properties"].update(HOOK_SCENE_PROPS)
    node["required"] = list(node["required"]) + [k for k in HOOK_SCENE_PROPS if k not in node["required"]]
    return out


_EMOJI = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")


def clean_scene(sc: dict) -> dict:
    """AI 가 준 값 정리: 이모지 1개, 대사에 실제로 있는 강조어 2개까지, 화살표 위치 0~1."""
    emo = _EMOJI.findall(sc.get("emoji") or "")
    sc["emoji"] = emo[0] if emo else ""
    narr = sc.get("narration", "")
    hl = []
    for w in sc.get("highlight") or []:
        w = str(w).strip().strip("「」\"'.,!?。、")
        if w and w in narr and w not in hl and len(w) <= 12:
            hl.append(w)
    sc["highlight"] = hl[:2]
    kind = str(sc.get("pointer") or "none").lower()
    sc["pointer"] = kind if kind in POINTER_KINDS else "none"
    for k in ("pointer_x", "pointer_y"):
        try:
            sc[k] = min(max(float(sc.get(k, 0.5)), 0.05), 0.95)
        except (TypeError, ValueError):
            sc[k] = 0.5
    if sc["emoji"]:
        sc["pointer"] = "none"
    return sc


def finish_script(script: dict) -> dict:
    script["hook"] = True
    for sc in script.get("scenes", []):
        clean_scene(sc)
    emo = [sc for sc in script.get("scenes", []) if sc["emoji"]]
    if script.get("scenes") and script["scenes"][0]["emoji"]:   # 첫 화면은 반드시 결과(영상·그림)
        script["scenes"][0]["emoji"] = ""
    emo = [sc for sc in script.get("scenes", []) if sc["emoji"]]
    limit = max(1, len(script.get("scenes", [])) // 3)        # 이모지 화면은 1/3 이하 (댓글 💬 장면을 먼저 남김)
    keep = sorted(emo, key=lambda sc: sc["emoji"] != "💬")[:limit]
    for sc in emo:
        if not any(sc is k for k in keep):
            sc["emoji"] = ""
    return script


# ---------------------------------------------------------------- 화면 그리기
def _emoji_font_paths() -> list[str]:
    return ["C:/Windows/Fonts/seguiemj.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc",
            "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "/usr/share/fonts/noto/NotoColorEmoji.ttf"]


def render_emoji(emoji: str, px: int):
    """컬러 이모지 그림 (RGBA). 이모지 글꼴이 없으면 None."""
    from PIL import Image, ImageDraw, ImageFont
    for p in _emoji_font_paths():
        if not Path(p).exists():
            continue
        for size in (109, 136, 160, 96, 64):   # Noto Color Emoji 는 109 만 됨
            try:
                f = ImageFont.truetype(p, size)
            except OSError:
                continue
            im = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
            try:
                ImageDraw.Draw(im).text((size // 2, size // 2), emoji, font=f, embedded_color=True)
            except Exception:  # noqa: BLE001
                continue
            box = im.getbbox()
            if box:
                im = im.crop(box)
                k = px / max(im.size)
                return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    return None


def _fallback_face(px: int):
    """이모지 글꼴이 없을 때: 노란 원 + 말풍선 느낌의 단순 그림."""
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, px - 1, px - 1), fill=YELLOW)
    e = px // 9
    d.ellipse((px * 0.3 - e, px * 0.38 - e, px * 0.3 + e, px * 0.38 + e), fill=(60, 40, 10))
    d.ellipse((px * 0.7 - e, px * 0.38 - e, px * 0.7 + e, px * 0.38 + e), fill=(60, 40, 10))
    d.arc((px * 0.3, px * 0.5, px * 0.7, px * 0.78), 200, 340, fill=(60, 40, 10), width=max(4, px // 30))
    return im


def draw_highlighted(d, xy_center: tuple[int, int], text: str, words: list[str], font, max_w: int,
                     line_h: int) -> None:
    """가운데 정렬 글자, 강조어는 노랑·빨강 (참고 영상처럼)."""
    from .production.visuals import wrap
    lines = wrap(text, 12) or [text]
    cx, y = xy_center
    y -= len(lines) * line_h // 2
    colors = {w: (YELLOW if i == 0 else RED) for i, w in enumerate(words)}
    pat = re.compile("(" + "|".join(re.escape(w) for w in sorted(colors, key=len, reverse=True)) + ")") if colors else None
    for line in lines:
        parts = [p for p in (pat.split(line) if pat else [line]) if p]
        tw = sum(d.textlength(p, font=font) for p in parts)
        x = cx - tw / 2
        for p in parts:
            d.text((x, y), p, font=font, fill=colors.get(p, (255, 255, 255)), stroke_width=5, stroke_fill=(0, 0, 0))
            x += d.textlength(p, font=font)
        y += line_h


def emoji_card(emoji: str, text: str, words: list[str], size: tuple[int, int], out: Path, font_path: str = "") -> dict:
    """검은 화면 + 큰 이모지 + 한 줄 문구 (🤔 의심 · 🤫 비밀 · 💬 댓글)."""
    from PIL import Image, ImageDraw
    from .production.visuals import font
    w, h = size
    img = Image.new("RGB", size, (0, 0, 0))
    px = int(min(w, h) * (0.30 if text else 0.36))
    em = render_emoji(emoji, px) or (_speech_bubble(px) if emoji == "💬" else _fallback_face(px))
    ey = int(h * 0.5 - px * (0.85 if text else 0.75))   # 문구가 없으면 자막 위 가운데
    img.paste(em, ((w - em.width) // 2, ey), em)
    if text:
        d = ImageDraw.Draw(img)
        fs = int(min(w, h) * 0.075)
        draw_highlighted(d, (w // 2, ey + px + int(fs * 1.4)), text, words, font(fs, font_path), w - 120,
                         int(fs * 1.3))
    img.save(out, quality=92)
    return {"source": "generated", "kind": "card", "license": "자체 생성", "query": emoji, "path": str(out),
            "emoji": emoji}


def _speech_bubble(px: int):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, px - 1, int(px * 0.78)), radius=px // 6, fill=RED)
    d.polygon([(px * 0.42, px * 0.76), (px * 0.58, px * 0.76), (px * 0.5, px * 0.98)], fill=RED)
    d.ellipse((px * 0.25, px * 0.18, px * 0.75, px * 0.58), fill=(255, 255, 255))
    return im


def draw_pointer(path: Path, kind: str, x: float, y: float, size: tuple[int, int],
                 area: tuple[int, int, int, int] | None = None) -> None:
    """오버레이 PNG 에 빨간 화살표(위에서 아래로 가리킴) 또는 빨간 동그라미를 그린다.
    area: 영상이 들어가는 자리 (액자형은 가운데 띠) — x·y 는 그 안의 비율."""
    from PIL import Image, ImageDraw
    if kind not in ("arrow", "circle"):
        return
    w, h = size
    ax, ay, aw, ah = area or (0, 0, w, h)
    cx, cy = ax + x * aw, ay + y * ah
    im = Image.open(path).convert("RGBA") if Path(path).exists() else Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = min(w, h) / 1080
    if kind == "circle":
        r = 120 * u
        for k in range(3):   # 손으로 그린 듯 살짝 어긋난 두 겹
            d.ellipse((cx - r - k * 3, cy - r * 0.75 - k * 2, cx + r + k * 2, cy + r * 0.75 + k * 3), outline=RED,
                      width=int(9 * u))
    else:
        tip = cy - 30 * u
        sw, head = 26 * u, 70 * u
        top = max(ay + 10 * u, tip - 190 * u)
        d.rectangle((cx - sw / 2, top, cx + sw / 2, tip - head + 4), fill=RED, outline=(255, 255, 255), width=int(4 * u))
        d.polygon([(cx - head * 0.85, tip - head), (cx + head * 0.85, tip - head), (cx, tip)], fill=RED,
                  outline=(255, 255, 255))
    im.save(path)


def ass_highlight(text: str, words: list[str], style: str = "classic") -> str:
    """자막 한 덩어리에서 강조어를 색칠 (ASS 색은 BGR). 말풍선(노란 상자)에서는 빨강만."""
    if not words:
        return text
    yellow, red = "&H0000D4FF&", "&H003C32E8&"
    base = "&H00281E14&" if style == "cartoon" else "&H00FFFFFF&"
    for wd in sorted(words, key=len, reverse=True):
        col = red if (style == "cartoon" or words.index(wd) == 1) else yellow
        if wd in text and "{\\c" not in text.split(wd)[0][-12:]:
            text = text.replace(wd, "{\\c" + col + "}" + wd + "{\\c" + base + "}", 1)
    return text
