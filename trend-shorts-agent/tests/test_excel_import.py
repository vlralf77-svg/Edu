"""📊 엑셀로 만들기."""
import json

import pytest
from openpyxl import Workbook

from agent.excel_import import import_excel, read_rows, split_scenes, summary_text, write_template
from agent.llm import LLMResult
from agent.models import Script, Topic, session_scope

from .conftest import FakeLLM

USER_SCRIPT = ("2015년 11월 28일, 프리미어리그에 새 기록이 나왔어요.\n주인공은 한때 공장에서 일하던 제이미 바디였습니다.\n"
               "맨유전 전반 24분, 바디는 11경기 연속골을 터뜨렸어요.\n여러분이 기억하는 최고의 연속골 기록은 누구인가요?")


def _xlsx(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "영상목록"
    ws.append(["분야", "제목", "대본", "기사 링크", "화면 문구", "해시태그", "바로 제작"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def test_template_roundtrip(tmp_path):
    p = write_template(tmp_path / "t.xlsx")
    rows = read_rows(p)
    assert rows[0]["profile"] == "soccer" and rows[0]["produce_now"] is True and len(rows[0]["labels"]) == 3
    assert rows[1]["script"] == "" and rows[1]["links"] == ["https://www.example.com/news/2"]


def test_csv_cp949_and_bad_profile(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes("분야,제목,대본,기사 링크,바로 제작\n일반,제목,안녕하세요 대본입니다.,,N\n야구,x,대본,,Y\n".encode("cp949"))
    rows = read_rows(p)
    assert rows[0]["profile"] == "general" and rows[0]["script"] == "안녕하세요 대본입니다."
    assert "알 수 없습니다" in rows[1]["error"]


def test_missing_columns(tmp_path):
    wb = Workbook()
    wb.active.append(["아무거나", "열"])
    wb.active.append(["a", "b"])
    wb.save(tmp_path / "x.xlsx")
    with pytest.raises(ValueError, match="양식"):
        read_rows(tmp_path / "x.xlsx")


def test_split_scenes():
    assert len(split_scenes(USER_SCRIPT)) == 4                         # 줄바꿈 = 장면
    assert 4 <= len(split_scenes("가. " * 2 + "오늘은 맑아요. 기온은 20도. 바람이 불어요. 비가 와요. 우산 챙겨요!")) <= 7
    many = "\n".join(f"{i}번째 줄입니다." for i in range(12))
    assert len(split_scenes(many)) == 7                                   # 너무 많으면 합침


class PlanLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.plan_prompts = []

    def complete_json(self, prompt, **kw):
        if "한 글자도 바꾸면 안 된다" in prompt:
            self.plan_prompts.append(prompt)
            n = prompt.count("\n") - prompt.split("[장면별 내레이션]")[0].count("\n")
            data = {"title": "AI 제목", "hashtags": ["#AI"], "scenes": [
                {"idx": i, "on_screen_text": f"AI문구{i}", "visual_query": "soccer ball net | stadium crowd",
                 "visual_subject": "Jamie Vardy" if i == 2 else ""} for i in range(1, 8)]}
            return data, LLMResult(text=json.dumps(data))
        if "[검색 결과]" in prompt:
            data = {"sources": [{"url": "https://www.yna.co.kr/9", "title": "t", "publisher": "연합뉴스",
                                 "published_date": "", "facts": ["A"]}],
                    "key_facts": ["A"], "contradictions": [], "confidence": "medium"}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


class NoNews:
    def search(self, q):
        return []


def test_import_excel_end_to_end(settings, tmp_path, monkeypatch):
    llm = PlanLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    path = _xlsx(tmp_path / "in.xlsx", [
        ["축구", "공장 노동자가 깬 PL 기록", USER_SCRIPT, "https://www.yna.co.kr/1, https://bad.example/2",
         "2015.11.28 · 맨유전 전반 24분", "#EPL #바디", "Y"],
        ["일반", "", "지금 사세요 무조건 오른다고 합니다. 투자 조언입니다.", "", "", "", "N"],
        ["일반", "", "", "https://www.yna.co.kr/9", "", "", "N"],
        ["", "", "", "", "", "", ""],
    ])

    def fetch(url):
        from agent.analysis.article import ArticleError
        if "bad" in url:
            raise ArticleError("막힘")
        return {"url": url, "title": "기사 제목", "publisher": "연합뉴스", "published": "2026-12-04",
                "text": "본문 " * 100, "description": "요약", "images": ["https://img/1.jpg"], "image_license": ""}
    res = import_excel(path, settings=settings, fetch=fetch, searcher=NoNews())
    assert res["rows"] == 3 and not res["errors"]
    s = session_scope(settings.db_url)
    soccer = s.get(Script, res["scripts"][0]["id"])
    j = soccer.json
    assert [sc["narration"] for sc in j["scenes"]] == USER_SCRIPT.split("\n")      # 사용자 문장 그대로
    assert j["scenes"][0]["on_screen_text"] == "2015.11.28 · 맨유전 전반 24분"      # 엑셀 화면 문구 우선
    assert j["scenes"][3]["on_screen_text"] == "AI문구4"                            # 빈 칸은 AI 가 채움
    assert j["scenes"][1]["visual_subject"] == "Jamie Vardy" and "|" in j["scenes"][0]["visual_query"]
    assert j["title"] == "공장 노동자가 깬 PL 기록" and j["hashtags"] == ["#EPL", "#바디"]
    assert soccer.approval_status == "approved" and res["produce"] == [soccer.id]
    assert [d["publisher"] for d in j["source_details"]] == ["연합뉴스", "bad.example"]
    assert soccer.topic.run.date.endswith("soccer-excel")
    risky = s.get(Script, res["scripts"][1]["id"])
    assert risky.approval_status == "pending_review" and "investment" in risky.risk_flags
    assert risky.json["title"] == "AI 제목"
    assert res["scripts"][2]["title"] == "(기사로 새로 쓴 대본)"                     # 링크만 → 기사로 새로 씀
    txt = summary_text(res)
    assert "바로 제작 1개" in txt and "⚠️ investment" in txt


def _episode_book(path):
    wb = Workbook()
    wb.active.title = "README"
    ep = wb.create_sheet("episodes")
    ep.append(["episode_id", "category", "title", "hook_caption", "target_sec", "hashtags", "next_teaser", "caution",
               "status"])
    ep.append(["EP001", "동물", "홍학이 한 다리로 서는 이유", "이게 더 편하다고?", 30, "#홍학 #shorts", "다음 편: 문어",
               "죽은 홍학은 일러스트", "대본완료"])
    ep.append(["EP002", "축구", "보류된 편", "", 30, "", "", "", "보류"])
    sc = wb.create_sheet("scenes")
    sc.append(["scene_id", "episode_id", "scene_order", "start_sec", "end_sec", "duration_sec", "visual", "caption",
               "narration", "asset_type", "asset_query", "asset_file", "scene_status"])
    sc.append(["EP001_S02", "EP001", 2, 2, 10, "=E3-D3", "다리 관절", "무릎 아님, 발목", "가운데는 발목입니다.",
               "stock_image", "flamingo leg", None, "대기"])
    sc.append(["EP001_S01", "EP001", 1, 0, 2, "=E2-D2", "홍학", "이게 더 편하다고?", "홍학은 한 다리가 편합니다.",
               "stock_video", "flamingo one leg", None, "대기"])
    sc.append(["EP001_S03", "EP001", 3, 10, 20, None, "연구실 일러스트", "죽은 홍학도 섰다", "죽은 홍학도 섰습니다.",
               "illustration", None, None, "대기"])
    sc.append(["EP001_S04", "EP001", 4, 20, 22, None, "예고", "다음 편: 문어", "다음 편은 문어입니다.", "text_card", None,
               None, "대기"])
    sc.append(["EP002_S01", "EP002", 1, 0, 2, None, "", "x", "보류 대본", "text_card", None, None, "대기"])
    f = wb.create_sheet("facts")
    f.append(["fact_id", "episode_id", "fact", "source_url", "checked_date"])
    f.append(["EP001_F01", "EP001", "수동 고정 구조", "https://www.news.gatech.edu/2017/05/24/x", "2026-12-03"])
    f.append(["EP001_F02", "EP001", "가운데 관절은 발목", "https://news.emory.edu/x", "2026-12-03"])
    f.append(["EP001_F03", "EP001", "죽은 홍학도 균형", "https://news.emory.edu/x", "2026-12-03"])
    wb.create_sheet("references").append(["ref_id", "episode_id", "ref_type", "title", "url", "usage"])
    wb.save(path)
    return path


def test_episode_workbook(settings, tmp_path, monkeypatch):
    llm = PlanLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    p = _episode_book(tmp_path / "sheet.xlsx")
    res = import_excel(p, settings=settings)
    assert res["rows"] == 2 and len(res["scripts"]) == 1 and res["skipped"] == ["EP002 (status '보류')"]
    s = session_scope(settings.db_url)
    j = s.get(Script, res["scripts"][0]["id"]).json
    assert [x["narration"] for x in j["scenes"]] == ["홍학은 한 다리가 편합니다.", "가운데는 발목입니다.",
                                                      "죽은 홍학도 섰습니다.", "다음 편은 문어입니다."]
    assert [x["on_screen_text"] for x in j["scenes"]][:2] == ["이게 더 편하다고?", "무릎 아님, 발목"]
    assert j["scenes"][0]["visual_query"].startswith("flamingo one leg |")
    assert j["scenes"][1].get("photo_only") and j["scenes"][2].get("card") and j["scenes"][3].get("card")
    assert j["sources"] == ["https://www.news.gatech.edu/2017/05/24/x", "https://news.emory.edu/x"]
    assert [d["publisher"] for d in j["source_details"]] == ["news.gatech.edu", "news.emory.edu"]
    assert j["hashtags"] == ["#홍학", "#shorts"] and j["episode_id"] == "EP001"
    assert res["produce"] == [res["scripts"][0]["id"]]
    t = s.get(Script, res["scripts"][0]["id"]).topic
    assert "발목" in str(t.research["key_facts"])
    assert "주의: 죽은 홍학은 일러스트" in summary_text(res)
    res2 = import_excel(p, settings=settings, produce=False)       # 검토 대기로
    assert res2["produce"] == [] and res2["scripts"][0]["status"] == "pending_review"


def test_card_scene_skips_search(tmp_path):
    from agent.production.visuals import VisualFetcher
    vf = VisualFetcher.__new__(VisualFetcher)
    vf.size, vf.font_path = (1080, 1920), ""
    got = vf.fetch({"idx": 1, "card": True, "on_screen_text": "폭탄: 0개"}, tmp_path / "s1", 3)
    assert got["kind"] == "card" and (tmp_path / "s1.jpg").exists()
