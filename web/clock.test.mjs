import {test} from 'node:test'
import assert from 'node:assert/strict'
import {connect, demo} from './clock.mjs'

function rig(t) {
  const hid = new EventTarget()
  const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {hid}})
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'navigator', original)
    else delete globalThis.navigator
  })
  const calls = [], statuses = [], configs = []
  const device = Object.assign(new EventTarget(), {
    vendorId: 0x1dd2, productId: 0x2210,
    collections: [{usagePage: 0xff00, inputReports: [{reportId: 0}], featureReports: [{reportId: 0}]}],
    async open() { this.opened = true; calls.push('open') },
    async close() { this.opened = false; calls.push('close') },
    async receiveFeatureReport(id) { calls.push(id); return this.settings }
  })
  hid.requestDevice = async options => {
    calls.push(options.filters)
    return [device]
  }
  const start = () => connect({
    onConfig: c => configs.push(c),
    onStatus: s => statuses.push(s),
    onDisconnect: () => calls.push('unplug')
  })
  const unplug = d => hid.dispatchEvent(Object.assign(new Event('disconnect'), {device: d}))
  const input = (data, reportId = 0) =>
    device.dispatchEvent(Object.assign(new Event('inputreport'), {data, reportId}))
  return {hid, device, start, calls, configs, statuses, unplug, input}
}

// Disabled outputs intentionally leave the first payload byte zero.
// An offset DataView catches accidental use of the whole backing buffer.
function settings(prefixed = false) {
  const bytes = new Uint8Array(70).fill(255)
  const view = new DataView(bytes.buffer, 3, prefixed ? 61 : 60)
  if (prefixed) view.setUint8(0, 0)
  bytes.set([0, 1, 0, 18, 122, 3, 0, 0, 7, 249, 0, 0, 7, 49, 0, 0, 19, 0, 0, 0, 15], prefixed ? 4 : 3)
  return view
}

test('simulated reports match the CLI, also for the factory setting', () => {
  assert.deepEqual(demo('normal').config,
    {out1: true, out2: true, levelMa: 8, f1: 10e6, f2: 25e6, fosc: 5.5e9, factory: false, errors: []})
  const factory = demo('factory')
  assert.equal(factory.firmware, '1.17')
  assert.deepEqual(factory.status, {gps: false, pll: true, loss: 1, length: 64})
  assert.deepEqual(factory.config,
    {out1: true, out2: true, levelMa: 32, f1: 10e6, f2: 10e6, fosc: 6.1e9,
     factory: true, errors: []})
  assert.equal(demo('mini').config.out2, false)
  assert.deepEqual(demo('unlocked').status, {gps: false, pll: false, loss: 1, length: 2})
})

test('only the factory setting may exceed the oscillator range', async t => {
  const {device, start, configs} = rig(t)
  const bytes = new Uint8Array(60)
  // 99200 Hz times 10 * 6250 is 6.2 GHz, divided by 5 * 124 for 10 MHz.
  bytes.set([3, 3, 0x80, 0x83, 1, 0, 0, 0, 6, 105, 24, 0, 1, 123, 0, 0, 123, 0, 0, 0, 9])
  device.settings = new DataView(bytes.buffer)
  await start()
  assert.equal(configs[0].fosc, 6.2e9)
  assert.equal(configs[0].f1, 10e6)
  assert.equal(configs[0].factory, false)
  assert.deepEqual(configs[0].errors, ['Oscillator outside 4.85–5.67 GHz.'])
})

test('explicit selection, unnumbered settings, passive status and idempotent close', async t => {
  const {device, start, calls, configs, statuses, unplug, input} = rig(t)
  device.settings = settings()
  const clock = await start()
  assert.equal(clock.firmware, null)
  assert.equal(clock.model, 'LBE-1418')
  assert.deepEqual(calls, [[{vendorId: 0x1dd2, productId: 0x2210},
                            {vendorId: 0x1dd2, productId: 0x2211}], 'open', 0])
  assert.deepEqual(configs[0], {...demo('normal').config, out1: false, out2: false, levelMa: 16})
  device.settings = settings(true)
  await clock.refresh()
  assert.deepEqual(configs[1], configs[0])
  const report = new DataView(new Uint8Array([255, 3, 0x82, 55, 11]).buffer, 1, 4)
  input(report, 1)
  input(new DataView(new ArrayBuffer(1)))
  unplug({})
  input(report)
  await clock.close()
  await clock.close()
  await clock.refresh()
  unplug(device)
  input(report)
  assert.deepEqual(statuses, [{pll: false, gps: true, loss: 3, length: 4}])
  assert.deepEqual(calls.slice(1), ['open', 0, 0, 'close'])
})

