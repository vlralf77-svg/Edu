"""TTS 단어 타임스탬프 → SRT/ASS 자막 (한 줄 최대 14자, 화면 중앙 하단, 외곽선)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .tts.base import Word


@dataclass
class Cue:
    start: float
    end: float
    text: str


from .jatext import balanced_cut, cut_point, is_japanese

JA_END = ("。", "？", "！", "?", "!")


def build_cues(words: list[Word], max_chars: int = 14, min_dur: float = 0.6,
               breaks: list[float] | None = None) -> list[Cue]:
    """breaks: 장면이 바뀌는 시각 — 자막 한 덩어리가 두 장면에 걸치지 않게 그 앞에서 끊는다."""
    cues: list[Cue] = []
    buf: list[Word] = []
    breaks = sorted(breaks or [])
    sep = "" if any(is_japanese(w.text) for w in words) else " "   # 일본어는 띄어쓰기 없이 붙임

    def flush():
        if buf:
            cues.append(Cue(buf[0].start, buf[-1].end, sep.join(w.text for w in buf)))
            buf.clear()

    for w in words:
        if buf and any(buf[-1].start < b <= w.start + 1e-3 for b in breaks):
            flush()
        text = w.text
        # 한 단어가 너무 길면 강제로 쪼갠다
        while len(text) > max_chars:
            flush()
            part = text[:cut_point(text, max_chars)] if sep == "" else text[:max_chars]
            frac = len(part) / len(text)
            mid = w.start + (w.end - w.start) * frac
            cues.append(Cue(w.start, mid, part))
            w = Word(text[len(part):], mid, w.end)
            text = w.text
        cand = sep.join([*(x.text for x in buf), text])
        if buf and len(cand) > max_chars:
            flush()
        buf.append(Word(text, w.start, w.end))
        if text.endswith((".", "?", "!", "요", "다.") + JA_END) and len(sep.join(x.text for x in buf)) >= max_chars * 0.6:
            flush()
    flush()
    if sep == "":
        cues = _merge_fragments(cues, max_chars, breaks)
    for i, c in enumerate(cues):  # 너무 짧은 자막은 다음 자막 시작 전까지 늘림
        nxt = cues[i + 1].start if i + 1 < len(cues) else c.end + min_dur
        if c.end - c.start < min_dur:
            c.end = min(c.start + min_dur, nxt)
    return cues


_FRAGMENT = re.compile(r"^[\u3040-\u309f、。！？!?ー]{1,4}$")


def _merge_fragments(cues: list[Cue], max_chars: int, breaks: list[float]) -> list[Cue]:
    """조사·어미만 남은 화면(예: 'です。', 'ました。')은 앞 자막에 붙인다 (같은 장면 안에서만, 두 줄 이내)."""
    out: list[Cue] = []
    for c in cues:
        prev = out[-1] if out else None
        same_scene = prev is not None and not any(prev.start < b <= c.start + 1e-3 for b in breaks)
        if prev and same_scene and _FRAGMENT.match(c.text) and len(prev.text + c.text) <= max_chars * 2:
            prev.text += c.text
            prev.end = c.end
        else:
            out.append(c)
    return out


def _ts(t: float, sep: str = ",") -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def write_srt(cues: list[Cue], path: Path) -> None:
    path.write_text("\n".join(f"{i}\n{_ts(c.start)} --> {_ts(c.end)}\n{c.text}\n" for i, c in enumerate(cues, 1)),
                    encoding="utf-8")


STYLE_SUB = {  # 스타일별 자막 모양: (한 줄 최대 글자, 글자 크기, 아래 여백 비율)
    "classic": (14, 92, 0.22),
    "dynamic": (7, 124, 0.30),   # 한두 단어씩 크게 툭툭
    "cartoon": (12, 96, 0.20),   # 말풍선 상자
    "frame": (26, 70, 0.185),    # 영상 아래 검은 상자, 최대 2줄 (영상과 안 겹침)
    "loop": (16, 64, 0.06),      # 🔁 루프 쇼츠 (자막을 켰을 때): 장면 아래 검은 자리
}
_NUM = re.compile(r"(\d[\d,.:%]*\S*)")


def _highlight(text: str) -> str:
    """숫자(점수·기록)는 노란색으로 강조 (ASS 색상은 BGR)."""
    return _NUM.sub(lambda m: "{\\c&H0000D4FF&}" + m.group(1) + "{\\c&H00FFFFFF&}", text)


def _two_lines(text: str) -> str:
    """13자 넘으면 가운데에 가까운 띄어쓰기에서 두 줄로."""
    if len(text) > 13 and " " not in text and is_japanese(text):   # 일본어: 가운데 가까운 '、' 또는 글자 수 절반
        cut = balanced_cut(text)
        return text[:cut] + "\\N" + text[cut:]
    if len(text) <= 13 or " " not in text:
        return text
    mid = len(text) / 2
    cut = min((i for i, ch in enumerate(text) if ch == " "), key=lambda i: abs(i - mid))
    return text[:cut] + "\\N" + text[cut + 1:]


def write_ass(cues: list[Cue], path: Path, font_family: str, size: tuple[int, int], style: str = "classic",
              marks: list[list[str]] | None = None) -> None:
    """marks: 자막 덩어리마다 색칠할 강조어 (⚡ 결과 먼저 쇼츠)."""
    w, h = size
    _, fsize, margin = STYLE_SUB.get(style, STYLE_SUB["classic"])

    def ats(t: float) -> str:
        cs = int(round(t * 100))
        hh, cs = divmod(cs, 360000)
        mm, cs = divmod(cs, 6000)
        ss, cs = divmod(cs, 100)
        return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"

    if style == "frame":  # 검은 반투명 상자 + 흰 글씨, 긴 자막은 두 줄로
        style_line = (f"Style: Default,{font_family},{fsize},&H00FFFFFF,&H00FFFFFF,&H20000000,&H00000000,-1,0,0,0,"
                      f"100,100,0,0,3,16,0,2,90,90,{int(h * margin)},1")
        fmt = _two_lines
    elif style == "cartoon":  # 노란 말풍선 상자 + 진한 글씨 (BorderStyle 3 = 상자)
        style_line = (f"Style: Default,{font_family},{fsize},&H00281E14,&H00281E14,&H0050E6FF,&H64000000,-1,0,0,0,"
                      f"100,100,0,0,3,18,0,2,80,80,{int(h * margin)},1")
        fmt = str
    else:
        outline = 8 if style == "dynamic" else 6
        style_line = (f"Style: Default,{font_family},{fsize},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,"
                      f"100,100,0,0,1,{outline},2,2,60,60,{int(h * margin)},1")
        fmt = _highlight if style == "dynamic" else str
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style_line}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    from ..hook import ass_highlight
    marks = marks or [[] for _ in cues]
    body = "".join(f"Dialogue: 0,{ats(c.start)},{ats(c.end)},Default,,0,0,0,,{ass_highlight(fmt(c.text), m, style)}\n"
                   for c, m in zip(cues, marks))
    path.write_text(header + body, encoding="utf-8")
