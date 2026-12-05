"""⚡ 결과 먼저 쇼츠 + 🎙 분위기 맞춤 내레이션."""
import json
import re
from pathlib import Path

import httpx
from PIL import Image

from agent import hook as H
from agent.classics import WikiClient, make_classic
from agent.llm import LLMResult
from agent.models import Script, session_scope
from agent.production.delivery import scene_tones
from agent.writing.script_writer import SCRIPT_SCHEMA

from .conftest import FakeLLM
from .test_classics import wiki_transport


def test_finish_script_rules():
    s = {"scenes": [
        {"narration": "120년 전 달에 로켓이 꽂혔어요.", "emoji": "🤔", "highlight": ["120년", "없는말"],
         "pointer": "arrow", "pointer_x": 2, "pointer_y": -1},
        {"narration": "진짜 그럴까요?", "emoji": "🤔 ", "highlight": [], "pointer": "circle", "pointer_x": .5, "pointer_y": .5},
        {"narration": "비밀은 하나예요.", "emoji": "🤫🤫", "highlight": ["비밀"], "pointer": "zigzag"},
        {"narration": "여러분은 어떤 장면이 좋나요?", "emoji": "💬", "highlight": ["장면"], "pointer": "none"},
        {"narration": "a", "emoji": "", "highlight": [], "pointer": "none"},
        {"narration": "b", "emoji": "", "highlight": [], "pointer": "none"}]}
    out = H.finish_script(s)
    sc = out["scenes"]
    assert out["hook"] and sc[0]["emoji"] == ""                     # 첫 화면은 결과 (이모지 화면 아님)
    assert sc[0]["highlight"] == ["120년"]                          # 대사에 없는 말은 버림
    assert sc[0]["pointer_x"] == 0.95 and sc[0]["pointer_y"] == 0.05
    assert sc[1]["emoji"] == "🤔" and sc[1]["pointer"] == "none"     # 이모지 화면엔 화살표 없음
    assert sc[2]["pointer"] == "none"
    assert sc[-3]["emoji"] == "💬"                                   # 댓글 장면은 먼저 남김
    assert sum(1 for x in sc if x["emoji"]) == 2                     # 이모지 화면은 1/3 이하


def test_extend_schema_keeps_original():
    ext = H.extend_schema(SCRIPT_SCHEMA)
    assert "emoji" in ext["properties"]["scenes"]["items"]["required"]
    assert "emoji" not in SCRIPT_SCHEMA["properties"]["scenes"]["items"]["properties"]


def test_ass_highlight_colors():
    t = H.ass_highlight("120년 전 놀라운 비밀", ["120년", "비밀"])
    assert "{\\c&H0000D4FF&}120년{\\c&H00FFFFFF&}" in t and "{\\c&H003C32E8&}비밀" in t


def _colorful(img):
    px = img.convert("RGB").resize((108, 192)).getdata()
    return sum(1 for r, g, b in px if max(r, g, b) - min(r, g, b) > 60)


def test_emoji_card_and_fallback(tmp_path, monkeypatch):
    v = H.emoji_card("🤔", "진짜로 될까?", ["진짜"], (1080, 1920), tmp_path / "a.jpg")
    img = Image.open(v["path"])
    assert v["kind"] == "card" and img.size == (1080, 1920)
    assert img.getpixel((10, 10)) == (0, 0, 0) or sum(img.getpixel((10, 10))) < 30   # 검은 배경
    assert _colorful(img) > 50                                        # 노란 이모지·강조어
    monkeypatch.setattr(H, "_emoji_font_paths", lambda: [])          # 이모지 글꼴이 없어도 그림으로 대체
    v2 = H.emoji_card("💬", "댓글로 알려 주세요", [], (1080, 1920), tmp_path / "b.jpg")
    assert _colorful(Image.open(v2["path"])) > 50


def test_pointer_draws_red(tmp_path):
    p = tmp_path / "ov.png"
    Image.new("RGBA", (1080, 1920), (0, 0, 0, 0)).save(p)
    H.draw_pointer(p, "circle", 0.5, 0.5, (1080, 1920))
    im = Image.open(p).convert("RGBA")
    ring = [im.getpixel((540 + dx, 960)) for dx in range(100, 140)]
    assert any(a > 200 and r > 200 and g < 80 for r, g, b, a in ring)
    assert im.getpixel((540, 960))[3] == 0                           # 가운데는 비어 있음 (영상이 보임)
    H.draw_pointer(p, "arrow", 0.3, 0.6, (1080, 1920))


