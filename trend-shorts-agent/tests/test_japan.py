"""🇯🇵 일본 프로필: 일본 수집 → 일본어 대본·자막·음성·설명란."""
import httpx

from agent.config import apply_profile, profile_label, profile_of
from agent.context import RunContext
from agent.production.subtitles import _two_lines, build_cues, is_japanese
from agent.production.tts.base import Word, chars_to_words, proportional_words

from .conftest import FakeLLM
from .test_phase3_analysis import _collect


def test_apply_profile_japan(settings):
    s = apply_profile(settings, profile_of("2026-12-04-japan"))
    assert s.profile == "japan" and s.collect.region_code == "JP" and s.collect.relevance_language == "ja"
    assert s.script.language == "ja" and "登録" in s.script.cta_text and s.production.edge_voice.startswith("ja-JP")
    assert "パチンコ" in s.collect.exclude_keywords and s.production.style == "frame"
    assert s.production.article_images in ("off", "preview")
    assert settings.script.language == "ko"                     # 원본 설정은 그대로
    assert profile_label("2026-12-04-japan") == "🇯🇵 일본"


def test_japanese_font_found():
    from agent.production.fonts import family_name, find_ja_font
    f = find_ja_font()
    assert f and "JP" in family_name(f)


def test_japanese_subtitles_without_spaces():
    words = [Word(t, i * 0.3, i * 0.3 + 0.3) for i, t in enumerate(
        ["今日", "、", "東京", "で", "初雪", "が", "観測", "され", "ました", "。", "平年", "より", "早い", "です", "。"])]
    cues = build_cues(words, 14)
    assert cues[0].text == "今日、東京で初雪が観測されました。"[:len(cues[0].text)] and " " not in cues[0].text
    assert "".join(c.text for c in cues) == "今日、東京で初雪が観測されました。平年より早いです。"
    assert all(len(c.text) <= 14 for c in cues)
    assert is_japanese("です") and not is_japanese("오늘은 맑아요")
    assert build_cues([Word("오늘은", 0, .3), Word("맑아요", .3, .6)], 14)[0].text == "오늘은 맑아요"   # 한국어는 그대로
    two = _two_lines("東京都心で今年初めての雪、平年より早い観測です")
    assert "\\N" in two and two.split("\\N")[0].endswith("、")


def test_tts_word_split_japanese():
    text = "東京で初雪、平年より早いです。"
    w = chars_to_words(list(text), [i * .1 for i in range(len(text))], [i * .1 + .1 for i in range(len(text))])
    assert [x.text for x in w] == ["東京で初雪、", "平年より早いです。"]
    assert [x.text for x in proportional_words(text, 3.0)] == ["東京で初雪、", "平年より早いです。"]
    assert [x.text for x in proportional_words("오늘은 맑아요", 2.0)] == ["오늘은", "맑아요"]


def test_cta_credit_description_ja(settings):
    from agent.production.producer import build_description, credit_text
    from agent.writing.script_writer import ensure_cta
    s = apply_profile(settings, "japan")
    sc = ensure_cta({"scenes": [{"narration": "以上です。"}]}, s.script)
    assert sc["scenes"][-1]["narration"].endswith("チャンネル登録お願いします！")
    again = ensure_cta(sc, s.script)
    assert again["scenes"][-1]["narration"].count("登録") == 1
    script = {"title": "東京で初雪", "hashtags": ["#ニュース"], "sources": ["https://www3.nhk.or.jp/news/a"],
              "source_details": [{"url": "https://www3.nhk.or.jp/news/a", "publisher": "NHK", "title": "初雪"},
                                 {"url": "https://b", "publisher": "朝日新聞"}, {"url": "https://c", "publisher": "読売"}]}
    assert credit_text(script, "ja") == "出典: NHK・朝日新聞 ほか"
    d = build_description(script, [], {}, "direct", lang="ja")
    assert "チャンネル登録" in d and "以下の記事を参考" in d and "AIツール" in d and "구독" not in d
    assert "구독" in build_description(script, [], {})


def test_news_rss_japanese_locale(settings, monkeypatch):
    from agent.analysis.research import NewsRSSSearch, make_searcher, resolve_provider
    seen = {}

    def handler(req):
        seen.update(dict(req.url.params))
        return httpx.Response(200, text="<rss><channel></channel></rss>")
    NewsRSSSearch(http=httpx.Client(transport=httpx.MockTransport(handler)), lang="ja").search("初雪")
    assert seen["hl"] == "ja" and seen["gl"] == "JP" and seen["ceid"] == "JP:ja"
    monkeypatch.setenv("NAVER_CLIENT_ID", "x")
    monkeypatch.setenv("NAVER_CLIENT_SECRET", "y")
    s = apply_profile(settings.model_copy(update={"research": settings.research.model_copy(update={"provider": "auto"})}),
                      "japan")
    assert resolve_provider(s) == "news" and isinstance(make_searcher("news", s), NewsRSSSearch)
    assert make_searcher("news", s).gl == "JP"


def test_upload_language(tmp_path):
    from agent.publish.youtube_upload import build_body
    assert build_body({"title": "t", "language": "ja"})["snippet"]["defaultLanguage"] == "ja"
    assert build_body({"title": "t"})["snippet"]["defaultAudioLanguage"] == "ko"


class JaLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.prompts = []
        self.schemas = []

    def complete_json(self, prompt, schema=None, **kw):
        self.prompts.append(prompt)
        self.schemas.append(schema)
        data, r = super().complete_json(prompt, schema=schema, **kw)
        if "일본어** 숏폼" in prompt:
            data = {**data, "title_ko": "도쿄 첫눈", "summary_ko": "도쿄에 첫눈이 왔다."}
        return data, r


def test_japan_pipeline_uses_japanese_prompts(settings, yt_transport):
    from agent.pipeline import next_batch, step_cluster, step_research, step_write
    from agent.models import Script
    name = next_batch(settings, profile="japan")
    assert name.endswith("-japan")
    llm = JaLLM()
    with RunContext(name, settings, llm=llm) as ctx:
        assert ctx.settings.collect.region_code == "JP"
        _collect(ctx, yt_transport)
        step_cluster(ctx)
        step_research(ctx)
        step_write(ctx)
        assert any("**일본**에서 조회수가 높은" in p for p in llm.prompts)
        assert any("일본어** 숏폼" in p for p in llm.prompts)
        assert any(s and "title_ko" in s.get("properties", {}) for s in llm.schemas)
        assert any("일본 시청자용 일본어 대본" in p for p in llm.prompts)        # 팩트체크도 일본어 유지
        row = ctx.session.query(Script).first()
        assert row.json["title_ko"] == "도쿄 첫눈"


JA_SCRIPT = {
    "topic_id": "ja-snow", "title": "東京で初雪、平年より早い観測", "hashtags": ["#ニュース", "#初雪"],
    "estimated_seconds": 30, "sources": ["https://www3.nhk.or.jp/news/a"], "risk_notes": "",
    "title_ko": "도쿄 첫눈", "summary_ko": "도쿄에 평년보다 빨리 첫눈.",
    "source_details": [{"url": "https://www3.nhk.or.jp/news/a", "publisher": "NHK", "title": "初雪"}],
    "scenes": [
        {"idx": 1, "narration": "今日、東京で初雪が観測されました。", "on_screen_text": "12月4日・東京で初雪",
         "visual_query": "", "visual_subject": "", "seconds": 4},
        {"idx": 2, "narration": "平年より十日早く、去年より二十日早い観測です。", "on_screen_text": "平年より10日早い",
         "visual_query": "", "visual_subject": "", "seconds": 5},
        {"idx": 3, "narration": "都心では午後から雪が強まる見込みです。皆さんの街はどうですか？",
         "on_screen_text": "午後から強まる見込み", "visual_query": "", "visual_subject": "", "seconds": 6},
    ],
}


def produce_japanese(settings, monkeypatch):
    from agent.models import Script, Topic
    from agent.pipeline import produce
    from agent.writing.script_writer import normalize_script
    settings.production.tts_provider = "dummy"
    settings.production.visual_sources = []
    monkeypatch.setattr("agent.context.RunContext.llm", FakeLLM())
    name = "2026-12-04-japan"
    with RunContext(name, settings) as ctx:
        script = normalize_script(dict(JA_SCRIPT), "ja-snow", ctx.settings.script.chars_per_second,
                                  set(JA_SCRIPT["sources"]))
        t = Topic(run_id=ctx.run.id, key="ja-snow", title="初雪")
        ctx.session.add(t)
        ctx.session.flush()
        s = Script(topic_id=t.id, json=script, char_count=script["char_count"],
                   est_seconds=script["estimated_seconds"], approval_status="approved")
        ctx.session.add(s)
        ctx.session.commit()
        sid = s.id
    return produce(sid, settings=settings), settings.run_dir(name) / "production" / f"script_{sid}"


import pytest  # noqa: E402


@pytest.mark.slow
def test_produce_japanese_video(settings, monkeypatch):
    import json
    prod, out = produce_japanese(settings, monkeypatch)
    assert prod.status == "produced", prod.error
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["language"] == "ja" and "チャンネル登録" in meta["description"]
    srt = (out / "subtitles.srt").read_text(encoding="utf-8")
    assert "東京で初雪" in srt and "東京 で" not in srt
    ass = (out / "work" / "subtitles.ass").read_text(encoding="utf-8") if (out / "work" / "subtitles.ass").exists() \
        else next(out.rglob("*.ass")).read_text(encoding="utf-8")
    assert "JP" in ass.split("Style: Default,")[1].split(",")[0]       # 일본어 폰트로 자막


def test_japanese_line_breaks():
    from agent.production.jatext import balanced_cut, wrap
    assert wrap("12月4日・東京で初雪", 7) == ["12月4日・", "東京で初雪"]          # '東|京' 처럼 자르지 않음
    assert wrap("東京で初雪が観測されました。", 7)[-1] != "。"
    t = "午後から強まる見込み"
    assert t[:balanced_cut(t)] != "午後から強"                                 # 送り仮名 앞에서 자르지 않음
    assert wrap("오늘은 맑고 따뜻해요", 4) == ["오늘은", "맑고", "따뜻해요"]       # 한국어는 기존대로
