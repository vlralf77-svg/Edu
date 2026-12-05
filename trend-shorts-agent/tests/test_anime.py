"""📺 애니 잡학 시리즈 + 🎞 인용 클립."""
import json
import subprocess
from pathlib import Path

import httpx
import pytest

from agent import anime as A
from agent.classics import WikiClient
from agent.llm import LLMResult
from agent.models import Script, session_scope

from .conftest import FakeLLM
from .test_classics import wiki_transport


class AnimeLLM(FakeLLM):
    def complete_json(self, prompt, **kw):
        if "쇼츠 시리즈** 기획표" in prompt:
            self.plan_prompt = prompt
            eps = [{"title": f"第{i}話", "title_ko": f"{i}편", "kind": ["character", "scene", "trivia"][i % 3],
                    "hook": "フック", "hook_ko": "훅", "angle": "각도", "quote_hint": "명장면",
                    "spoiler": i == 1} for i in range(1, 20)]
            data = {"work_ja": "巨人の星", "work_ko": "거인의 별", "summary_ko": "야구 애니", "episodes": eps}
            return data, LLMResult(text=json.dumps(data))
        if "시리즈" in prompt and "편 대본" in prompt:
            self.ep_prompt = prompt
            lines = [("この少年、目から炎が出ます。", "", True), ("理由は父の特訓でした。", "", False),
                     ("本当でしょうか?", "🤔", False), ("1968年に放送が始まりました。", "", True),
                     ("秘密はギプスです。", "🤫", False), ("あなたの名場面は? コメントで教えてください。", "💬", False)]
            data = {"title": "飛雄馬の秘密", "title_ko": "히우마의 비밀", "summary_ko": "요약", "hashtags": ["巨人の星"],
                    "estimated_seconds": 25, "sources": [], "risk_notes": "",
                    "scenes": [{"idx": i, "narration": n, "on_screen_text": n[:6], "visual_query": "baseball",
                                "visual_subject": "星飛雄馬", "seconds": 3, "emoji": e, "highlight": [n[:2]],
                                "pointer": "none", "pointer_x": .5, "pointer_y": .5, "quote": q}
                               for i, (n, e, q) in enumerate(lines, 1)]}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


def _wiki():
    return WikiClient(httpx.Client(transport=wiki_transport()))


def test_plan_series_saves_and_orders(settings):
    llm = AnimeLLM()
    s = A.plan_series("巨人の星", "ja", 18, settings=settings, wiki=_wiki(), llm=llm)
    assert len(s["episodes"]) == 18 and [e["idx"] for e in s["episodes"]] == list(range(1, 19))
    assert s["episodes"][-1]["spoiler"] and not s["episodes"][0]["spoiler"]       # 결말 편은 뒤로
    assert "18편짜리" in llm.plan_prompt
    assert A.list_series(settings)[0]["slug"] == s["slug"] == "巨人の星"
    s["credit"] = "『巨人の星』©テスト"
    A.save_series(settings, s)
    assert A.plan_series("巨人の星", "ja", 18, settings=settings, wiki=_wiki(), llm=llm)["credit"] == "『巨人の星』©テスト"


def test_assign_quotes_limits():
    scenes = [{"emoji": ""}, {"emoji": "🤔"}, {"emoji": "", "quote": True}, {"emoji": ""}]
    A.assign_quotes(scenes, [Path("a.mp4"), Path("b.mp4")], 25, "c")
    assert sum(1 for s in scenes if s.get("quote_clip")) == 1                     # 25초 × 20% → 3초 클립 1개
    assert scenes[2]["quote_clip"]["path"] == "a.mp4"                              # AI 가 고른 장면 먼저
    A.assign_quotes(scenes, [], 25, "c")
    assert not any(s.get("quote_clip") for s in scenes)
    long = [{"emoji": ""} for _ in range(8)]
    A.assign_quotes(long, [Path(f"{i}.mp4") for i in range(5)], 60, "c")
    assert sum(1 for s in long if s.get("quote_clip")) == 4                       # 60초 × 20% = 12초 → 4개


@pytest.mark.slow
def test_make_episode_with_and_without_clip(settings, monkeypatch, tmp_path):
    from agent.pipeline import produce
    llm = AnimeLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    settings.production.tts_provider = "dummy"
    settings.production.visual_sources = []
    s = A.plan_series("巨人の星", "ja", 18, settings=settings, wiki=_wiki(), llm=llm)
    res = A.make_episode(s["slug"], 1, settings=settings, wiki=_wiki())
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    assert j["hook"] and j["anime"]["idx"] == 1 and res["quotes"] == 0
    assert all(sc["visual_subject"] == "" for sc in j["scenes"])                  # 인물 이름으로 사진 검색 안 함
    assert A.made_episodes(settings, s["slug"]) == {1} and A.next_episode(settings, s["slug"]) == 2
    # 🎞 인용 클립: 5초 테스트 영상 → 3초만, 소리 없음, 설명란에 출처
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:d=5:r=30", "-f", "lavfi",
                    "-i", "sine=d=5", "-shortest", "-pix_fmt", "yuv420p", str(clip)], check=True)
    A.save_clip(settings, s["slug"], 2, "名場面.mp4", clip.read_bytes())
    s["credit"] = "『巨人の星』©テスト"
    A.save_series(settings, s)
    res2 = A.make_episode(s["slug"], 2, settings=settings, wiki=_wiki())
    assert res2["quotes"] == 1
    prod = produce(res2["script_id"], settings=settings)
    assert prod.status == "produced", prod.error
    meta = json.loads((Path(prod.video_path).parent / "meta.json").read_text(encoding="utf-8"))
    q = [v for v in meta["visuals"] if v.get("source") == "quote"]
    assert len(q) == 1 and q[0]["quote_seconds"] <= 3.0
    assert "引用: 『巨人の星』©テスト" in meta["description"]
    assert q is not None and meta["visuals"][0]["source"] == "quote"              # AI 가 고른 첫 장면
