"""Headless UI test with Streamlit AppTest: the app boots, discovers MCP tools, runs a query end to end."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")


def test_ui_end_to_end(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "fixture")
    monkeypatch.setenv("TTS_PROVIDER", "macos")
    at = AppTest.from_file(APP, default_timeout=240).run()
    assert not at.exception
    sidebar_md = " ".join(m.value for m in at.sidebar.markdown)
    assert "rag.search" in sidebar_md and "web.search" in sidebar_md          # MCP discovery visible
    btn = next(b for b in at.sidebar.button if "LEGO Classic World Fun" in b.label)
    btn.click().run()
    assert not at.exception
    assert len(at.dataframe) >= 1                                              # comparison table
    df = at.dataframe[0].value
    assert "Live price" in df.columns and df["Citation"].str.startswith("amz2020-").all()
    md = " ".join(m.value for m in at.markdown)
    assert "amz2020-" in md and "walmart.com" in md                             # private + live citations
    labels = " ".join(e.label for e in at.expander)
    for node in ("input_guard", "router", "planner", "retriever", "answerer", "critic", "output_guard", "tts"):
        assert node in labels                                                   # agent step log
