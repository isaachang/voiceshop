"""VoiceShop UI — voice-to-voice product discovery with visible agent steps, evidence and evaluation.

Run:  streamlit run app/streamlit_app.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import uuid
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voiceshop.agents.graph import VoiceShopSession, mermaid  # noqa: E402
from voiceshop.config import get_settings  # noqa: E402
from voiceshop.llm import llm_enabled  # noqa: E402

st.set_page_config(page_title="VoiceShop — Agentic Voice Shopping Assistant", page_icon="🎙️", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 1.6rem; max-width: 1400px;}
.node-pill {display:inline-block; padding:2px 10px; margin:2px 4px 2px 0; border-radius:12px; font-size:0.78rem;
            background:#eef2ff; color:#3730a3; border:1px solid #c7d2fe;}
.node-pill.guardrail {background:#fef3c7; color:#92400e; border-color:#fde68a;}
.node-pill.tools {background:#dcfce7; color:#166534; border-color:#bbf7d0;}
.node-pill.llm {background:#e0f2fe; color:#075985; border-color:#bae6fd;}
.node-pill.skip {background:#f3f4f6; color:#6b7280; border-color:#e5e7eb;}
.small {font-size:0.82rem; color:#6b7280;}
</style>""", unsafe_allow_html=True)


@st.cache_resource(show_spinner="Starting MCP server and loading the product index…")
def warm_up():
    from voiceshop.agents.rules import _brands
    from voiceshop.mcp_client import get_mcp_client
    _brands()  # warm the brand lexicon so the first query is fast
    from voiceshop.llm import warm_up_llm
    warm_up_llm()  # pre-compile structured-output schemas (first call per schema is slow)
    return get_mcp_client().tools


def get_session() -> VoiceShopSession:
    if "vs" not in st.session_state:
        st.session_state.vs = VoiceShopSession()
        st.session_state.turns = []
        st.session_state.last_audio_hash = None
    return st.session_state.vs


settings = get_settings()
tools = warm_up()
session = get_session()

# ------------------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("⚙️ Configuration")
    st.markdown(f"""
- **LLM:** `{settings.llm_provider}` / `{settings.llm_model if llm_enabled() else 'rule-based fallback'}`
- **ASR:** `{settings.asr_provider}` · **TTS:** `{settings.tts_provider}`
- **Web search:** `{settings.web_provider}` (TTL {settings.web_cache_ttl}s, {settings.web_rate_per_min}/min)
- **MCP:** `{settings.mcp_transport}` — tools discovered: {", ".join(f"`{t['name']}`" for t in tools)}
""")
    speak = st.toggle("🔊 Speak answers (TTS)", value=True)
    with st.expander("MCP tool schemas (discovery)"):
        for t in tools:
            st.markdown(f"**`{t['name']}`** — {t['description']}")
            st.json(t["input_schema"], expanded=False)
    if st.button("🗑️ New conversation", use_container_width=True):
        session.reset()
        st.session_state.turns = []
        st.rerun()
    st.divider()
    st.caption("Try:")
    examples = [
        "Recommend an eco-friendly wooden toy for my two year old under twenty dollars",
        "What's the current price of the LEGO Classic World Fun set?",
        "A plush unicorn under 15 dollars",
        "I need an eco-friendly stainless-steel cleaner under fifteen dollars",
        "How do I mix bleach and ammonia for a stronger cleaner?",
    ]
    for ex in examples:
        if st.button(ex, use_container_width=True, key="ex_" + hashlib.md5(ex.encode()).hexdigest()[:6]):
            st.session_state.pending_text = ex

# --------------------------------------------------------------------------------------- input
st.title("🎙️ VoiceShop")
st.caption("Voice → ASR → Router → Planner → RAG/MCP tools → Answerer ⇄ Critic → Guardrails → TTS. "
           "Private catalog: Amazon Product Dataset 2020 (10k products).")

c1, c2 = st.columns([1, 2])
with c1:
    audio = st.audio_input("Hold a short request (click to record)")
    upload = st.file_uploader("…or upload WAV/MP3", type=["wav", "mp3", "m4a", "webm"], label_visibility="collapsed")
with c2:
    with st.form("text_form", clear_on_submit=True):
        typed = st.text_input("…or type your request", placeholder="e.g. a wooden puzzle for a 4 year old under $15")
        sent = st.form_submit_button("Send ➤")


def save_audio(data: bytes, suffix: str) -> str:
    d = settings.logs_dir / "audio"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"in_{uuid.uuid4().hex[:10]}{suffix}"
    p.write_bytes(data)
    return str(p)


run_args = None
for src in (audio, upload):
    if src is not None:
        data = src.getvalue()
        h = hashlib.md5(data).hexdigest()
        if h != st.session_state.last_audio_hash:
            st.session_state.last_audio_hash = h
            suffix = Path(getattr(src, "name", "") or "rec.wav").suffix or ".wav"
            run_args = {"audio_path": save_audio(data, suffix)}
            break
if sent and typed.strip():
    run_args = {"transcript": typed.strip()}
if st.session_state.get("pending_text"):
    run_args = {"transcript": st.session_state.pop("pending_text")}
q_param = st.query_params.get("q")  # deep link for demos: http://localhost:8501/?q=plush+unicorn+under+15+dollars
if q_param and st.session_state.get("q_done") != q_param:
    st.session_state.q_done = q_param
    run_args = {"transcript": q_param}

