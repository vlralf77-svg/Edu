"""🔁 반복 루프 쇼츠 (명화·고전 영화·시대극).

계속 시청 비율을 올리는 형식:
  1) 0초에 실제 장면 (제목·인사 화면 없음) — 영화에서 가장 강렬한 장면부터
  2) 20~30초, 질문 하나 · 답 하나만
  3) 답은 마지막 2초에 — 끝 장면이 첫 장면으로 그대로 이어져 반복 재생이 붙음
     (영화는 마지막 장면 = 첫 장면 바로 앞 구간이라 화면도 끊김 없이 이어짐)
  4) 템플릿 하나: 화면 글자는 위쪽 질문 한 줄뿐, 나머지 대부분은 영화·그림 장면
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

# 1080x1920 기준: 위 질문 줄(0~300) · 장면 자리(300~1620, 화면의 69%) · 아래(자막을 켜면 자막 자리)
BAND_Y, BAND_H = 300, 1320
ANSWER_SECONDS = 2.0

SCHEMA_PROPS = {"question": {"type": "string"}, "answer": {"type": "string"}}

RULES = """
[🔁 반복 루프 쇼츠 규칙 — 위 규칙보다 우선]
- 전체 {seconds}초 안팎 (낭독 {min_chars}~{max_chars}자), 장면 {scenes}개. **질문 하나, 답 하나만** 남긴다.
  작품 소개(누가·언제)·볼거리 나열·한 줄 정리·구독/좋아요/댓글 부탁은 모두 뺀다
- question: 영상 내내 화면 위에 떠 있는 질문 한 줄 ({language}, 16자 이내). 1번 장면을 보자마자 궁금해지는 것
  (예: 왜 관객을 향해 쏠까?)
- 1번 장면: 0초부터 작품에서 가장 강렬한 실제 장면. narration 은 그 질문을 던지는 짧은 한 문장 (인사·제목·"오늘은" 금지)
- 가운데 장면들: 답을 향한 단서만 (위키백과에 있는 사실). **답은 절대 미리 말하지 않는다**
- 마지막 장면: 답. {answer_chars}자 이내의 짧은 한 문장 (2초 안에 끝나게).
  이 문장이 1번 장면의 질문으로 자연스럽게 다시 이어지게 (끝까지 본 사람이 처음부터 또 보게)
- answer: 마지막 장면의 답 문장과 같은 내용 (기록용)
- on_screen_text: 모든 장면 "" (화면 글자는 question 한 줄뿐)
- {visual_rule}
"""

VISUAL_RULE = {
    "film": "영화: 1번 장면 position 은 가장 강렬한 장면의 위치. 마지막 장면 화면은 1번 장면 바로 앞 구간이 자동으로 쓰이므로 "
            "마지막 장면 position 은 1번과 같게. 가운데 장면은 단서가 나오는 대목. focus_x·focus_y 0.5, zoom 1",
    "art": "그림: 1번과 마지막 장면은 그림 전체 (zoom 1, focus 0.5). 가운데 장면은 단서가 있는 부분을 확대 (zoom 1.6~2.6). position 은 0",
}


def target_chars(settings) -> int:
    s = settings.script
    return int(round(s.loop_seconds * s.chars_per_second * 0.9))


def answer_chars(settings) -> int:
    return max(6, int(ANSWER_SECONDS * settings.script.chars_per_second))


def scene_count(seconds: int) -> int:
    return 4 if seconds <= 24 else 5


def rules(kind: str, lang: str, settings, chars: int) -> str:
    sec = settings.script.loop_seconds
    return RULES.format(seconds=sec, min_chars=int(chars * 0.85), max_chars=int(chars * 1.1),
                        scenes=scene_count(sec), language="일본어" if lang == "ja" else "한국어",
                        answer_chars=answer_chars(settings), visual_rule=VISUAL_RULE["art" if kind == "art" else "film"])


def extend_schema(schema: dict) -> dict:
    import copy
    out = copy.deepcopy(schema)
    out["properties"].update(SCHEMA_PROPS)
    out["required"] = list(out["required"]) + [k for k in SCHEMA_PROPS if k not in out["required"]]
    return out


def finish(data: dict, settings) -> dict:
    """AI 결과 정리: 화면 문구 비우기, 질문 한 줄, 답이 너무 길면 경고."""
    q = re.sub(r"\s+", " ", str(data.get("question") or "")).strip()
    scenes = [sc for sc in data.get("scenes", []) if sc.get("narration")]
    if not q and scenes:
        q = scenes[0]["narration"]
    data["question"] = q[:24]
    for sc in scenes:
        sc["on_screen_text"] = ""
    if scenes:
        n = len(re.sub(r"\s", "", scenes[-1]["narration"]))
        if n > answer_chars(settings) * 1.6:
            log.warning("마지막 답 문장이 깁니다 (%d자) — 2초 안에 안 끝날 수 있어요", n)
    data["scenes"] = scenes
    return data


def edit_settings() -> dict:
    """편집: 장면 사이는 컷(전환 효과 없음), 끝에 여운 없이 바로 처음으로, 진행 막대 없음."""
    return {"transitions": False, "xfade": 0.0, "tail": 0.25, "loudness": -15.0, "notes": True}


def background(question: str, size: tuple[int, int], out: Path, font_path: str = "") -> None:
    """검은 화면 + 위쪽 질문 한 줄 (영상 내내 같은 화면). 장면은 composer 가 가운데 자리에 끼워 넣는다."""
    from PIL import Image, ImageDraw
    from .production.visuals import fit_font, wrap
    w, h = size
    sy = h / 1920
    img = Image.new("RGBA", size, (0, 0, 0, 255))
    d = ImageDraw.Draw(img)
    if question:
        max_w = w - int(90 * sy)
        f = fit_font(question, max_w, int(84 * sy), font_path, min_size=int(64 * sy))
        lines = [question] if d.textlength(question, font=f) <= max_w else wrap(question, max(len(question) // 2 + 1, 6))[:2]
        if len(lines) > 1:
            f = fit_font(max(lines, key=len), max_w, int(74 * sy), font_path)
        lh = int(f.size * 1.22)
        y = int(BAND_Y * sy) // 2 - len(lines) * lh // 2
        for line in lines:
            tw = d.textlength(line, font=f)
            d.text(((w - tw) / 2, y), line, font=f, fill=(255, 212, 0), stroke_width=int(4 * sy),
                   stroke_fill=(0, 0, 0))
            y += lh
    img.save(out)


def band(size: tuple[int, int]) -> tuple[int, int]:
    """(y, 높이) — 실제 해상도에 맞춤."""
    sy = size[1] / 1920
    return int(BAND_Y * sy), int(BAND_H * sy) // 2 * 2


def media_size(size: tuple[int, int]) -> tuple[int, int]:
    """장면 클립·그림을 미리 만들 크기 (장면 자리 비율, 가볍게 2/3)."""
    _, bh = band(size)
    return size[0] * 2 // 3 // 2 * 2, bh * 2 // 3 // 2 * 2