def test_scene_tones_follow_mood_and_role():
    scenes = [{"emoji": ""}, {"emoji": "🤔"}, {"emoji": ""}, {"emoji": "🤫"}, {"emoji": "💬"}]
    sad, funny = scene_tones("sad", scenes), scene_tones("funny", scenes)
    assert sad[2]["speed"] < 1 < funny[2]["speed"] and sad[2]["pitch"] < 0 < funny[2]["pitch"]
    assert funny[2]["style"] > sad[2]["style"] and sad[2]["stability"] > funny[2]["stability"]
    h = scene_tones("news", scenes, hook=True)
    assert h[0]["speed"] > h[2]["speed"] > h[3]["speed"]             # 결과는 힘 있게, 비밀은 느리게
    assert h[3]["pitch"] < h[2]["pitch"]
    assert scene_tones("news", scenes)[0] == scene_tones("news", scenes)[2]   # 일반 모드: 장면 역할 없음


class HookLLM(FakeLLM):
    def complete_json(self, prompt, **kw):
        if "하이라이트 해설 영상 대본" in prompt:
            self.prompt, self.schema = prompt, kw.get("schema")
            lines = [("120년 전, 달 얼굴에 로켓이 꽂혔어요.", "", ["로켓"], "circle"),
                     ("이 장면, 어떻게 찍었을까요?", "", ["어떻게"], "none"),
                     ("진짜 그 시대에 가능했을까요?", "🤔", ["가능"], "none"),
                     ("1902년 멜리에스가 무대 장치로 만들었어요.", "", ["1902년"], "arrow"),
                     ("비밀은 필름을 멈췄다 다시 찍은 거예요.", "🤫", ["비밀"], "none"),
                     ("여러분이라면 달에 무엇을 보내고 싶나요?", "💬", ["달"], "none")]
            data = {"title": "120년 전 달 여행", "title_ko": "120년 전 달 여행", "summary_ko": "요약",
                    "hashtags": ["고전영화"], "scenes": [
                        {"idx": i, "narration": n, "on_screen_text": n[:8], "focus_x": .4, "focus_y": .4, "zoom": 2,
                         "position": 0, "visual_reason": "그림", "emoji": e, "highlight": hl, "pointer": pt,
                         "pointer_x": .5, "pointer_y": .4}
                        for i, (n, e, hl, pt) in enumerate(lines, 1)]}
            return data, LLMResult(text=json.dumps(data))
        if "분위기" in prompt or "mood" in prompt:
            data = {"mood": "funny", "energy": 0.8, "tempo_bpm": 125, "key": "C major", "reason": "test"}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


def test_hook_mode_end_to_end(settings, monkeypatch):
    from agent.pipeline import produce
    llm = HookLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    settings.production.tts_provider = "dummy"
    settings.production.style = "classic"
    res = make_classic("art", "starry_night", "ko", settings=settings, hook=True,
                       wiki=WikiClient(httpx.Client(transport=wiki_transport())))
    assert "결과 먼저 쇼츠 규칙" in llm.prompt and "emoji" in json.dumps(llm.schema)
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    assert j["hook"] and j["scenes"][2]["emoji"] == "🤔"
    assert "구독" not in j["scenes"][-1]["narration"]                # 구독 요청 대신 댓글 질문
    prod = produce(res["script_id"], settings=settings)
    assert prod.status == "produced", prod.error
    out = Path(prod.video_path).parent
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["visuals"][2]["kind"] == "card" and meta["visuals"][2].get("emoji") == "🤔"
    assert meta["visuals"][0]["kind"] == "image"                     # 첫 화면은 결과(그림)
    nt = meta["narration_tone"]
    assert nt["mood"] in ("funny", "upbeat", "news", "calm", "tense", "inspiring", "tech", "sad")
    assert nt["scenes"][0]["speed"] > nt["scenes"][4]["speed"]        # 결과 > 비밀(🤫)
    ass = (out / "work" / "subtitles.ass").read_text(encoding="utf-8")
    assert "{\\c&H0000D4FF&}" in ass                                  # 강조어 색 자막
    ov = Image.open(out / "work" / "title_01.png").convert("RGBA")   # 1번 장면 빨간 동그라미
    assert sum(1 for r, g, b, a in ov.resize((108, 192)).getdata() if a > 100 and r > 180 and g < 90) > 3
    assert meta["duration"] if "duration" in meta else True
    assert not re.search(r"구독|좋아요", ass)
