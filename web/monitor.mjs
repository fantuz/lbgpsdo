import {connect, demo} from './clock.mjs'

const el = id => document.getElementById(id)
const set = (id, value) => { el(id).textContent = value }
function notice(id, message = '') {
  set(id, message)
  el(id).hidden = !message
}

let device, simulation, latest, generation = 0
const history = new Map()
const second = () => Math.floor(Date.now() / 1000)

function drawHistory() {
  const now = second()
  for (const time of history.keys()) {
    if (time <= now - 60 || time > now) history.delete(time)
  }
  for (const key of ['pll', 'gps']) {
    const row = el(key + '-bars')
    const label = key === 'pll' ? 'PLL' : 'GPS flag'
    let locked = 0, unlocked = 0
    for (let i = 0; i < 60; i++) {
      const sample = simulation?.status ?? history.get(now - 59 + i)
      if (sample) sample[key] ? locked++ : unlocked++
      const bar = row.children[i] ?? row.appendChild(document.createElement('i'))
      bar.className = !sample ? '' : sample[key] ? 'locked' : 'unlocked'
    }
    row.setAttribute('role', 'img')
    row.setAttribute('aria-label', label + ': ' + locked + ' locked, ' + unlocked +
      ' unlocked, ' + (60 - locked - unlocked) + ' missing')
  }
}

function showStatus(status) {
  for (const key of ['pll', 'gps']) {
    set(key, !status ? '—' : status[key] ? 'Locked' : 'Unlocked')
    el(key).className = !status ? '' : status[key] ? 'good' : 'caution'
  }
  set('loss', status?.loss ?? '—')
  set('length', status ? status.length + ' bytes' : '—')
}

function showConfig(config) {
  for (const n of [1, 2]) {
    const on = config?.['out' + n]
    const hz = config?.['f' + n]
    set('out' + n, !config ? '' : on ? 'On' : 'Off')
    el('out' + n).className = !config ? '' : on ? 'good' : 'off'
    const mhz = hz >= 1e6
    set('f' + n, !config ? '—' : mhz ? (hz / 1e6).toFixed(6) : (hz / 1e3).toFixed(6))
    set('u' + n, !config ? '' : mhz ? 'MHz' : 'kHz')
  }
  set('drive', config ? config.levelMa + ' mA' : '—')
  set('osc', config ? (config.fosc / 1e9).toFixed(3) + ' GHz' +
    (config.factory ? ' (factory setting)' : '') : '—')
  notice('warning', config ? config.errors.join(' ') :
    'Settings unavailable. Passive status reports can still be displayed.')
}

function showDevice(clock) {
  set('model', clock.model)
  set('firmware', clock.firmware ? 'Firmware ' + clock.firmware : '')
  el('channel2').hidden = clock.model === 'Mini'
  el('demo-picker').hidden = Boolean(device)
  el('refresh').hidden = !device
  set('connect', device ? 'Disconnect' : 'Connect USB')
  set('sample', simulation ? 'Simulated · 60 s' : 'Last 60 seconds')
}

function showDemo(message) {
  generation++
  device = latest = null
  history.clear()
  simulation = demo(el('scenario').value)
  showDevice(simulation)
  showStatus(simulation.status)
  showConfig(simulation.config)
  drawHistory()
  set('source', 'Simulation')
  notice('notice', message)
  el('connect').disabled = false
  el('scenario').disabled = false
  el('refresh').disabled = false
}

function tick() {
  if (simulation) return
  if (!latest || performance.now() - latest.time > 4000) {
    showStatus(null)
    set('source', latest ? 'USB · stale' : 'USB · waiting')
  } else {
    showStatus(latest.status)
    set('source', 'USB · live')
  }
  drawHistory()
}

el('connect').onclick = async () => {
  if (device) {
    const current = device
    showDemo('Disconnected. Showing simulated readings.')
    await current.close()
    return
  }
  const attempt = ++generation
  el('connect').disabled = true
  el('scenario').disabled = true
  set('connect', 'Connecting…')
  notice('notice', 'Choose a clock. The display stays in simulation until it connects.')
  let settings = null
  try {
    const clock = await connect({
      onStatus(status) {
        if (attempt !== generation) return
        latest = {status, time: performance.now()}
        history.set(second(), status)
      },
      onConfig(config) {
        if (attempt !== generation) return
        settings = config
        if (device) showConfig(config)
      },
      onDisconnect() {
        if (attempt === generation) showDemo('Clock unplugged. Showing simulated readings.')
      }
    })
    if (attempt !== generation) return await clock.close()
    device = clock
    simulation = null
    notice('notice')
    showDevice(device)
    showConfig(settings)
    el('connect').disabled = false
    tick()
  } catch (error) {
    if (attempt === generation) showDemo(error.message + ' Showing simulated readings.')
  }
}

el('refresh').onclick = async () => {
  const current = device
  el('refresh').disabled = true
  await current.refresh()
  if (current === device) el('refresh').disabled = false
}
el('scenario').onchange = () => showDemo()
el('guide').onclick = () => document.querySelector('dialog').showModal()
el('done').onclick = () => document.querySelector('dialog').close()
window.addEventListener('pagehide', () => {
  const current = device
  showDemo()
  void current?.close()
})
showDemo()
setInterval(tick, 1000)
