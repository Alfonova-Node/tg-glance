// Speech-to-text client for the G2 microphone.
//
// The G2 mic emits PCM s16le @ 16 kHz, mono via `bridge.audioControl(true)`.
// Each onEvenHubEvent callback with `audioEvent.audioPcm` delivers a chunk.
//
// TG Glance implementation: buffer PCM, detect end-of-utterance by RMS
// silence (~1.4 s), then POST the utterance (base64) to the TG Glance
// backend (/api/stt). The backend runs Whisper when available; otherwise
// it reports speech/silence only and the app falls back to AI drafts.

export interface SttSnapshot {
  finalText: string
  interimText: string
  finished: boolean
}

export interface SttClient {
  sendPcm(chunk: Uint8Array): void
  close(): void
}

const SILENCE_MS = 1400
const MAX_UTTERANCE_MS = 9000
const RATE = 16000 // PCM samples per second (s16le mono)

export function startSttStream(
  _apiKey: string,
  onSnapshot: (snap: SttSnapshot) => void,
  _onError?: (err: unknown) => void,
): SttClient {
  let buffer: number[] = []
  let speaking = false
  let silenceMs = 0
  let utterMs = 0
  let closed = false

  function rms(chunk: Uint8Array): number {
    const n = Math.floor(chunk.length / 2)
    if (!n) return 0
    let acc = 0
    for (let i = 0; i < n; i++) {
      const v = chunk[i * 2] | (chunk[i * 2 + 1] << 8)
      acc += v * v
    }
    return Math.sqrt(acc / n)
  }

  function chunkMs(chunk: Uint8Array): number {
    return (chunk.length / 2 / RATE) * 1000
  }

  async function flush() {
    if (!buffer.length) return
    const bytes = new Uint8Array(buffer)
    buffer = []
    let b64 = ''
    for (let i = 0; i < bytes.length; i += 0x8000) {
      b64 += btoa(String.fromCharCode(...bytes.subarray(i, i + 0x8000)))
    }
    try {
      const r = await fetch('/api/stt', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pcm: b64, rate: RATE }),
      })
      const d = await r.json()
      if (d.text) onSnapshot({ finalText: d.text, interimText: '', finished: true })
    } catch (e) {
      _onError?.(e)
    }
  }

  return {
    sendPcm(chunk: Uint8Array) {
      if (closed) return
      const level = rms(chunk)
      const ms = chunkMs(chunk)
      if (level > 450) {
        speaking = true
        silenceMs = 0
      } else if (speaking) {
        silenceMs += ms
      }
      if (speaking) {
        for (let i = 0; i < chunk.length; i++) buffer.push(chunk[i])
        utterMs += ms
        if (silenceMs >= SILENCE_MS || utterMs >= MAX_UTTERANCE_MS) {
          speaking = false
          utterMs = 0
          silenceMs = 0
          void flush()
        }
      }
    },
    close() {
      closed = true
      buffer = []
    },
  }
}
