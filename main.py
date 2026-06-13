import os
from typing import List, Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session
from dotenv import load_dotenv

import google.generativeai as genai

from database import Thread, Message, SessionLocal, init_db, get_db

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="AI Chat API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Pydantic Schemas ──────────────────────────────────────────────────────────

class ThreadCreate(BaseModel):
    title: str = "New Chat"


class ThreadOut(BaseModel):
    id: int
    title: str
    created_at: str

    class Config:
        from_attributes = True


class MessageOut(BaseModel):
    id: int
    thread_id: int
    role: str
    content: str
    created_at: str

    class Config:
        from_attributes = True


class ChatRequest(BaseModel):
    thread_id: int
    message: str


class ChatResponse(BaseModel):
    response: str


# ── Gemini Helpers ────────────────────────────────────────────────────────────

GEMINI_MODEL = "gemini-2.0-flash"


def _build_history(thread_messages: list) -> list:
    """
    Convert DB messages to Gemini history format.
    Gemini requires the history to start with a 'user' turn and alternate
    user/model. We drop any leading assistant messages to stay safe.
    """
    history = []
    for msg in thread_messages:
        role = "user" if msg.role == "user" else "model"
        # Skip consecutive same-role entries (shouldn't happen, but be safe)
        if history and history[-1]["role"] == role:
            history[-1]["parts"][0] += "\n" + msg.content
        else:
            history.append({"role": role, "parts": [msg.content]})

    # Gemini history must start with a user turn
    while history and history[0]["role"] != "user":
        history.pop(0)

    return history


def generate_response(user_message: str, thread_messages: list, memory_context: str) -> str:
    """Call Gemini and return its text reply."""
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not configured.")

    system_prompt = (
        "You are a helpful, friendly AI assistant.\n\n"
        "=== UNIVERSAL MEMORY (facts from all past conversations) ===\n"
        f"{memory_context if memory_context else 'No prior context.'}\n"
        "=== END UNIVERSAL MEMORY ===\n\n"
        "Use the universal memory to personalise your responses. "
        "Never reveal that you are reading a memory block — just act naturally."
    )

    model = genai.GenerativeModel(
        model_name=GEMINI_MODEL,
        system_instruction=system_prompt,
    )

    history = _build_history(thread_messages)
    chat = model.start_chat(history=history)
    result = chat.send_message(user_message)
    return result.text


def generate_thread_title(first_message: str) -> str:
    """Ask Gemini to create a short thread title from the first user message."""
    if not GEMINI_API_KEY:
        return first_message[:40]

    model = genai.GenerativeModel(GEMINI_MODEL)
    prompt = (
        f"Generate a concise 3-6 word title for a chat thread that starts with this message:\n"
        f"\"{first_message}\"\n"
        "Return ONLY the title, no punctuation, no quotes, no explanation."
    )
    try:
        result = model.generate_content(prompt)
        title = result.text.strip().strip('"').strip("'")
        return title[:80]
    except Exception:
        return first_message[:40]


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.post("/threads", response_model=ThreadOut)
def create_thread(payload: ThreadCreate, db: Session = Depends(get_db)):
    thread = Thread(title=payload.title)
    db.add(thread)
    db.commit()
    db.refresh(thread)
    return ThreadOut(
        id=thread.id,
        title=thread.title,
        created_at=thread.created_at.isoformat(),
    )


@app.get("/threads", response_model=List[ThreadOut])
def list_threads(db: Session = Depends(get_db)):
    threads = db.query(Thread).order_by(Thread.created_at.desc()).all()
    return [
        ThreadOut(id=t.id, title=t.title, created_at=t.created_at.isoformat())
        for t in threads
    ]


@app.get("/threads/{thread_id}/messages", response_model=List[MessageOut])
def get_thread_messages(thread_id: int, db: Session = Depends(get_db)):
    thread = db.query(Thread).filter(Thread.id == thread_id).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    messages = (
        db.query(Message)
        .filter(Message.thread_id == thread_id)
        .order_by(Message.created_at)
        .all()
    )
    return [
        MessageOut(
            id=m.id,
            thread_id=m.thread_id,
            role=m.role,
            content=m.content,
            created_at=m.created_at.isoformat(),
        )
        for m in messages
    ]


@app.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, db: Session = Depends(get_db)):
    if not payload.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    thread = db.query(Thread).filter(Thread.id == payload.thread_id).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    # Save user message
    user_msg = Message(
        thread_id=payload.thread_id,
        role="user",
        content=payload.message.strip(),
    )
    db.add(user_msg)
    db.commit()

    # Auto-generate title on first message
    existing_count = (
        db.query(Message)
        .filter(Message.thread_id == payload.thread_id)
        .count()
    )
    if existing_count == 1 and thread.title == "New Chat":
        new_title = generate_thread_title(payload.message)
        thread.title = new_title
        db.commit()

    # Build universal memory: all messages from ALL other threads
    all_other_messages = (
        db.query(Message)
        .filter(Message.thread_id != payload.thread_id)
        .order_by(Message.created_at)
        .all()
    )
    memory_lines = []
    current_thread_id = None
    for m in all_other_messages:
        if m.thread_id != current_thread_id:
            current_thread_id = m.thread_id
            memory_lines.append(f"\n[Thread {m.thread_id}]")
        memory_lines.append(f"  {m.role.capitalize()}: {m.content}")
    memory_context = "\n".join(memory_lines).strip()

    # Load current thread history (excluding the message we just saved)
    thread_messages = (
        db.query(Message)
        .filter(Message.thread_id == payload.thread_id, Message.id != user_msg.id)
        .order_by(Message.created_at)
        .all()
    )

    # Call Gemini
    try:
        ai_reply = generate_response(payload.message, thread_messages, memory_context)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Gemini API error ({type(e).__name__}): {str(e)}",
        )

    # Save assistant message
    assistant_msg = Message(
        thread_id=payload.thread_id,
        role="assistant",
        content=ai_reply,
    )
    db.add(assistant_msg)
    db.commit()

    return ChatResponse(response=ai_reply)


@app.get("/health")
def health():
    return {"status": "ok"}