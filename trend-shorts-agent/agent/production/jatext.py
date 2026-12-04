"""일본어 줄바꿈: 띄어쓰기가 없어서 글자 수로만 자르면 '東|京', '見|込み' 처럼 단어 중간이 잘린다.
조사·문장부호 뒤나 글자 종류가 바뀌는 곳(히라가나→한자 등)에서 자른다."""
from __future__ import annotations

import re
import textwrap

KANA = re.compile(r"[぀-ヿ]")
PUNCT = "、。！？!?・，"
PARTICLES = "はがをにでともへのやかよね"   # 이 글자 뒤에서 자르면 자연스러움


def is_japanese(text: str) -> bool:
    return bool(KANA.search(text or ""))


def _kind(ch: str) -> str:
    if "぀" <= ch <= "ゟ":
        return "hira"
    if "゠" <= ch <= "ヿ":
        return "kata"
    if "一" <= ch <= "鿿" or ch in "々〆":
        return "kanji"
    return "other"


def _score(text: str, i: int) -> int:
    """text[:i] | text[i:] 로 자를 때 자연스러운 정도 (클수록 좋음)."""
    a, b = text[i - 1], text[i]
    if b in PUNCT or b in "ーっゃゅょぁぃぅぇぉ」』）":
        return -1                                        # 문장부호·장음·작은 글자 앞에서는 자르지 않음
    if a in PUNCT:
        return 4
    if a in PARTICLES and _kind(b) in ("kanji", "kata", "other"):
        return 3
    if _kind(a) == "hira" and _kind(b) in ("kanji", "kata"):
        return 2
    if _kind(a) == "kanji" and _kind(b) == "hira":
        return 0                                         # 送り仮名 (強|まる) 는 자르지 않음
    if _kind(a) != _kind(b) and "other" not in (_kind(a), _kind(b)):
        return 1
    return 0


def cut_point(text: str, limit: int) -> int:
    """limit 글자 이내에서 가장 자연스럽게 자를 위치 (절반 이상 채운 곳 중)."""
    if len(text) <= limit:
        return len(text)
    lo = max(1, limit // 2)
    best = max(range(lo, limit + 1), key=lambda i: (_score(text, i), i))
    return best if _score(text, best) > 0 else limit


def balanced_cut(text: str) -> int:
    """두 줄로 나눌 때 가운데에 가까우면서 자연스러운 위치."""
    mid = len(text) / 2
    cands = [i for i in range(1, len(text)) if _score(text, i) > 0]
    if not cands:
        return len(text) // 2
    return min(cands, key=lambda i: abs(i - mid) - _score(text, i) * 1.2)


def wrap(text: str, width: int) -> list[str]:
    """textwrap.wrap 대신: 일본어면 자연스러운 위치에서, 아니면 띄어쓰기 기준."""
    if not is_japanese(text) or " " in text.strip():
        return textwrap.wrap(text, width)
    lines, rest = [], text
    while len(rest) > width:
        c = cut_point(rest, width)
        while c < len(rest) and rest[c] in PUNCT + "ー」』）":   # 문장부호만 다음 줄로 넘어가지 않게
            c += 1
        lines.append(rest[:c])
        rest = rest[c:]
    return lines + ([rest] if rest else [])
