/*
 * chrome_launch.mjs — wait for a headless Chrome to announce its DevTools endpoint.
 *
 * WHY THIS IS ITS OWN MODULE. The launch handshake in render.mjs used to test each stderr
 * *chunk* against the regex and allow 15 s for the line to arrive. Both halves were wrong on
 * a loaded machine:
 *   - a `DevTools listening on ws://...` line split across two chunk boundaries never matched
 *     any single chunk, so the launch failed on its timeout with a healthy browser running;
 *   - 15 s is not a browser-launch budget on a shared 4-vCPU CI runner sharing its cores with
 *     three other xdist workers (dev went red on exactly this, 2026-11-14, exit 1 at 15.3 s).
 * Matching the ACCUMULATED text is the fix for the first; a generous budget plus an immediate
 * rejection when Chrome exits is the fix for the second (a long budget is only safe if a dead
 * browser is noticed rather than waited out). Living in its own module is what lets
 * tests/js/chrome_launch.test.mjs feed it a split line without launching a browser.
 */

/*
 * The host is pinned to loopback, and the port and path are shaped rather than `\S+`.
 * Chrome writes page console output to this same stream, so the endpoint we connect to is
 * derived from a child process's stderr: `found` latching the first match (below) is what
 * makes that safe today, and pinning is what keeps it safe if the latch ever moves.
 *
 * The terminating newline is part of the pattern on purpose. Accumulating the stderr and
 * matching an unterminated `ws://\S+` accepts a URL the stream has not finished delivering —
 * the first draft of this fix resolved with `ws://127.0.0.1:51234/devtools/` and then failed
 * to connect. A complete announcement is a complete LINE.
 */
export const DEVTOOLS_LINE =
  /DevTools listening on (ws:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):\d+\/\S*)\r?\n/

/*
 * A browser launch on a loaded CI runner is not a 15 s operation, and this budget exists
 * only to bound a hang — a dead browser is caught by the `exit` listener below, not by
 * waiting this out, so being generous costs nothing. Do not tighten it: 15 s is the value
 * that turned `dev` red.
 */
export const DEFAULT_LAUNCH_TIMEOUT_MS = 90000

/*
 * The budget for the SECOND half of the launch: the CDP connect to the endpoint Chrome just
 * announced. render.mjs awaited `ws.onopen` with no bound at all, so a browser that announced
 * and then never accepted the connection hung the render — and nothing above it (render.py's
 * `proc.wait()`, the pytest shard) imposes a bound either. A generous launch budget is only
 * safe if BOTH halves fail fast.
 */
export const CDP_CONNECT_TIMEOUT_MS = 30000

/** How much of Chrome's own stderr to keep for the error message. */
const KEEP_CHARS = 4000
/** Backward overlap on the match window: far more than one `DevTools listening on` line. */
const OVERLAP_CHARS = 8192
const MAX_BUFFER = 1 << 20

/**
 * Watch a spawned Chrome until it announces its DevTools websocket endpoint.
 *
 * Returns `{ endpoint, tail }`: `endpoint` is a promise for the `ws://` URL, and `tail()` is
 * whatever Chrome has written to stderr so far — the only account of why a launch failed, so
 * every rejection carries it.
 */
export function watchChromeLaunch(proc, { timeoutMs = DEFAULT_LAUNCH_TIMEOUT_MS } = {}) {
  let text = ''
  let found = null
  const tail = () => text.slice(-KEEP_CHARS)
  const said = () => `Chrome said: ${tail().trim() || '(nothing)'}`

  const endpoint = new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(
        new Error(
          `Timed out after ${timeoutMs} ms waiting for Chrome to announce its DevTools ` +
            `endpoint. ${said()}`
        )
      )
    }, timeoutMs)
    const settle = (err) => {
      clearTimeout(timer)
      reject(err)
    }
    proc.stderr.on('data', (chunk) => {
      if (found) return
      const added = chunk.toString()
      text += added
      // Never one chunk — the line arrives split under load — but never the whole buffer
      // either: matching all of `text` on every chunk is O(n^2) in Chrome's stderr volume,
      // which would eat the very budget this module widened. The window covers the entire
      // new chunk plus OVERLAP_CHARS of what preceded it, so a line split across any chunk
      // boundary is still whole inside it.
      const window = text.slice(-(added.length + OVERLAP_CHARS))
      const m = window.match(DEVTOOLS_LINE)
      // Trim AFTER the match, and keep half the buffer rather than the error tail: trimming
      // first discards an announcement straddling the cut, which is the same "the line got
      // cut" failure this module exists to fix.
      if (text.length > MAX_BUFFER) text = text.slice(-(MAX_BUFFER >> 1))
      if (!m) return
      found = m[1]
      clearTimeout(timer)
      resolve(found)
    })
    // Both error paths carry `said()` too: a stream 'error' can race 'exit' and win, and
    // rejecting with the bare error would drop Chrome's own last words — which render.mjs
    // cannot recover, since it discards the returned `tail`.
    const settleWithContext = (err) =>
      settle(new Error(`${err && err.message ? err.message : err}. ${said()}`))
    proc.on('error', settleWithContext)
    // A readable-stream error is an EventEmitter 'error', not a promise rejection: unhandled,
    // it escapes main().catch and exits through Node's uncaught handler instead of this one.
    proc.stderr.on('error', settleWithContext)
    proc.on('exit', (code, signal) => {
      if (found) return
      settle(
        new Error(
          `Chrome exited before announcing its DevTools endpoint ` +
            `(code ${code}, signal ${signal}). ${said()}`
        )
      )
    })
  })

  return { endpoint, tail }
}
