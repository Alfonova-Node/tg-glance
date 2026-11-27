# TG Glance — Your Telegram, at a glance

**Even Realities "Heads Up" Hackathon · Track 1: Messaging & News · Best Telegram Integration**

TG Glance puts your Telegram on the Even G2 smart glasses: the chats you pick,
one message at a glance, and replies you approve with a single tap.

> **AI decides the draft. You decide in one tap.**

## What it does

- **Digest view** — the newest message from each chat you follow, one chat at a
  time on the 576×288 monochrome display. Unread count up top, unread dot per chat.
- **Browse at a glance** — swipe up / down on the glasses touchpad (or the R1
  ring) to move between chats. No phone needed.
- **Reply in one tap** — tap to open a reply. The backend drafts an answer with
  an LLM (style cycles: casual → friendly → professional). Tap to cycle drafts,
  **swipe up to send**. No dictation, no keyboard.
- **Voice reply (optional)** — the G2 mic streams 16 kHz PCM; TG Glance detects
  end-of-utterance by silence and transcribes it via Whisper on the backend.
  Your words become the draft.
- **Best Telegram integration** — built entirely on the Telegram Bot API:
  accounts, groups and channels the bot is in; sends go out as real Telegram
  messages.

## Architecture

```
┌─────────────┐   BLE    ┌──────────────┐  HTTPS (whitelisted)  ┌───────────────┐
│  Even G2    │ ◄──────► │ Even Realities│ ────────────────────► │ TG Glance     │
│  glasses    │          │ App (WebView) │   REST + CORS         │ backend       │
└─────────────┘          └──────────────┘                        │  :8798        │
                                                                 │ ├ Telegram    │
   tap / swipe / ring ──► Even Hub SDK ──► app state machine     │ │   Bot API   │
   mic PCM s16le 16kHz ──► audioControl(true) ──► /api/stt       │ ├ LLM drafts  │
                                                                 │ │  (xrouter)  │
                                                                 │ └ Whisper STT  │
                                                                 └───────────────┘
```

- **App** (`src/`) — Vite + TypeScript + `@evenrealities/even_hub_sdk`.
  A single text container re-rendered through `textContainerUpgrade`
  (flicker-free, debounced 120 ms for the BLE render queue). A three-state
  machine: `digest → reply → sent`.
- **Backend** (`backend/server.py`) — dependency-free Python 3 stdlib server.
  Long-polls the Telegram Bot API, exposes `/api/state`, `/api/draft`,
  `/api/send`, `/api/stt` with CORS. LLM drafts via an OpenAI-compatible
  gateway. **Mock mode** (no token) seeds a demo workspace so anyone can run
  the full loop in the simulator without a bot.

## Gestures

| Gesture | Digest | Reply |
|---|---|---|
| Swipe up | next chat | **send draft** |
| Swipe down | previous chat | back to digest |
| Tap | open reply | next AI draft |
| Double-tap | exit app | exit app |

## Run it

### 1. Backend

```bash
cd backend
/usr/bin/python3 server.py          # mock mode — seeded demo chats
# or real Telegram:
TG_BOT_TOKEN=123:ABC /usr/bin/python3 server.py
```

Then DM your bot (or add it to a group) — messages show up in the digest.

### 2. App in the simulator

```bash
npm install
npm run dev                         # Vite on :5173
evenhub-simulator http://localhost:5173
```

Use the simulator buttons (Up / Down / Click / Double Click) to drive the app.

### 3. On real G2 glasses

```bash
npm run build
evenhub pack app.json dist -o tg-glance.ehpk
# QR sideload for dev testing:
evenhub qr --url "http://<YOUR-LAN-IP>:5173"
```

`app.json` whitelists the backend host — point it at wherever your backend
runs (LAN IP for on-device testing).

## What existed before the hackathon (Nov 23)

- Nothing project-specific. The app and backend were written during build week.
- The LLM gateway (xrouter) and the machine it runs on predate the hackathon;
  both are generic infrastructure, not hackathon code.
- The demo Telegram accounts used to exercise group flows are the developer's
  own test accounts.

## Money & privacy safety

- No funds, no trading, no financial advice — read/reply messaging only.
- The backend holds only what the bot sees; nothing is persisted beyond an
  in-memory ring buffer of the last messages per chat.
- API keys live on the backend only; the glasses app ships with none.
- Demo content uses synthetic/mock chats (mock mode) or the developer's own
  test conversations.

## Feature requests for the platform APIs (optional submission item)

1. **Per-app notification events** — today an app can't observe notifications
   from other apps; a system-level "new message" hook for opted-in apps would
   remove the need for a backend bridge entirely.
2. **Persistent background subscription** — one app on screen at a time means
   a digest app dies when the user switches away; a low-power background
   badge/count API would fit the glanceable use case.
3. **On-device wake word** — mic PCM streaming is great, but a hardware
   VAD/wake-word gate would save battery on voice-first flows.
4. **Text input primitive** — a system voice-dictation overlay (like the exit
   dialog) so apps don't each ship their own STT.
5. **Richer list container styling** — per-row unread dots/badges in
   `ListContainerProperty` for inbox-style UIs.

## Team

Built solo by **@zacky_alfonodes** (Alfonova Node) for the Heads Up hackathon.

## License

MIT
