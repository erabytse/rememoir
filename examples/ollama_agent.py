"""A minimal local agent with long-term memory (Ollama + Rememoir).

    ollama pull bge-m3 && ollama pull gemma3:4b
    python examples/ollama_agent.py
"""

import json
import urllib.request

from erabytse_rememoir import Memory, OllamaEmbedder

OLLAMA = "http://127.0.0.1:11434"
CHAT_MODEL = "gemma3:4b"

mem = Memory("agent_memory.db", embedder=OllamaEmbedder("bge-m3", url=OLLAMA))


def chat(messages):
    req = urllib.request.Request(
        f"{OLLAMA}/api/chat",
        data=json.dumps({"model": CHAT_MODEL, "messages": messages, "stream": False}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())["message"]["content"]


def answer(user_text: str, user: str = "me") -> str:
    hits = mem.search(user_text, namespace=user, limit=5, min_similarity=0.45)
    context = "\n".join(f"- ({h.record.kind}, {h.record.created_at[:10]}) {h.record.content}" for h in hits)
    reply = chat([
        {"role": "system", "content": "You are a helpful local assistant. Use the memories below when relevant.\n"
                                      f"Memories:\n{context or '(none)'}"},
        {"role": "user", "content": user_text},
    ])
    mem.add(user_text, kind="conversation", namespace=user, source="user")
    mem.add(reply, kind="conversation", namespace=user, source="agent", expires_at=None)
    return reply


if __name__ == "__main__":
    while True:
        text = input("you> ").strip()
        if not text:
            break
        print("agent>", answer(text))
