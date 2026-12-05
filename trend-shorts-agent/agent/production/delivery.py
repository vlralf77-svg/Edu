"""🎙 영상 분위기에 맞춘 내레이션 말투 (속도·높낮이·감정 표현).

분위기(mood)는 배경음악과 같은 분석 결과를 쓴다: 대본 → upbeat/news/tense/inspiring/calm/tech/funny/sad.
  · 속도: 신나는 영상은 빠르게, 슬픈·차분한 영상은 느리게
  · 높낮이(pitch): 밝은 영상은 살짝 높게, 긴장·슬픔은 낮게
  · 감정 표현(ElevenLabs style/stability): 웃긴·신나는 영상은 표현을 크게, 뉴스·차분은 안정적으로
⚡ 결과 먼저 쇼츠면 장면 역할에 따라 한 번 더: 첫 장면(결과)은 힘 있게, 🤔 의심은 조금 느리게, 🤫 비밀은 낮고 느리게.
목소리(성우)는 바꾸지 않는다 — 채널의 목소리는 그대로 두고 말투만 바꾼다.
"""
from __future__ import annotations

# mood: (속도 배율, 높낮이 Hz(Edge)·반음/4(Google), ElevenLabs stability, ElevenLabs style, 설명)
MOOD_TONE = {
    "upbeat":    (1.07, 4, 0.38, 0.45, "밝고 빠르게"),
    "news":      (1.02, 0, 0.55, 0.15, "또렷한 뉴스 톤"),
    "tense":     (1.00, -3, 0.45, 0.35, "낮고 단단하게"),
    "inspiring": (0.98, 2, 0.40, 0.40, "힘 있고 따뜻하게"),
    "calm":      (0.95, -1, 0.65, 0.10, "차분하고 부드럽게"),
    "tech":      (1.04, 0, 0.50, 0.20, "깔끔하고 경쾌하게"),
    "funny":     (1.09, 6, 0.30, 0.55, "장난스럽고 생기 있게"),
    "sad":       (0.89, -4, 0.70, 0.10, "느리고 낮게, 담담하게"),
}

# ⚡ 결과 먼저 쇼츠: 장면 역할별 추가 조정 (속도 배율, 높낮이 더하기, style 더하기)
ROLE_TONE = {
    "result": (1.04, 2, 0.15),   # 첫 장면: 결과를 힘 있게 던짐
    "🤔": (0.96, 0, 0.05),        # 의심: 살짝 느리게, 묻는 말투
    "🤫": (0.92, -3, 0.10),       # 비밀: 낮고 느리게, 속삭이듯
    "💬": (1.00, 2, 0.05),        # 댓글 질문: 다정하게
}


def scene_tones(mood: str, scenes: list[dict], hook: bool = False) -> list[dict]:
    """장면마다 {speed, pitch, stability, style, label}."""
    sp, pitch, stab, style, label = MOOD_TONE.get(mood, MOOD_TONE["news"])
    out = []
    for i, sc in enumerate(scenes):
        t = {"speed": sp, "pitch": pitch, "stability": stab, "style": style, "label": label, "mood": mood}
        role = ("result" if i == 0 else sc.get("emoji", "")) if hook else ""
        if role in ROLE_TONE:
            k, dp, ds = ROLE_TONE[role]
            t = {**t, "speed": round(sp * k, 3), "pitch": pitch + dp, "style": min(1.0, style + ds),
                 "label": f"{label} · {'결과' if role == 'result' else role}"}
        out.append(t)
    return out


def summary(tones: list[dict]) -> dict:
    if not tones:
        return {}
    return {"mood": tones[0]["mood"], "label": tones[0]["label"].split(" · ")[0],
            "scenes": [{"speed": t["speed"], "pitch": t["pitch"], "style": t["style"]} for t in tones]}
