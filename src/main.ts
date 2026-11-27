import {
  waitForEvenAppBridge,
  TextContainerProperty,
  CreateStartUpPageContainer,
  TextContainerUpgrade,
  OsEventTypeList,
} from '@evenrealities/even_hub_sdk'
import { startSttStream } from './asr/stt'

// ─────────────────────────────────────────────────────────────
// TG Glance — Telegram digest for Even G2
//   DIGEST : one chat at a glance, swipe to browse, tap to reply
//   REPLY  : AI-drafted replies, tap to cycle, swipe up to send
//   SENT   : flash confirmation, back to digest
// ─────────────────────────────────────────────────────────────

const API = import.meta.env.VITE_API_URL as string || 'http://localhost:8798'

type Chat = {
  id: number; title: string; unread: number
  last_from: string; last_text: string; last_ts: number
  recent?: { from: string; text: string; ts: number }[]
}
type Mode = 'digest' | 'reply' | 'sent'

const bridge = await waitForEvenAppBridge()

let mode: Mode = 'digest'
let chats: Chat[] = []
let idx = 0            // current chat index in digest
let drafts: string[] = []
let draftIdx = 0
let sentTimer: number | null = null
let pollTimer: number | null = null

const screen = new TextContainerProperty({
  xPosition: 0, yPosition: 0, width: 576, height: 288,
  borderWidth: 0, borderColor: 5, paddingLength: 4,
  containerID: 1, containerName: 'screen',
  content: 'TG Glance\n\nConnecting…',
  isEventCapture: 1,
})

const created = await bridge.createStartUpPageContainer(
  new CreateStartUpPageContainer({ containerTotalNum: 1, textObject: [screen] }),
)
if (created !== 0) console.error('createStartUpPageContainer failed:', created)

// debounced render — BLE render queue is slow
let lastRender = ''
let renderTimer: number | null = null
let pending = ''
function render(content: string) {
  pending = content
  if (renderTimer !== null) return
  renderTimer = window.setTimeout(async () => {
    renderTimer = null
    if (pending === lastRender) return
    lastRender = pending
    await bridge.textContainerUpgrade(
      new TextContainerUpgrade({ containerID: 1, containerName: 'screen', content: pending }),
    )
  }, 120)
}

function truncate(s: string, n: number): string {
  return s.length > n ? s.slice(0, n - 1) + '…' : s
}

function renderDigest() {
  const totalUnread = chats.reduce((a, c) => a + c.unread, 0)
  if (!chats.length) {
    render('TG Glance\n\nNo messages yet.\n\nWaiting for new chats…')
    return
  }
  if (idx >= chats.length) idx = 0
  const c = chats[idx]
  const dot = c.unread > 0 ? '●' : '○'
  const from = c.recent && c.recent.length ? c.recent[c.recent.length - 1].from : c.last_from
  const text = c.recent && c.recent.length ? c.recent[c.recent.length - 1].text : c.last_text
  render(
    `TG Glance${totalUnread ? `   ${totalUnread} new` : ''}\n` +
    `────────────────────────────\n` +
    `${dot} ${c.title}\n\n` +
    `${from}: ${truncate(text, 110)}\n\n` +
    `${idx + 1}/${chats.length}   swipe: browse   tap: reply`,
  )
}

function renderReply() {
  const c = chats[idx]
  if (!c) { mode = 'digest'; renderDigest(); return }
  const d = drafts[draftIdx] || '…'
  render(
    `Reply → ${c.title}\n` +
    `────────────────────────────\n\n` +
    `"${truncate(d, 150)}"\n\n` +
    `AI draft ${draftIdx + 1}/${drafts.length || 1}\n` +
    `tap: next   swipe↑: send   swipe↓: back`,
  )
}

function renderSent() {
  render(`TG Glance\n\n────────────────────────────\n\n   [ Sent ]\n\n────────────────────────────`)
}

// ───────────────────── data ─────────────────────
async function poll() {
  try {
    const r = await fetch(`${API}/api/state`)
    const d = await r.json()
    const prevTop = chats.length ? chats[0].last_ts : 0
    chats = d.chats
    if (mode === 'digest') renderDigest()
    if (chats.length && chats[0].last_ts > prevTop && prevTop > 0 && mode === 'digest') {
      idx = 0 // jump to freshest
      renderDigest()
    }
  } catch { /* backend unreachable — keep last state */ }
}
pollTimer = window.setInterval(poll, 5000)
poll()

