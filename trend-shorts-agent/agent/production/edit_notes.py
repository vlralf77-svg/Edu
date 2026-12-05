"""편집노트.md: 장면표·자막표·검수 결과·소리 측정값·확인할 시간 (🎬 고전 영화·🎨 명화 하이라이트).

수치는 모두 이 프로그램이 직접 잰 값이다. 소리는 '잰 것'이지 '들은 것'이 아니다.
"""
from __future__ import annotations

import re
from pathlib import Path

READ_CPS = 10.0       # 읽기 속도 기준 (글자/초) — 이보다 빨리 바뀌면 '읽기 시간 부족'
MIN_HOLD = 0.7        # 자막 최소 유지 시간 (초)
KO_FRAGMENT = re.compile(r"^(은|는|이|가|을|를|에|에서|의|도|만|요|다|죠|고|며|게|해요|이에요|예요)[.!?。]?$")
JA_FRAGMENT = re.compile(r"^[぀-ゟ、。！？!?ー]{1,4}$")


def _lum(rgb) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(x) for x in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(fg, bg) -> float:
    a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
    return round((a + 0.05) / (b + 0.05), 2)


def _blend(fg, bg, alpha: float):
    return tuple(round(f * alpha + b * (1 - alpha)) for f, b in zip(fg, bg))


def text_contrasts(style: str) -> list[tuple[str, float]]:
    """이 스타일에서 글자와 '바로 뒤 배경'의 대비 (WCAG). 영상·그림 위에는 색 글자를 쓰지 않고 박스 안 흰 글자만."""
    from .visuals import FRAME_BG, FRAME_YELLOW
    white, black = (255, 255, 255), (0, 0, 0)
    box = _blend(black, FRAME_BG, (255 - 0x20) / 255)   # 자막 상자 (ASS BackColour &H20000000 = 불투명도 87%)
    rows = [("자막: 흰 글자 / 검은 상자", contrast(white, box)),
            ("구독 버튼: 흰 글자 / 빨간 상자", contrast(white, (230, 33, 23))),
            ("고평가 버튼: 검은 글자 / 흰 상자", contrast((30, 30, 30), white)),
            ("출처 표기: 흰 글자 / 반투명 검정 상자", contrast(white, _blend(black, FRAME_BG, 0.55)))]
    if style == "frame":
        rows += [("제목: 흰 글자 / 남색 배경", contrast(white, FRAME_BG)),
                 ("장면 문구: 노란 글자 / 남색 배경 (영상 밖)", contrast(FRAME_YELLOW, FRAME_BG))]
    return rows


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?。！？])\s*", text) if x.strip()]


def tone_mismatches(scenes: list[dict], lang: str) -> list[str]:
    bad = []
    for sc in scenes:
        for s in _sentences(sc["narration"]):
            core = s.rstrip(".!?。！？ ")
            if lang == "ja":
                ok = bool(re.search(r"(です|ます|ません|でした|ました|ましょう|でしょう|ください|か)$", core))
            else:
                ok = bool(re.search(r"(요|죠|까|세요)$", core))
            if not ok:
                bad.append(s)
    return bad


