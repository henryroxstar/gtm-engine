/*
 * The headless renderer's Chrome launch handshake, exercised without launching a browser.
 *
 * WHY THIS EXISTS. `dev` went red on 2026-11-14 with
 * tests/integration/test_motion_classes_match_measurement.py's `mc-log` row reporting
 * `exit: 1` after 15.3 s — the renderer's hardcoded 15 s launch budget to the tenth of a
 * second. Two bugs sat behind that budget and neither was reachable from Python: the
 * `DevTools listening on ws://...` line was matched against each stderr CHUNK, so a line
 * split across a chunk boundary (what a loaded machine does) never matched and the launch
 * timed out with a healthy browser running; and a Chrome that died never rejected, it was
 * waited out. These cases feed watchChromeLaunch a fake process so both are pinned.
 *
 * Run from pytest by tests/media/test_mc_video_render.py::test_the_chrome_launch_handshake_js_suite_passes.
 */

import test from 'node:test'
import assert from 'node:assert'
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'

import {
  DEFAULT_LAUNCH_TIMEOUT_MS,
  watchChromeLaunch,
} from '../../gtm_core/screen_ui/mc_video/chrome_launch.mjs'

const WS = 'ws://127.0.0.1:51234/devtools/browser/4f2a-9c1b'
const LINE = `DevTools listening on ${WS}\n`

/** A stand-in for the spawned browser: an EventEmitter carrying a writable stderr. */
function fakeChrome() {
  const proc = new EventEmitter()
  proc.stderr = new PassThrough()
  return proc
}

test('the endpoint is found when the announcement arrives in one chunk', async () => {
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 2000 })
  proc.stderr.write(LINE)
  assert.strictEqual(await endpoint, WS)
})

test('the endpoint is found when the announcement is split across chunks', async () => {
  // THE REGRESSION. Chrome's stderr is a stream, not a line reader: under load the kernel
  // hands node whatever bytes are ready. Matching per chunk missed this and burned the whole
  // launch budget on a browser that was already up.
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 2000 })
  proc.stderr.write('DevTools lis')
  proc.stderr.write('tening on ws://127.0.0.1:51234/devtools/')
  proc.stderr.write('browser/4f2a-9c1b\n')
  assert.strictEqual(await endpoint, WS)
})

test('the endpoint is found behind the noise Chrome prints first', async () => {
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 2000 })
  proc.stderr.write('[0101/000000.000000:WARNING:bluez_dbus_manager.cc(247)] Floss manager\n')
  proc.stderr.write('Fontconfig error: No writable cache directories\n')
  proc.stderr.write(LINE)
  assert.strictEqual(await endpoint, WS)
})

test('a Chrome that exits before announcing rejects at once, with what it said', async () => {
  // Without this, a long launch budget would be spent waiting on a browser already dead.
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 120000 })
  proc.stderr.write('Failed to move to new namespace\n')
  proc.emit('exit', 1, null)
  await assert.rejects(endpoint, (err) => {
    assert.match(err.message, /exited before announcing/)
    assert.match(err.message, /Failed to move to new namespace/)
    return true
  })
})

test('an exit after the announcement does not reject the launch', async () => {
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 2000 })
  proc.stderr.write(LINE)
  assert.strictEqual(await endpoint, WS)
  proc.emit('exit', 0, null)
})

test('a timeout says how long it waited and what Chrome said', async () => {
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 25 })
  proc.stderr.write('Fontconfig error: No writable cache directories\n')
  await assert.rejects(endpoint, (err) => {
    assert.match(err.message, /Timed out after 25 ms/)
    assert.match(err.message, /Fontconfig error/)
    return true
  })
})

test('the default launch budget stays generous', () => {
  // The guard on the regression itself: 15 s is the value that turned `dev` red, and the
  // budget only bounds a hang (a dead browser rejects immediately, above), so tightening
  // it buys nothing and costs a red CI run on a busy day.
  assert.ok(
    DEFAULT_LAUNCH_TIMEOUT_MS >= 60000,
    `a shared CI runner needs more than a minute of slack to start a browser, ` +
      `got ${DEFAULT_LAUNCH_TIMEOUT_MS} ms`
  )
})

test('the announcement is found when a single huge chunk buries it mid-stream', async () => {
  // The match runs over a WINDOW, not the whole buffer, so that a megabyte of Chrome
  // warnings cannot turn the handshake into an O(n^2) scan. The window is sized to the new
  // chunk plus an overlap precisely so this case still works: one 200 KB write with the
  // announcement in the middle and 100 KB of noise after it.
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 5000 })
  proc.stderr.write('x'.repeat(100_000) + LINE + 'y'.repeat(100_000))
  assert.strictEqual(await endpoint, WS)
})

test('a non-loopback endpoint is not accepted as the DevTools announcement', async () => {
  // The endpoint is derived from a child's stderr, and Chrome writes page console output to
  // that same stream. The host is pinned, so a line naming somewhere else is not a target.
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 150 })
  proc.stderr.write('DevTools listening on ws://10.0.0.9:51234/devtools/browser/elsewhere\n')
  await assert.rejects(endpoint, /Timed out/)
})

test('a stderr stream error rejects with context, not a bare error', async () => {
  const proc = fakeChrome()
  const { endpoint } = watchChromeLaunch(proc, { timeoutMs: 5000 })
  proc.stderr.write('Fontconfig error: no fonts configured\n')
  await new Promise((r) => setImmediate(r))
  proc.stderr.emit('error', new Error('EPIPE'))
  await assert.rejects(endpoint, (err) => {
    assert.match(err.message, /EPIPE/)
    assert.match(err.message, /Fontconfig error/)
    return true
  })
})