// ───────────────────── actions ─────────────────────
async function openReply() {
  const c = chats[idx]
  if (!c) return
  mode = 'reply'
  drafts = []
  draftIdx = 0
  renderReply()
  // fetch first AI draft immediately
  try {
    const r = await fetch(`${API}/api/draft`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chat_id: c.id }),
    })
    const d = await r.json()
    drafts = [d.draft]
    if (mode === 'reply') renderReply()
  } catch {
    drafts = ['(draft unavailable — swipe up to type)']
    renderReply()
  }
  await setMic(true)
}

async function nextDraft() {
  const c = chats[idx]
  if (!c) return
  // prefetch more variants as user cycles
  try {
    const r = await fetch(`${API}/api/draft`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chat_id: c.id }),
    })
    const d = await r.json()
    drafts.push(d.draft)
  } catch { /* keep cycling existing */ }
  draftIdx = (draftIdx + 1) % Math.max(drafts.length, 1)
  renderReply()
}

async function sendDraft() {
  const c = chats[idx]
  if (!c) return
  const text = drafts[draftIdx]
  if (!text) return
  try {
    await fetch(`${API}/send`.replace('/send', '/api/send'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chat_id: c.id, text }),
    })
  } catch { /* show sent anyway — optimistic */ }
  mode = 'sent'
  renderSent()
  if (sentTimer !== null) window.clearTimeout(sentTimer)
  sentTimer = window.setTimeout(() => {
    mode = 'digest'
    poll()
    renderDigest()
  }, 1200)
}

// ───────────────────── mic (voice reply) ─────────────────────
// Mic is live only in REPLY mode. Transcript arrives via stt.ts callback;
// a transcript becomes draft[0] so a swipe-up sends YOUR words.
let stt: ReturnType<typeof startSttStream> | null = null
let micManaged = false
async function setMic(on: boolean) {
  if (on && !stt) {
    try {
      stt = startSttStream(
      '',
      (snap: { finalText: string }) => {
        const text = snap?.finalText ?? ''
        if (mode === 'reply' && text.trim()) {
          drafts.unshift(text.trim())
          draftIdx = 0
          renderReply()
        }
      },
      err => console.error('stt:', err),
    )
      await bridge.audioControl(true)
      micManaged = true
    } catch (e) {
      console.error('mic init failed:', e)
      stt = null
    }
  } else if (!on && micManaged) {
    await bridge.audioControl(false)
    micManaged = false
  }
}

// ───────────────────── event routing ─────────────────────
function eventTypeOf(envelope?: { eventType?: OsEventTypeList }): OsEventTypeList | null {
  if (!envelope) return null
  return envelope.eventType ?? OsEventTypeList.CLICK_EVENT
}

const unsubscribe = bridge.onEvenHubEvent(event => {
  const pcm = event.audioEvent?.audioPcm
  if (pcm) stt?.sendPcm(pcm)

  const sysType = eventTypeOf(event.sysEvent)
  const textType = eventTypeOf(event.textEvent)

  if (sysType === OsEventTypeList.DOUBLE_CLICK_EVENT || textType === OsEventTypeList.DOUBLE_CLICK_EVENT) {
    bridge.shutDownPageContainer(1)
    return
  }

  const ev = sysType ?? textType

  if (mode === 'digest') {
    if (ev === OsEventTypeList.SCROLL_TOP_EVENT) {          // swipe up → next chat
      idx = (idx + 1) % Math.max(chats.length, 1)
      renderDigest()
    } else if (ev === OsEventTypeList.SCROLL_BOTTOM_EVENT) { // swipe down → prev
      idx = (idx - 1 + Math.max(chats.length, 1)) % Math.max(chats.length, 1)
      renderDigest()
    } else if (ev === OsEventTypeList.CLICK_EVENT) {
      openReply()
    }
  } else if (mode === 'reply') {
    if (ev === OsEventTypeList.CLICK_EVENT) {
      nextDraft()
    } else if (ev === OsEventTypeList.SCROLL_TOP_EVENT) {
      sendDraft()
    } else if (ev === OsEventTypeList.SCROLL_BOTTOM_EVENT) {
      mode = 'digest'
      renderDigest()
    }
  }

  if (sysType === OsEventTypeList.SYSTEM_EXIT_EVENT || sysType === OsEventTypeList.ABNORMAL_EXIT_EVENT) {
    if (pollTimer !== null) window.clearInterval(pollTimer)
    bridge.audioControl(false)
    stt?.close()
    unsubscribe()
  }
})

window.addEventListener('beforeunload', () => {
  if (pollTimer !== null) window.clearInterval(pollTimer)
  bridge.audioControl(false)
  stt?.close()
})
