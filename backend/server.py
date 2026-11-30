#!/usr/bin/env python3.10
"""
TG Glance backend — Telegram digest service for Even G2 smart glasses.

Modes:
  - BOT  : TG_BOT_TOKEN set -> real Telegram Bot API (long-poll getUpdates)
  - MOCK : no token -> seeded demo data + simulated incoming traffic

Endpoints (CORS enabled — the glasses WebView fetches these):
  GET  /api/state            -> {chats:[{id,title,unread,last_from,last_text,last_ts}], now}
  POST /api/draft {chat_id}  -> {draft}   AI-drafted reply via xrouter (cycles variants)
  POST /api/send {chat_id,text}        -> {ok}
  POST /api/stt  (base64 PCM)-> {text}   16kHz s16le mono PCM -> transcript

Run:  /usr/bin/python3 server.py   (port 8798)
"""
import json, os, time, base64, struct, threading, urllib.request, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("TG_GLANCE_PORT", "8798"))
BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
XROUTER = os.environ.get("XROUTER_URL", "http://127.0.0.1:20130")
XROUTER_KEY = open("/root/.secrets/xrouter_key").read().strip() if os.path.exists("/root/.secrets/xrouter_key") else ""
XROUTER_MODEL = os.environ.get("XROUTER_MODEL", "fp/deepseek-v4.1-flash")

LOCK = threading.Lock()
CHATS = {}          # id -> {id,title,unread,messages:[{from,text,ts}]}
DRAFT_IDX = {}      # chat_id -> variant counter

MOCK_SEED = [
    {"id": -1001, "title": "Dev Team", "messages": [
        {"from": "Alice", "text": "Deploy is live on staging 🚀", "ts": time.time()-300},
        {"from": "Bob", "text": "Nice. Did the migration run clean?", "ts": time.time()-240},
        {"from": "Alice", "text": "Yep, 0 errors. Can you review the PR when you get a sec?", "ts": time.time()-120},
    ]},
    {"id": -1002, "title": "Crypto Calls", "messages": [
        {"from": "Max", "text": "HSK breaking out of the range, volume picking up", "ts": time.time()-600},
        {"from": "Nina", "text": "Bought the retest. Stop under 1.28", "ts": time.time()-450},
        {"from": "Max", "text": "Same. TP at the weekly high for me", "ts": time.time()-200},
    ]},
    {"id": -1003, "title": "Mom", "messages": [
        {"from": "Mom", "text": "Dinner Sunday? Your sister is coming too", "ts": time.time()-900},
    ]},
    {"id": -1004, "title": "News Digest", "messages": [
        {"from": "Digest", "text": "Even Realities opens G2 dev platform — smart glasses get an app store", "ts": time.time()-1500},
        {"from": "Digest", "text": "Markets: Asia mixed, tech leads; oil slips on supply news", "ts": time.time()-800},
    ]},
]

MOCK_INCOMING = [
    (-1001, "Dave", "Standup moved to 10:30 today"),
    (-1002, "Nina", "TP hit on HSK, +90 bps 🎯"),
    (-1003, "Mom", "Don't forget your jacket, it's cold"),
    (-1001, "Alice", "PR approved, merging now"),
]

# ─────────────────────────── Telegram Bot API ───────────────────────────
TG_API = "https://api.telegram.org/bot{}/{}"