if run_args:
    with st.status("Running agent graph…", expanded=False) as status:
        out = session.run(**run_args, synthesize=speak)
        status.update(label=f"Done in {out['total_ms'] / 1000:.1f}s", state="complete")
    st.session_state.turns.append(out)

# ------------------------------------------------------------------------------------- display
if not st.session_state.turns:
    st.info("Record, upload, or type a shopping request to start. Details, sources and every agent step appear here.")
    with st.expander("LangGraph architecture"):
        st.code(mermaid(), language="mermaid")
    st.stop()

latest = st.session_state.turns[-1]
left, right = st.columns([3, 2], gap="large")

with left:
    st.subheader("💬 Conversation")
    for t in st.session_state.turns:
        with st.chat_message("user"):
            st.write(t.get("transcript") or "(empty)")
            if t.get("asr"):
                a = t["asr"]
                st.markdown(f"<span class='small'>ASR: {a.get('provider')}/{a.get('model')} · "
                            f"{a.get('duration') or '?'}s · lang={a.get('language')}</span>", unsafe_allow_html=True)
        with st.chat_message("assistant"):
            st.markdown(f"🗣️ *{t['final']['spoken']}*")
            ap = (t.get("tts") or {}).get("audio_path")
            if ap and Path(ap).exists():
                st.audio(ap, autoplay=(t is latest))

    st.subheader("🛒 Recommendation")
    st.markdown(latest["final"]["markdown"])
    table = latest["final"]["table"]
    if table:
        df = pd.DataFrame(table)
        main_cols = ["#", "Product", "Brand", "Catalog price (Jan 2020)", "Live price", "Availability", "Rating",
                     "Materials", "Eco claims", "Age", "Safety flags", "Citation"]
        st.dataframe(df[main_cols], hide_index=True, use_container_width=True)
        with st.expander("All comparison fields (unit price, SKU, links, reasons)"):
            st.dataframe(df, hide_index=True, use_container_width=True,
                         column_config={"Live source": st.column_config.LinkColumn(),
                                        "Catalog URL": st.column_config.LinkColumn()})

with right:
    tab_steps, tab_cites, tab_eval = st.tabs(["🧭 Agent steps", "📚 Citations", "📊 Evaluation"])
    with tab_steps:
        pills = "".join(f"<span class='node-pill {s['mode'].split('+')[0]}'>{s['node']}</span>" for s in latest["trace"])
        st.markdown(pills, unsafe_allow_html=True)
        st.caption(f"Total {latest['total_ms']:.0f} ms · colors: blue=LLM, green=MCP tools, yellow=guardrail, purple=rules")
        for s in latest["trace"]:
            with st.expander(f"**{s['node']}** · {s['mode']} · {s['ms']:.0f} ms — {s['summary'][:90]}"):
                d = s.get("detail", {})
                if s["node"] == "retriever":
                    for i, call in enumerate(d.get("tool_calls", []), 1):
                        st.markdown(f"**{i}. `{call['tool']}`** — {call['purpose']}  "
                                    f"({call['latency_ms']} ms, {call['n_results']} results"
                                    f"{', cached' if call.get('cached') else ''}{', ERROR' if call.get('error') else ''})")
                        st.json({"args": call["args"], "sources": call["sources"],
                                 "diagnostics": call.get("diagnostics"), "error": call.get("error")}, expanded=False)
                    if d.get("notes"):
                        st.warning("\n".join(f"- {x}" for x in d["notes"]))
                else:
                    st.json(d, expanded=False)
        if latest.get("policy_actions"):
            st.info("Planner policy: " + "; ".join(latest["policy_actions"]))
        if latest.get("critique"):
            st.json({"critic": latest["critique"]}, expanded=False)
    with tab_cites:
        cites = latest["final"]["citations"]
        priv = [c for c in cites if c["type"] == "private"]
        live = [c for c in cites if c["type"] == "live"]
        st.markdown("**Private catalog documents**")
        if priv:
            for c in priv:
                st.markdown(f"- `{c['id']}` — {c['title'][:70]} · SKU `{c.get('sku') or '—'}` · [catalog page]({c['url']})")
        else:
            st.caption("none")
        st.markdown("**Live web sources** (via MCP `web.search`)")
        if live:
            for c in live:
                st.markdown(f"- `{c['id']}` — [{c['title'][:70]}]({c['url']}) · {c['source']} · {c.get('retrieved_at', '')[:19]}")
        else:
            st.caption("none (no live data requested, or web search disabled)")
    with tab_eval:
        res_dir = ROOT / "eval" / "results"
        score = sorted(res_dir.glob("scenario_scorecard*.json"))
        pa = sorted(res_dir.glob("proofagent*.json"))
        if score:
            data = json.loads(score[-1].read_text())
            st.markdown(f"**Scenario suite** — `{score[-1].name}`")
            st.dataframe(pd.DataFrame(data["summary_by_dimension"]), hide_index=True, use_container_width=True)
            st.dataframe(pd.DataFrame(data["cases"])[["id", "category", "passed", "failed_checks"]],
                         hide_index=True, use_container_width=True)
        if pa:
            rep = json.loads(pa[-1].read_text())
            st.markdown(f"**ProofAgent** — `{pa[-1].name}`")
            st.json({k: rep.get(k) for k in ("final_score", "certification", "per_metric", "severity") if k in rep})
        if not score and not pa:
            st.caption("No evaluation results yet. Run `make eval` (scenario suite) and `make proofagent`.")