test('a bad settings read cannot fabricate frequencies or block lock status', async t => {
  const {device, start, configs, statuses, input} = rig(t)
  device.settings = settings(true)
  device.settings.setUint8(0, 9)
  const clock = await start()
  device.settings = new DataView(new ArrayBuffer(20))
  await clock.refresh()
  device.settings = settings()
  device.settings.setUint8(13, 2) // NC1 = 3 is invalid
  await clock.refresh()
  device.receiveFeatureReport = async () => { throw new Error('private device path') }
  await clock.refresh()
  input(new DataView(new Uint8Array([7, 12]).buffer))
  assert.deepEqual(configs, [null, null, null, null])
  assert.deepEqual(statuses, [{gps: true, pll: true, length: 2, loss: 7}])
  await clock.close()
})

test('status-only Mini never asks for a missing report', async t => {
  const {device, start, calls, configs} = rig(t)
  device.productId = 0x2211
  device.collections[0].featureReports = []
  const clock = await start()
  assert.equal(clock.model, 'Mini')
  assert.deepEqual(configs, [null])
  assert.deepEqual(calls.slice(1), ['open'])
  await clock.close()
})

test('unplug during refresh discards the reply and detaches listeners', async t => {
  const {device, start, calls, configs, unplug} = rig(t)
  device.settings = settings()
  const clock = await start()
  let resolve
  device.receiveFeatureReport = () => new Promise(done => { resolve = done })
  const reading = clock.refresh()
  unplug(device)
  unplug(device)
  resolve(settings())
  await reading
  assert.equal(configs.length, 1)
  assert.deepEqual(calls.slice(-2), ['close', 'unplug'])
})

test('declined, unsupported and inaccessible devices produce safe errors', async t => {
  const {device, hid, start, calls} = rig(t)
  device.productId = 0x2443
  await assert.rejects(start(), /No supported/)
  device.productId = 0x2210
  device.collections[0].usagePage = 1
  await assert.rejects(start(), /No supported/)
  device.collections[0].usagePage = 0xff00
  device.collections[0].inputReports[0].reportId = 3
  await assert.rejects(start(), /No supported/)
  assert.ok(!calls.includes('open'))
  device.collections[0].inputReports[0].reportId = 0
  device.open = async () => { throw new Error('private device path') }
  await assert.rejects(start(), /^Error: Cannot open (?!.*private)/)
  hid.requestDevice = async () => []
  await assert.rejects(start(), /No clock selected/)
  hid.requestDevice = async () => { throw new Error('private device path') }
  await assert.rejects(start(), /^Error: Clock access was cancelled or denied\.$/)
})

test('a stalled settings read times out without triggering overlapping requests', async t => {
  const {device, start, configs} = rig(t)
  t.mock.method(globalThis, 'setTimeout', fn => { setImmediate(fn) })
  let requests = 0
  device.receiveFeatureReport = () => { requests++; return new Promise(() => {}) }
  const clock = await start()
  await clock.refresh()
  assert.equal(requests, 1)
  assert.deepEqual(configs, [null, null])
  await clock.close()
})

test('a device that opens after timeout is released without reading it', async t => {
  const {device, start, calls, configs} = rig(t)
  t.mock.method(globalThis, 'setTimeout', fn => { setImmediate(fn) })
  let finishOpen
  device.open = () => new Promise(resolve => { finishOpen = resolve })
  await assert.rejects(start(), /Cannot open/)
  device.opened = true
  finishOpen()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(calls.slice(1), ['close'])
  assert.deepEqual(configs, [])
})