def tg(method, **params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(TG_API.format(BOT_TOKEN, method), data=data)
    with urllib.request.urlopen(req, timeout=35) as r:
        return json.loads(r.read().decode())

def bot_poller():
    offset = 0
    while True:
        try:
            res = tg("getUpdates", offset=offset, timeout=25,
                     allowed_updates=json.dumps(["message"])) or {}
            for u in res.get("result", []):
                offset = u["update_id"] + 1
                m = u.get("message")
                if not m or not m.get("text"):
                    continue
                chat = m["chat"]
                cid = chat["id"]
                with LOCK:
                    c = CHATS.setdefault(cid, {"id": cid, "title": chat.get("title") or chat.get("first_name") or str(cid), "unread": 0, "messages": []})
                    c["messages"].append({"from": m["from"].get("first_name") or "?", "text": m["text"][:300], "ts": m["date"]})
                    if not m["from"].get("is_bot"):
                        c["unread"] += 1
        except Exception as e:
            time.sleep(5)

def bot_send(chat_id, text):
    tg("sendMessage", chat_id=chat_id, text=text[:4000])

# ─────────────────────────── mock traffic ───────────────────────────
def mock_traffic():
    i = 0
    while True:
        time.sleep(40)
        cid, frm, text = MOCK_INCOMING[i % len(MOCK_INCOMING)]
        i += 1
        with LOCK:
            c = CHATS.get(cid)
            if c:
                c["messages"].append({"from": frm, "text": text, "ts": time.time()})
                c["unread"] += 1

# ─────────────────────────── AI drafts ───────────────────────────
DRAFT_STYLES = ["short and casual", "friendly with one emoji", "brief and professional"]

# Offline fallback drafts (used when no LLM backend is reachable) — one per style,
# so the tap-to-cycle mechanic still demonstrates all three tones without any
# external service.
FALLBACK_DRAFTS = [
    "Sure, on it!",
    "Sounds good — I'll take care of it today! 👍",
    "Understood. I will follow up shortly.",
]

def llm_draft(chat_title, last_msgs, variant):
    style = DRAFT_STYLES[variant % len(DRAFT_STYLES)]
    convo = "\n".join(f"{m['from']}: {m['text']}" for m in last_msgs[-6:])
    prompt = (
        f"You are replying in the Telegram chat '{chat_title}'. Recent messages:\n{convo}\n\n"
        f"Write ONE reply in a {style} tone. Max 25 words. Output ONLY the reply text, no quotes, no explanation."
    )
    body = json.dumps({"model": XROUTER_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 400}).encode()
    req = urllib.request.Request(XROUTER + "/v1/chat/completions", data=body,
                                 headers={"Authorization": "Bearer " + XROUTER_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    # plain JSON response
    try:
        res = json.loads(raw)
        if isinstance(res, dict) and res.get("choices"):
            return res["choices"][0]["message"]["content"].strip()
    except Exception:
        pass
    # SSE stream response
    txt = _sse_parse(raw)
    return txt.strip() or "Sounds good!"

# naive SSE parse fallback
def _sse_parse(raw_bytes):
    out = ""
    for line in raw_bytes.decode("utf8", "ignore").splitlines():
        if line.startswith("data: ") and '"content"' in line:
            try:
                d = json.loads(line[6:])
                out += d["choices"][0]["message"].get("content") or ""
            except Exception:
                pass
    return out

# ─────────────────────────── Whisper STT ───────────────────────────
_WHISPER = {"model": None, "lock": threading.Lock()}

def whisper_transcribe(pcm_bytes, rate=16000):
    """s16le mono PCM -> text via faster-whisper tiny (lazy, CPU int8)."""
    import numpy as np
    with _WHISPER["lock"]:
        if _WHISPER["model"] is None:
            from faster_whisper import WhisperModel
            _WHISPER["model"] = WhisperModel("tiny", device="cpu", compute_type="int8")
    audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    segments, _info = _WHISPER["model"].transcribe(audio, language="en", beam_size=1)
    return " ".join(s.text.strip() for s in segments).strip()

# ─────────────────────────── naive PCM -> words (fallback STT) ───────────────────────────
# Full ASR needs whisper; without it we detect speech vs silence so the app can
# still gate the flow. Real transcript requires VITE_STT or whisper backend.
def pcm_has_speech(b64):
    try:
        raw = base64.b64decode(b64)
        n = len(raw) // 2
        if n < 100:
            return False
        vals = struct.unpack("<%dh" % n, raw[: n * 2])
        rms = (sum(v * v for v in vals) / n) ** 0.5
        return rms > 300
    except Exception:
        return False

# ─────────────────────────── HTTP ───────────────────────────
class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass

    def do_OPTIONS(self):
        self.send_response(204); self._cors(); self.end_headers()

    def do_GET(self):
        if self.path == "/api/state":
            with LOCK:
                chats = []
                for c in CHATS.values():
                    last = c["messages"][-1] if c["messages"] else {"from": "", "text": "", "ts": 0}
                    chats.append({"id": c["id"], "title": c["title"], "unread": c["unread"],
                                  "last_from": last["from"], "last_text": last["text"][:160],
                                  "last_ts": last["ts"], "recent": c["messages"][-6:]})
                chats.sort(key=lambda c: -c["last_ts"])
            self._json({"mode": "bot" if BOT_TOKEN else "mock", "chats": chats, "now": time.time()})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        ln = int(self.headers.get("Content-Length", 0) or 0)
        try:
            body = json.loads(self.rfile.read(ln) or b"{}")
        except Exception:
            body = {}
        if self.path == "/api/draft":
            cid = body.get("chat_id")
            with LOCK:
                c = CHATS.get(cid)
                idx = DRAFT_IDX.get(cid, 0)
                DRAFT_IDX[cid] = idx + 1
                msgs = list(c["messages"]) if c else []
                title = c["title"] if c else "chat"
            try:
                draft = llm_draft(title, msgs, idx)
            except Exception:
                draft = FALLBACK_DRAFTS[idx % len(FALLBACK_DRAFTS)]
            self._json({"draft": draft, "variant": idx % len(DRAFT_STYLES)})
        elif self.path == "/api/send":
            cid, text = body.get("chat_id"), (body.get("text") or "").strip()
            if not text:
                self._json({"ok": False, "error": "empty"}, 400); return
            with LOCK:
                c = CHATS.get(cid)
                if c:
                    c["messages"].append({"from": "You (G2)", "text": text[:300], "ts": time.time()})
                    c["unread"] = 0
            if BOT_TOKEN:
                try: bot_send(cid, text)
                except Exception: pass
            self._json({"ok": True})
        elif self.path == "/api/stt":
            b64 = body.get("pcm", "")
            try:
                raw = base64.b64decode(b64)
                text = whisper_transcribe(raw, int(body.get("rate", 16000)))
            except Exception as e:
                text = ""
                print("[stt] error:", e)
            self._json({"text": text, "speech": bool(text) or pcm_has_speech(b64)})
        elif self.path == "/api/markread":
            with LOCK:
                c = CHATS.get(body.get("chat_id"))
                if c: c["unread"] = 0
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)

def main():
    if BOT_TOKEN:
        threading.Thread(target=bot_poller, daemon=True).start()
        try:
            me = tg("getMe"); print("[bot mode] @" + me["result"]["username"])
        except Exception as e:
            print("[bot mode] token error:", e); return
    else:
        print("[mock mode] no TG_BOT_TOKEN — seeded demo data")
        for seed in MOCK_SEED:
            CHATS[seed["id"]] = {"id": seed["id"], "title": seed["title"],
                                 "unread": 1 if seed["id"] in (-1001, -1003) else 0,
                                 "messages": list(seed["messages"])}
        threading.Thread(target=mock_traffic, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[tg-glance] listening on :{PORT}")
    srv.serve_forever()

if __name__ == "__main__":
    main()
