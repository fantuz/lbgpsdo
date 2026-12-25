// Classic clocks only. No auto-connect, receiver queries, or output reports.
const vendorId = 0x1dd2
const models = new Map([[0x2210, 'LBE-1418'], [0x2211, 'Mini']])

// GPSDODevice.read_status uses active-low flags. The rest of the packet may
// contain receiver data. Never keep it or pass it to the UI.
function status(data) {
  const flags = data.getUint8(1)
  return {pll: !(flags & 2), gps: !(flags & 1), loss: data.getUint8(0), length: data.byteLength}
}

function config(data, model) {
  // The feature payload is 60 bytes. Some platforms include a leading
  // zero report ID. An output mask of zero is valid, so check length first.
  const prefix = data.byteLength === 61 && data.getUint8(0) === 0 ? 1 : 0
  if (data.byteLength !== 60 + prefix) return null
  const b = new Uint8Array(data.buffer, data.byteOffset + prefix, 60)
  const u24 = i => b[i] + 256 * b[i+1] + 65536 * b[i+2]

  // GPSDODevice.read_config: high-speed dividers start at 4, others at 1.
  const fin = u24(2), n3 = u24(5) + 1
  const n2hs = b[8] + 4, n2ls = u24(9) + 1
  const n1hs = b[12] + 4, nc1 = u24(13) + 1, nc2 = u24(16) + 1
  const validOutput = n => n === 1 || (n <= 2**20 && n % 2 === 0)
  if (b[1] > 3 || fin < 10000 || fin > 16e6 || n3 > 2**19 ||
      n2hs > 11 || n2ls > 2**20 || n2ls % 2 || n1hs > 11 ||
      !validOutput(nc1) || !validOutput(nc2) || b[20] > 15) return null

  // Keep readable, out-of-range plans visible, as in GPSDO.freqplan.
  const f3 = fin / n3
  const fosc = fin * n2hs * n2ls / n3
  const f1 = fosc / (n1hs * nc1), f2 = fosc / (n1hs * nc2)
  // GPSDO.FACTORY_FOSC: Leo Bodnar's own setting for 10 MHz runs above the
  // chip's range. Compare integers, before the division by N3.
  const factory = fin * n2hs * n2ls === 6.1e9 * n3
  const errors = []
  if (f3 < 10000 || f3 > 2e6) errors.push('Phase detector outside 10 kHz–2 MHz.')
  if (!factory && (fosc < 4.85e9 || fosc > 5.67e9)) errors.push('Oscillator outside 4.85–5.67 GHz.')
  if (f1 < 450 || f1 > 808e6) errors.push('Output 1 outside 450 Hz–808 MHz.')
  if (f2 < 450 || f2 > 808e6) errors.push('Output 2 outside 450 Hz–808 MHz.')
  if (b[19] > Math.max(0, nc2 - 2)) errors.push('Skew exceeds the output divider limit.')
  return {
    out1: Boolean(b[0] & 1), out2: model !== 'Mini' && Boolean(b[0] & 2),
    levelMa: (b[1] + 1) * 8, f1, f2, fosc, factory, errors
  }
}

// First 21 settings bytes of the simulated clocks "normal" and "factory" in
// lbgpsdo_sim.py. All remaining bytes are zero.
const normal = [3, 0, 0, 18, 122, 3, 0, 0, 7, 249, 0, 0, 7, 49, 0, 0, 19, 0, 0, 0, 15]
const factorySettings = [3, 3, 64, 125, 1, 0, 0, 0, 6, 105, 24, 0, 1, 121, 0, 0, 121, 0, 0, 0, 9]

export function demo(id) {
  const model = id === 'mini' ? 'Mini' : 'LBE-1418'
  const settings = new Uint8Array(60)
  settings.set(id === 'factory' ? factorySettings : normal)
  const packet = new Uint8Array(id === 'unlocked' ? 2 : 64)
  packet.set([1, id === 'unlocked' ? 0x0f : id === 'factory' ? 1 : 0])
  return {
    model, firmware: id === 'unlocked' ? '1.05' : '1.17',
    status: status(new DataView(packet.buffer)), config: config(new DataView(settings.buffer), model)
  }
}

async function bounded(operation) {
  let timer
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('Clock timed out.')), 3000)
  })
  try {
    return await Promise.race([operation, timeout])
  } finally {
    clearTimeout(timer)
  }
}

export async function connect({onStatus, onConfig, onDisconnect}) {
  const hid = globalThis.navigator?.hid
  if (!hid) throw new Error('WebHID is unavailable. Use a supported desktop browser over HTTPS.')
  const filters = Array.from(models.keys(), productId => ({vendorId, productId}))
  let devices
  try {
    devices = await hid.requestDevice({filters})
  } catch {
    throw new Error('Clock access was cancelled or denied.')
  }
  if (!devices.length) throw new Error('No clock selected.')

  // A physical device can expose several HID interfaces. Only use an
  // unnumbered input report in a vendor-defined collection.
  const hasReport = (d, type) => d.collections?.some(c => c.usagePage >= 0xff00 &&
    c[type]?.some(r => r.reportId === 0))
  const device = devices.find(d => d.vendorId === vendorId && models.has(d.productId) &&
    hasReport(d, 'inputReports'))
  if (!device) throw new Error('No supported classic clock interface found.')
  if (device.opened) throw new Error('This clock is already open.')
  const model = models.get(device.productId)
  const canRead = hasReport(device, 'featureReports')
  let closed = false
  let pending

  function input({reportId, data}) {
    if (!closed && reportId === 0 && data.byteLength >= 2) onStatus(status(data))
  }

  function unplug(event) {
    if (event.device !== device || closed) return
    void close()
    onDisconnect()
  }

  async function close() {
    if (closed) return
    closed = true
    device.removeEventListener('inputreport', input)
    hid.removeEventListener('disconnect', unplug)
    if (device.opened) await bounded(device.close()).catch(() => {})
  }

  async function refresh() {
    if (closed) return
    let settings = null
    if (canRead) {
      // WebHID specifies ID 0 for unnumbered reports. A slow settings read
      // must not stop passive status updates or queue more USB requests.
      try {
        pending ??= device.receiveFeatureReport(0).finally(() => { pending = null })
        settings = config(await bounded(pending), model)
      } catch {
        // Settings are optional. Do not surface raw device or OS errors.
      }
    }
    if (!closed) onConfig(settings)
  }

  hid.addEventListener('disconnect', unplug)
  try {
    await bounded(device.open().then(() => {
      // open() may finish after the timeout or an unplug.
      if (closed) return device.close()
    }))
  } catch {
    await close()
    throw new Error('Cannot open the clock. Check USB permissions and close other clock tools.')
  }
  if (!closed) {
    device.addEventListener('inputreport', input)
    await refresh()
  }
  if (closed) throw new Error('The clock disconnected.')
  return {model, firmware: null, close, refresh}
}
