import streamlit as st
import requests

API_BASE = "http://localhost:8000"


# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="AI Chat",
    page_icon="💬",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ────────────────────────────────────────────────────────────────

st.markdown(
    """
    <style>
    /* Sidebar background */
    [data-testid="stSidebar"] {
        background-color: #1a1a2e;
    }
    [data-testid="stSidebar"] * {
        color: #e0e0f0 !important;
    }
    /* Thread buttons */
    .thread-btn > button {
        background: transparent !important;
        border: 1px solid #3a3a5c !important;
        border-radius: 8px !important;
        color: #c0c0e0 !important;
        text-align: left !important;
        width: 100% !important;
        padding: 8px 12px !important;
        margin-bottom: 4px !important;
        font-size: 0.85rem !important;
        transition: background 0.2s;
    }
    .thread-btn > button:hover {
        background: #2a2a4a !important;
    }
    .thread-btn-active > button {
        background: #2d2d6b !important;
        border-color: #5c5cff !important;
        color: #ffffff !important;
    }
    /* Remove default header padding */
    .block-container {
        padding-top: 1.5rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ── Session state ─────────────────────────────────────────────────────────────

if "active_thread_id" not in st.session_state:
    st.session_state.active_thread_id = None
if "threads" not in st.session_state:
    st.session_state.threads = []


# ── API helpers ───────────────────────────────────────────────────────────────

def fetch_threads() -> list:
    try:
        r = requests.get(f"{API_BASE}/threads", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.sidebar.error(f"Could not load threads: {e}")
        return []


def create_thread() -> dict | None:
    try:
        r = requests.post(f"{API_BASE}/threads", json={"title": "New Chat"}, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.error(f"Could not create thread: {e}")
        return None


def fetch_messages(thread_id: int) -> list:
    try:
        r = requests.get(f"{API_BASE}/threads/{thread_id}/messages", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.error(f"Could not load messages: {e}")
        return []


def send_message(thread_id: int, message: str) -> str | None:
    try:
        r = requests.post(
            f"{API_BASE}/chat",
            json={"thread_id": thread_id, "message": message},
            timeout=60,
        )
        r.raise_for_status()
        return r.json().get("response")
    except requests.exceptions.HTTPError as e:
        detail = e.response.json().get("detail", str(e)) if e.response else str(e)
        st.error(f"API error: {detail}")
        return None
    except Exception as e:
        st.error(f"Request failed: {e}")
        return None


# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("## 💬 AI Chat")
    st.divider()

    if st.button("＋  New Chat", use_container_width=True, type="primary"):
        new_thread = create_thread()
        if new_thread:
            st.session_state.active_thread_id = new_thread["id"]
            st.rerun()

    st.markdown("### Threads")

    threads = fetch_threads()
    st.session_state.threads = threads

    if not threads:
        st.caption("No threads yet. Start a new chat!")
    else:
        for thread in threads:
            is_active = thread["id"] == st.session_state.active_thread_id
            btn_class = "thread-btn-active" if is_active else "thread-btn"
            label = f"{'▶ ' if is_active else ''}{thread['title']}"

            with st.container():
                st.markdown(f'<div class="{btn_class}">', unsafe_allow_html=True)
                if st.button(label, key=f"thread_{thread['id']}", use_container_width=True):
                    st.session_state.active_thread_id = thread["id"]
                    st.rerun()
                st.markdown("</div>", unsafe_allow_html=True)


# ── Main chat area ────────────────────────────────────────────────────────────

active_id = st.session_state.active_thread_id

if active_id is None:
    # Welcome screen
    st.markdown(
        """
        <div style="display:flex;flex-direction:column;align-items:center;
                    justify-content:center;height:70vh;text-align:center;opacity:0.6;">
            <div style="font-size:3rem;">💬</div>
            <h2 style="margin:0.5rem 0;">Start a conversation</h2>
            <p style="color:#888;">Click <strong>＋ New Chat</strong> in the sidebar to begin.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
else:
    # Find current thread title for the header
    current_thread = next(
        (t for t in st.session_state.threads if t["id"] == active_id), None
    )
    thread_title = current_thread["title"] if current_thread else "Chat"

    st.markdown(f"### {thread_title}")
    st.divider()

    # Fetch and display messages
    messages = fetch_messages(active_id)

    if not messages:
        st.markdown(
            "<p style='color:#888;text-align:center;margin-top:2rem;'>"
            "Send a message to start the conversation.</p>",
            unsafe_allow_html=True,
        )
    else:
        for msg in messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

    # Chat input
    user_input = st.chat_input("Message the AI…")
    if user_input:
        if not user_input.strip():
            st.warning("Please type a message before sending.")
        else:
            # Optimistically render the user message
            with st.chat_message("user"):
                st.markdown(user_input)

            with st.chat_message("assistant"):
                with st.spinner("Thinking…"):
                    reply = send_message(active_id, user_input)
                if reply:
                    st.markdown(reply)
                else:
                    st.error("No response received from the assistant.")

            # Refresh to get updated thread title and sync state
            st.rerun()
