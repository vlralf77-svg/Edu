"""제어판의 모든 페이지가 오류 없이 열리고, 설정 저장 버튼이 보이는지."""
from pathlib import Path

import pytest

APP = str(Path(__file__).parents[1] / "agent" / "ui" / "app.py")


@pytest.fixture
def at(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    settings = tmp_path / "settings.yaml"
    settings.write_text(f"paths:\n  data_dir: {tmp_path / 'data'}\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_SETTINGS", str(settings))
    from agent.config import get_settings
    get_settings.cache_clear()
    a = AppTest.from_file(APP, default_timeout=60)
    a.run()
    yield a
    get_settings.cache_clear()


def test_all_pages_render(at):
    for page in at.sidebar.radio[0].options:
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, (page, [e.value for e in at.exception])


def test_settings_save_button_with_default_sources(at):
    at.sidebar.radio[0].set_value("⚙️ 설정").run()
    assert not at.exception
    assert "설정 저장" in [b.label for b in at.button]


def test_film_list_shuffle_button(at):
    btn = [b for b in at.button if "다른 영화로" in b.label]
    assert btn
    before = [sb for sb in at.selectbox if sb.key == "cl_film"][0].options
    btn[0].click().run()
    assert not at.exception
    after = [sb for sb in at.selectbox if sb.key == "cl_film"][0].options
    assert before != after and len(after) == 13