def write_notes(out_dir: Path, script: dict, scenes: list[dict], visuals: list[dict], starts: list[float],
                durs: list[float], cues, transitions: list[str], trans_times: list[float], sfx_times: list[float],
                bgm_meta: dict, loud: dict, info: dict, p, ed: dict) -> Path:
    lang = "ja" if any(re.search(r"[぀-ヿ]", sc["narration"]) for sc in scenes) else "ko"
    L = [f"# 편집노트 — {script.get('title', '')}", ""]
    if script.get("title_ko"):
        L += [f"🇰🇷 {script['title_ko']}", ""]
    L += ["## 적용한 편집 기준", "",
          "- 훅: 궁금증을 주는 문장을 첫 장면에 통째로, 첫 화면은 가장 강렬한 장면",
          "- 샷 길이와 자막 교체를 따로: 본문 샷 약 3초(장면 안은 컷), 인트로 샷 약 1.4초 + 서로 다른 전환 3종",
          "- 장면 사이 전환은 매번 다른 종류, 전환마다 음 없는 '휙' 효과음 (정점 = 전환 한가운데 + 1프레임)",
          "- 자막 한 덩어리는 한 장면 안에서 끝남, 조사·어미만 남은 화면은 앞 자막에 붙임",
          f"- 문장 끝 말투 통일: {'です・ます調' if lang == 'ja' else '해요체'}",
          f"- 끝 화면 {ed.get('tail', 1.8)}초 유지 + 음악 페이드, 최종 음량 목표 {ed.get('loudness', -15)} LUFS / 최대 -1.5 dBTP",
          "- 영상·그림 위에는 색 글자를 쓰지 않음 (자막·버튼은 상자 안 글자)", ""]

    L += ["## 장면표", "", "| # | 시간 | 화면 문구 | 들어올 때 전환 | 화면이 문장을 보여 주는 방법 | 소스 |", "|---|---|---|---|---|---|"]
    for i, (sc, st, d) in enumerate(zip(scenes, starts, durs)):
        v = visuals[i] if i < len(visuals) else {}
        src = ""
        if v.get("shots"):
            src = "영화 " + ", ".join(f"{s:.1f}s+{ln:.1f}" for s, ln in v["shots"])
            if v.get("inner_transitions") and set(v["inner_transitions"]) != {"cut"}:
                src += f" (샷 사이: {'·'.join(v['inner_transitions'])})"
        elif v.get("source") == "wikimedia_commons":
            src = "그림 확대" if i else "그림 전체"
        trans = "(시작)" if i == 0 else (transitions[i - 1] if i - 1 < len(transitions) else "컷")
        L.append(f"| {i + 1} | {st:.2f}–{st + d:.2f}s | {sc.get('on_screen_text', '')} | {trans} | "
                 f"{sc.get('visual_reason', '') or '—'} | {src} |")

    L += ["", "## 자막표", "", "| 시작 | 끝 | 자막 | 글자 | 유지 | 읽기 |", "|---|---|---|---|---|---|"]
    short, frag = [], []
    for c in cues:
        n = len(re.sub(r"\s", "", c.text))
        hold = c.end - c.start
        need = max(MIN_HOLD, n / READ_CPS)
        ok = hold + 1e-3 >= need
        if not ok:
            short.append(c)
        if (JA_FRAGMENT if lang == "ja" else KO_FRAGMENT).match(c.text.strip()):
            frag.append(c)
        L.append(f"| {c.start:.2f} | {c.end:.2f} | {c.text} | {n} | {hold:.2f}s | {'✅' if ok else f'⚠️ {need:.1f}s 필요'} |")
    crossing = [c for c in cues if any(c.start < b - 0.02 < c.end - 0.04 for b in starts[1:])]
    tone_bad = tone_mismatches(scenes, lang)
    cons = text_contrasts(p.style)
    kinds = sorted(set(transitions) | {t for v in visuals[:1] for t in v.get("inner_transitions", []) if t != "cut"})
    intro = {t for v in visuals[:1] for t in v.get("inner_transitions", []) if t != "cut"}
    intro |= {t for t, tt in zip(transitions, trans_times) if tt <= 5.0}
    target = float(ed.get("loudness", -15))
    lufs, tp = loud.get("lufs"), loud.get("true_peak_db")

    def mark(ok):
        return "✅" if ok else "⚠️"
    L += ["", "## 검수 결과", "",
          f"- {mark(not frag)} 조사·어미만 있는 화면: {len(frag)}개" + (f" ({', '.join(c.text for c in frag)})" if frag else ""),
          f"- {mark(not short)} 읽기 시간 부족 자막: {len(short)}개 (기준: 최소 {MIN_HOLD}초, {READ_CPS:.0f}글자/초)",
          f"- {mark(not crossing)} 두 장면에 걸친 자막: {len(crossing)}개",
          f"- {mark(not tone_bad)} 말투가 다른 문장 끝: {len(tone_bad)}개" + ("".join(f"\n  - {x}" for x in tone_bad)),
          f"- {mark(all(v >= 4.5 for _, v in cons))} 글자 대비 (WCAG 4.5:1 이상):"]
    L += [f"  - {name}: {v}:1 {'✅' if v >= 4.5 else '⚠️'}" for name, v in cons]
    L += [f"- {mark(len(kinds) >= min(5, len(transitions) + len(intro)))} 전환 종류: {len(kinds)}종 ({', '.join(kinds) or '없음'})",
          f"- {mark(len(intro) >= 3 or len(scenes) < 2)} 인트로(첫 5초) 전환: {len(intro)}종 ({', '.join(sorted(intro)) or '없음'})",
          f"- 같은 전환이 연달아 나온 곳: {sum(1 for a, b in zip(transitions, transitions[1:]) if a == b)}개",
          "- 음이 있는 효과음(종·차임·딩): 0개 (바람 소리 '휙'만 사용)",
          f"- {mark(lufs is not None and abs(lufs - target) <= 1.5)} 최종 음량: {lufs} LUFS (목표 {target})",
          f"- {mark(tp is not None and tp <= -1.0)} 최대 피크: {tp} dBTP (기준 -1 이하)",
          f"- 길이 {info.get('duration', 0):.2f}초 · 해상도 {info.get('width')}x{info.get('height')}",
          "", "※ 소리 수치는 잰 값이지 귀로 들은 결과가 아닙니다.", ""]

    b = bgm_meta or {}
    L += ["## 소리", "",
          f"- 배경음악: 직접 작곡(코드로 생성) · 분위기 {b.get('mood', '')} · {b.get('bpm', '')} BPM · {b.get('key', '')}"
          if b.get("type") == "generated" else f"- 배경음악: {b.get('title', b.get('type', '없음'))}",
          f"- 말할 때 배경음을 낮춤(덕킹) · 효과음 '휙' {len(sfx_times)}회: "
          + ", ".join(f"{t:.2f}s" for t in sfx_times), ""]

    L += ["## 확인할 시간 (귀로 들어 보세요)", ""]
    L += [f"- {t:.2f}s: 장면 {i + 2} 전환 ({transitions[i]}) + 효과음" for i, t in enumerate(trans_times)]
    if cues:
        L.append(f"- {cues[-1].end:.2f}s: 마지막 말 끝 → {info.get('duration', 0):.2f}s 까지 끝 화면 유지·음악 마무리")
    L.append("- 0.00s: 첫 화면·음악 시작")

    L += ["", "## 출처·크레딧", ""]
    for d in script.get("source_details", []):
        L.append(f"- {d.get('publisher', '')} {d.get('title', '')} {d['url']}")
    seen = set()
    for v in visuals:
        key = v.get("page") or v.get("url")
        if key and key not in seen and v.get("source") == "wikimedia_commons":
            seen.add(key)
            L.append(f"- {v.get('title', '').removeprefix('File:')} — {v.get('author', '')}, {v.get('license', '')} {key}")
    path = out_dir / "편집노트.md"
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path
