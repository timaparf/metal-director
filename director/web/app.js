const $ = (selector, root = document) => root.querySelector(selector)
const all = (selector, root = document) => [...root.querySelectorAll(selector)]
const roles = {preferred: 'Preferred', alternate: 'Alternate', wide: 'Wide fallback', manual: 'Manual only'}
const pageLabels = {monitor: 'Live monitor', calibration: 'Calibration', presets: 'Presets'}
const regions = {crop: 'Tile crop', tracking: 'Tracking', exit: 'Exit', select: 'Return / select', face_zone: 'Face position', program_crop: 'Program', preview_crop: 'Preview'}
const colors = {tracking: '#77baf7', exit: '#ff637a', select: '#68dba7', face_zone: '#f2be76'}
const full = {x: 0, y: 0, w: 1, h: 1}
const keys = ['x', 'y', 'w', 'h']

let state, livePreset, draft, currentEpoch, cameras = [], selected = 0, tab = 'monitor'
let cameraLimit = 0
let startingDemo = false
let savingShotTimer = false
let changingSermonTimer = false
let changingAutoPreview = false
let captureDevices = null
let savingProductionSetup = false
let savingCameraToggle = false
let autoAction = null
let autoError = null
let image, drawing = false, gesture, dirty = false, toastTimer, lastLog, loadingPresets = false
const editor = $('#regions')
const overlayInputs = {person: $('#people'), face: $('#faces'), zones: $('#zones')}
const personOverlayPreference = 'metal-director.person-tracking'
overlayInputs.person.checked = localStorage.getItem(personOverlayPreference) !== 'off'
overlayInputs.person.addEventListener('change', () => {
  localStorage.setItem(personOverlayPreference, overlayInputs.person.checked ? 'on' : 'off')
})

function node(tag, className, text) {
  const element = document.createElement(tag)
  if (className) element.className = className
  if (text !== undefined) element.textContent = text
  return element
}

function toast(message, error = false) {
  const element = $('#toast')
  element.textContent = message
  element.className = error ? 'error' : ''
  element.hidden = false
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { element.hidden = true }, 5500)
}

async function api(path, method = 'GET', data, signal) {
  const response = await fetch(path, {
    method, headers: data === undefined ? {} : {'Content-Type': 'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data), cache: 'no-store', signal,
  })
  const result = await response.json()
  if (!response.ok) {
    const detail = Array.isArray(result.detail) ? result.detail.map(item => item.msg).join(' · ') : result.detail
    throw new Error(detail || 'Request failed')
  }
  return result
}

async function update(action, message) {
  try {
    await action()
    if (message) toast(message)
  } catch (error) {
    toast(error.message, true)
  }
}

function selectOptions(select, options, preferred = select.value) {
  select.replaceChildren(...options.map(([value, label]) => {
    const option = node('option', '', label)
    option.value = value
    return option
  }))
  if (options.some(([value]) => String(value) === String(preferred))) select.value = preferred
}

function loadPreset(result) {
  livePreset = result.preset
  draft = structuredClone(livePreset)
  currentEpoch = result.epoch
  cameraLimit = result.camera_limit
  selected = Math.min(selected, draft.cameras.length - 1)
  dirty = false
  selectOptions($('#preset-list'), result.names.map(name => [name, name]), livePreset.name)
  const sourceOption = cam => [cam.source, `${cam.name} · ${cam.source}`]
  selectOptions($('#direct-source'), livePreset.cameras.filter(cam => cam.active).map(sourceOption))
  selectOptions($('#panel-source'), livePreset.cameras.map(sourceOption))
  selectOptions($('#edit-camera'), draft.cameras.map((cam, i) => [i, cam.name]), selected)
  const timing = livePreset.timing
  $('#shot-timer-mode').value = timing.interval_mode
  $('#shot-duration').value = timing.fixed
  $('#shot-range-min').value = timing.random_min
  $('#shot-range-max').value = timing.random_max
  $('#shot-minimum').value = timing.min_shot
  $('#sermon-wide-spacing').hidden = !Object.hasOwn(timing, 'wide_interval_multiplier')
  const wideFallback = $('#shot-wide-spacing option[value="fallback"]')
  wideFallback.disabled = wideFallback.hidden = !Object.hasOwn(timing, 'wide_fallback_only')
  $('#shot-wide-spacing').value = timing.wide_fallback_only ? 'fallback' : timing.wide_interval_multiplier ?? '3'
  $('#shot-timer-summary').textContent = timing.interval_mode === 'fixed'
    ? `${timing.fixed} s` : `${timing.random_min}–${timing.random_max} s`
  updateShotTimerFields()
  cameraBank()
  buildFields()
  updateEditor()
  renderState()
}

async function fetchPresets() {
  if (loadingPresets) return
  loadingPresets = true
  try {
    loadPreset(await api('/api/presets'))
  } finally {
    loadingPresets = false
  }
}

function sourceName(id) {
  if (id === null || id === undefined) return '—'
  return livePreset?.cameras.find(cam => cam.source === id)?.name || state?.switcher.sources[id] || `Source ${id}`
}

function cameraBank() {
  const bank = $('#cameras')
  cameras = livePreset.cameras.map(cam => {
    const card = node('article', cam.active ? 'camera' : 'camera input-disabled')
    const tile = node('button', 'camera-pick')
    tile.type = 'button'
    tile.setAttribute('aria-label', `Select ${cam.name} on Preview`)
    const video = node('div', 'video')
    const canvas = node('canvas')
    const tally = node('div', 'tally')
    const pgm = node('span', 'pgm', 'PGM')
    const pvw = node('span', 'pvw', 'PVW')
    const nextTally = node('span', 'next-tally', 'NEXT')
    pgm.hidden = pvw.hidden = true
    nextTally.hidden = true
    tally.append(pgm, pvw)
    video.append(canvas, node('div', 'no-video', 'Awaiting video'), tally, nextTally)
    const info = node('div', 'cam-info')
    const checks = node('div', 'shot-checks')
    const framing = node('span', 'shot-check', 'Framing —')
    const stability = node('span', 'shot-check', 'Steadiness —')
    const exposure = node('span', 'shot-check', 'Exposure —')
    exposure.hidden = !cam.check_exposure || !cam.active
    checks.append(framing, stability, exposure)
    const eligibility = node('div', 'eligibility')
    const status = node('span', '', 'Waiting')
    eligibility.append(node('i'), status)
    info.append(node('strong', 'cam-name', cam.name), node('small', '', `IN ${String(cam.source).padStart(2, '0')} · ${roles[cam.role]}`), checks, eligibility)
    tile.append(video, info)
    tile.onclick = () => switchCommand('preview', cam.source)
    const toggleLabel = node('label', 'camera-toggle')
    const toggle = node('input')
    toggle.type = 'checkbox'
    toggle.checked = cam.active
    toggle.setAttribute('aria-label', `Enable ${cam.name}`)
    toggle.onchange = () => saveCameraToggle(cam, toggle)
    toggleLabel.append(toggle, document.createTextNode(cam.active ? 'Enabled' : 'Disabled'))
    card.append(tile, toggleLabel)
    return {cam, card, tile, toggle, canvas, pgm, pvw, nextTally, framing, stability, exposure, eligibility, status}
  })
  bank.replaceChildren(...cameras.map(item => item.card))
  bank.classList.toggle('expanded-inputs', cameras.length > 5)
  $('#camera-count').textContent = cameras.length
}

async function saveCameraToggle(camera, toggle) {
  if (savingCameraToggle) return
  const enabled = toggle.checked
  savingCameraToggle = true
  renderState()
  try {
    await update(async () => {
      if (dirty) throw new Error('Save your calibration or preset edits before toggling an input')
      const next = {
        ...livePreset, cameras: livePreset.cameras.map(cam => cam.source === camera.source ? {...cam, active: enabled} : cam),
      }
      loadPreset(await api('/api/presets/active', 'PUT', {preset: next, epoch: currentEpoch}))
    }, `${camera.name} ${enabled ? 'enabled' : 'disabled'}`)
  } finally {
    savingCameraToggle = false
    toggle.checked = camera.active
    renderState()
  }
}

function switchCommand(action, source) {
  return update(() => api('/api/command', 'POST', {action, source}))
}

$('#cut').onclick = () => switchCommand('cut')
$('#transition').onclick = () => switchCommand('transition')
$('#direct-cut').onclick = () => switchCommand('direct', Number($('#direct-source').value))
$('#direct-source').onchange = renderState
$('#panel-cut').onclick = () => update(() => api('/api/simulate', 'POST', {action: 'panel', source: Number($('#panel-source').value)}))
for (const button of all('[data-sim]')) {
  button.onclick = () => update(() => api('/api/simulate', 'POST', {action: button.dataset.sim}))
}
for (const button of all('[data-mode]')) {
  button.onclick = () => {
    autoError = null
    update(() => api('/api/mode', 'POST', {mode: button.dataset.mode}))
  }
}
async function changeAuto(action) {
  if (autoAction) return
  autoAction = action
  autoError = null
  renderState()
  const arming = action === 'arm'
  const signal = AbortSignal.timeout(4000)
  try {
    await api(`/api/${action}`, 'POST', undefined, signal)
    state = await api('/api/state', 'GET', undefined, signal)
    if (state.director.armed !== arming) {
      throw new Error(state.director.fault || state.director.reason)
    }
    toast(arming ? 'Auto armed' : 'Auto paused')
  } catch (error) {
    const detail = signal.aborted ? 'Confirmation timed out. Check the current Auto status.' : error.message
    autoError = {arming, detail}
    toast(detail, true)
  } finally {
    autoAction = null
    renderState()
  }
}
$('#arm').onclick = () => changeAuto('arm')
$('#pause-auto').onclick = () => changeAuto('pause')
$('#auto-preview').onchange = async event => {
  const enabled = event.target.checked
  changingAutoPreview = true
  renderState()
  try {
    await update(() => api('/api/auto-preview', 'POST', {enabled}),
      enabled ? 'Automatic Preview staging enabled' : 'Automatic Preview staging disabled')
  } finally {
    changingAutoPreview = false
    renderState()
  }
}
$('#sermon-timer').onchange = async event => {
  const enabled = event.target.checked
  changingSermonTimer = true
  renderState()
  try {
    await update(async () => {
      await api('/api/sermon-timer', 'POST', {enabled})
      state.director.sermon_timer = enabled
    })
  } finally {
    changingSermonTimer = false
    renderState()
  }
}
$('#framing-demo').onclick = async () => {
  startingDemo = true
  renderState()
  try {
    await update(() => api('/api/demo/framing', 'POST'), 'Framing demo started')
  } finally {
    startingDemo = false
    renderState()
  }
}

function showCaptureIndex() {
  const manual = $('#capture-device').value === 'manual'
  $('#capture-index-label').hidden = !manual
  $('#capture-index').disabled = !manual
}

async function refreshCaptureDevices() {
  const select = $('#capture-device')
  const previous = select.value
  const result = await api('/api/setup/devices')
  captureDevices = result.devices
  const options = captureDevices.map(device => [
    `${device.backend}:${device.index}`, `${device.name || 'Capture device'} · ${device.driver} ${device.index}`,
  ])
  selectOptions(select, [['', 'Choose a capture device'], ...options, ['manual', 'Enter device index']], previous)
  if (!previous && result.selected !== null) {
    const selected = captureDevices.find(device => device.index === result.selected && device.name === state.capture.label)
    if (selected) select.value = `${selected.backend}:${selected.index}`
    else {
      select.value = 'manual'
      $('#capture-index').value = result.selected
    }
  }
  showCaptureIndex()
}

$('#capture-device').onchange = showCaptureIndex
$('#refresh-capture').onclick = () => update(refreshCaptureDevices)

async function saveProductionSetup(event, endpoint, data, confirmation) {
  event.preventDefault()
  if (savingProductionSetup) return
  savingProductionSetup = true
  renderState()
  try {
    await update(() => api(endpoint, 'POST', data), confirmation)
  } finally {
    savingProductionSetup = false
    renderState()
  }
}

$('#atem-setup-form').onsubmit = event => saveProductionSetup(
  event, '/api/setup/atem', {ip: $('#atem-ip').value.trim()}, 'ATEM connection requested',
)
$('#capture-setup-form').onsubmit = event => {
  const selection = $('#capture-device').value
  const named = captureDevices?.find(device => `${device.backend}:${device.index}` === selection)
  const data = named ? {index: named.index, backend: named.backend, name: named.name}
    : {index: $('#capture-index').valueAsNumber}
  return saveProductionSetup(event, '/api/setup/capture', data, 'Capture selected')
}

function updateShotTimerFields() {
  const mode = $('#shot-timer-mode').value
  for (const [id, enabled] of [
    ['#shot-timer-fixed', mode === 'fixed'], ['#shot-timer-range', mode === 'random'],
  ]) {
    const field = $(id)
    field.hidden = !enabled
    for (const input of all('input', field)) input.disabled = !enabled
  }
}

$('#shot-timer-mode').onchange = updateShotTimerFields
$('#shot-timer-form').onsubmit = async event => {
  event.preventDefault()
  if (!livePreset || savingShotTimer) return
  savingShotTimer = true
  renderState()
  try {
    await update(async () => {
      if (dirty) throw new Error('Save your preset edits before changing the shot timer here')
      const interval_mode = $('#shot-timer-mode').value
      const timing = {...livePreset.timing, interval_mode, min_shot: $('#shot-minimum').valueAsNumber}
      const widePolicy = $('#shot-wide-spacing').value
      if (Object.hasOwn(timing, 'wide_fallback_only')) timing.wide_fallback_only = widePolicy === 'fallback'
      if (Object.hasOwn(timing, 'wide_interval_multiplier') && widePolicy !== 'fallback') {
        timing.wide_interval_multiplier = Number(widePolicy)
      }
      if (interval_mode === 'fixed') timing.fixed = $('#shot-duration').valueAsNumber
      else {
        timing.random_min = $('#shot-range-min').valueAsNumber
        timing.random_max = $('#shot-range-max').valueAsNumber
      }
      loadPreset(await api('/api/presets/active', 'PUT', {preset: {...livePreset, timing}, epoch: currentEpoch}))
    }, 'Shot timer saved')
  } finally {
    savingShotTimer = false
    renderState()
  }
}

function renderState() {
  if (!state) return
  const {switcher: sw, capture, detection, director: auto} = state
  $('#source-tag').textContent = sw.simulated ? 'Simulator' : 'ATEM control'
  $('#switcher-model').textContent = sw.connected ? sw.model : 'Blackmagic ATEM'
  $('#source-label').textContent = capture.label
  $('#connection').className = `connection ${sw.connected ? 'connected' : 'disconnected'}`
  $('#connection span').textContent = sw.connected ? 'ATEM connected' : 'ATEM disconnected'
  $('#production-setup').hidden = !state.production_setup
  if (state.production_setup) {
    const ip = $('#atem-ip')
    if (!ip.value && sw.ip && document.activeElement !== ip) ip.value = sw.ip
    $('#setup-atem-status').textContent = sw.connected ? `Connected to ${sw.ip || sw.model}` : sw.transition_note
    $('#setup-capture-status').textContent = capture.live ? `Capturing ${capture.label}` : state.capture_index === null
      ? 'Connect the ATEM Multiview cable and choose its capture device.' : `Waiting for video from ${capture.label}`
    $('#connect-atem').disabled = $('#use-capture').disabled = savingProductionSetup || state.setup_changing || sw.busy
  }
  $('#simulator').hidden = !sw.simulated
  const simulatorLabels = {
    connection: sw.connected ? 'Disconnect ATEM' : 'Reconnect ATEM',
    capture: capture.paused ? 'Resume capture' : 'Stall capture',
    inference: detection.paused ? 'Resume detection' : 'Stall detection',
    confirm: sw.suppress_next ? 'Restore confirmation' : 'Suppress next cut',
  }
  for (const button of all('[data-sim]')) button.textContent = simulatorLabels[button.dataset.sim]
  $('#panel-cut').disabled = !sw.connected
  const locked = !sw.connected || sw.busy || sw.transitioning || sw.program === null || state.demo_restarting || state.setup_changing
  const demoButton = $('#framing-demo')
  demoButton.hidden = !state.framing_demo || !sw.simulated
  demoButton.disabled = locked || startingDemo || Boolean(state.health)
  demoButton.textContent = startingDemo || state.demo_restarting ? 'Restarting framing demo…' : 'Run framing demo'
  demoButton.title = 'Rewind the bundled video, start on the preferred shot, and arm the simulator'
  const same = sw.program === sw.preview
  const previewDisabled = livePreset?.cameras.some(cam => cam.source === sw.preview && !cam.active)
  $('#cut').disabled = locked || same || sw.preview === null || previewDisabled
  $('#transition').disabled = $('#cut').disabled || !sw.transition_supported
  $('#transition').title = sw.transition_note
  $('#direct-cut').disabled = locked || !$('#direct-source').value || Number($('#direct-source').value) === sw.program
  $('#switch-note').textContent = sw.transition_supported ? (sw.transitioning ? 'ATEM transition in progress' : '') : sw.transition_note
  for (const bus of ['program', 'preview']) {
    const card = $(`#${bus}-pane`)
    const id = sw[bus]
    const composite = !sw.simulated && livePreset?.[`${bus}_crop`]
    $('[data-kind]', card).textContent = composite ? 'Multiview composite' : 'Input crop'
    $('[data-source-name]', card).textContent = sourceName(id)
    $('[data-source-id]', card).textContent = id === null ? 'Input —' :
      `${sw.connected ? '' : 'Last known · '}Input ${id}`
  }
  for (const {cam, card, tile, toggle, pgm, pvw, nextTally, framing, stability, exposure, eligibility, status} of cameras) {
    pgm.hidden = cam.source !== sw.program
    pvw.hidden = cam.source !== sw.preview
    nextTally.hidden = cam.source !== auto.next_candidate?.source
    card.classList.toggle('is-program', !pgm.hidden)
    card.classList.toggle('is-preview', !pvw.hidden)
    tile.setAttribute('aria-pressed', String(!pvw.hidden))
    tile.disabled = !cam.active || locked || (!sw.simulated && !Object.hasOwn(sw.sources, cam.source))
    toggle.disabled = savingCameraToggle || sw.busy || state.setup_changing || state.demo_restarting
    const result = auto.eligibility[cam.source]
    const quality = auto.shot_quality?.[cam.source]
    framing.textContent = quality ? (quality.framing || 'Well framed') : 'Framing —'
    framing.className = `shot-check ${quality ? (quality.framing ? 'warn' : 'good') : ''}`
    framing.title = framing.textContent
    const motion = state.detection.shots[cam.source]?.motion
    const stabilityLabels = {
      steady: 'Looks steady', 'looks steady': 'Looks steady', moving: 'Camera moving',
      unverified: 'Stability unverified', off: 'Motion check off',
    }
    stability.textContent = stabilityLabels[quality?.stability] || 'Steadiness —'
    stability.className = `shot-check ${quality?.stability === 'moving' ? 'warn' : ''}`
    stability.title = quality?.stability === 'looks steady' ? 'Recent frames showed a steady background'
      : motion == null ? stability.textContent : `${stability.textContent} · ${motion.toFixed(1)}% of tile diagonal/s`
    const exposureLabels = {ok: 'Exposure OK', dark: 'Image too dark', bright: 'Image too bright'}
    const exposureState = quality?.exposure
    exposure.textContent = exposureLabels[exposureState] || 'Exposure unverified'
    exposure.className = `shot-check ${exposureState === 'ok' ? 'good' : exposureState ? 'warn' : ''}`
    eligibility.classList.toggle('eligible', Boolean(result?.eligible))
    status.textContent = result?.reason || 'Waiting'
    eligibility.title = status.textContent
  }
  for (const button of all('[data-mode]')) button.setAttribute('aria-pressed', String(button.dataset.mode === auto.mode))
  const arm = $('#arm')
  const pause = $('#pause-auto')
  arm.textContent = autoAction === 'arm' ? 'Starting Auto…' : auto.armed ? 'Auto armed' : 'Resume Auto'
  pause.textContent = autoAction === 'pause' ? 'Pausing…' : 'Pause Auto'
  arm.setAttribute('aria-busy', String(autoAction === 'arm'))
  pause.setAttribute('aria-busy', String(autoAction === 'pause'))
  arm.classList.toggle('is-armed', auto.armed && !autoAction)
  const resumeBlocker = auto.resume_blocked || (!auto.armed && state.health)
  arm.disabled = Boolean(autoAction) || auto.armed || auto.mode !== 'auto' || Boolean(resumeBlocker) || locked
  pause.disabled = Boolean(autoAction) || !auto.armed
  arm.title = resumeBlocker || ''
  const held = auto.mode === 'auto' && (auto.manual_left > 0 || auto.fault)
  const badge = $('#arm-state')
  const badgeText = autoAction === 'arm' ? 'Starting' : autoAction === 'pause' ? 'Pausing'
    : held ? 'Held' : auto.armed ? 'Armed' : auto.mode === 'auto' ? 'Paused' : auto.mode
  if (badge.textContent !== badgeText) badge.textContent = badgeText
  badge.className = `badge ${autoAction || held ? 'warn' : auto.armed ? 'good' : 'idle'}`
  $('#status-dot').className = autoAction || held ? 'warn' : auto.armed ? 'good' : ''
  const framingOnly = auto.armed && auto.reason === 'Watching framing'
  if (autoError && (autoError.arming === auto.armed || auto.mode !== 'auto')) autoError = null
  $('#director-reason').textContent = autoAction === 'arm' ? 'Starting Auto…' : autoAction === 'pause' ? 'Pausing Auto…'
    : framingOnly ? 'Auto armed · Framing only' : auto.reason
  let info = 'Manual controls available'
  if (autoAction) info = 'Waiting for confirmation'
  else if (autoError) info = autoError.detail
  else if (auto.mode !== 'off') {
    if (auto.mode === 'auto' && !auto.armed && resumeBlocker) info = `Resume unavailable · ${resumeBlocker}`
    else if (auto.manual_left > 0) info = `Manual hold · ${Math.ceil(auto.manual_left)} s remaining`
    else if (auto.fault) info = state.health ? 'Restore signal or control to re-arm' : 'Press Resume Auto to re-arm'
    else if (auto.mode === 'auto' && !auto.armed) info = auto.sermon_timer
      ? 'Press Resume Auto to start a fresh timer' : 'Press Resume Auto to enable framing protection'
    else if (auto.next_candidate) info = ''
    else if (auto.next_in !== null) info = auto.next_in > 0 ? `Next timed cut in ${Math.ceil(auto.next_in)} s` : 'Sermon timer elapsed'
    else info = 'Sermon timer off'
  }
  $('#director-detail').textContent = info
  const next = auto.next_candidate
  const nextCamera = $('#next-camera')
  nextCamera.hidden = !next && !auto.armed
  if (next) {
    const kinds = {framing: 'Framing fallback', return: 'Return to preferred', timed: 'Sermon timer'}
    const when = next.in > 0 ? `In ${Math.ceil(next.in)} s if still eligible` : 'Eligible now'
    const staged = next.source === sw.preview ? ' · On Preview'
      : auto.auto_preview && auto.preview_held ? ' · Operator Preview held' : ''
    $('#next-camera-label').textContent = 'Next camera'
    $('#next-camera-name').textContent = sourceName(next.source)
    $('#next-camera-detail').textContent = `${kinds[next.kind]} · ${when}${staged}`
  } else if (auto.armed) {
    $('#next-camera-label').textContent = 'Holding Program'
    $('#next-camera-name').textContent = sourceName(sw.program)
    $('#next-camera-detail').textContent = framingOnly ? 'Enable Sermon timer for periodic cuts.' : ''
  }
  $('#program-shot-age').textContent = !sw.connected || auto.shot_age === null
    ? 'Waiting for Program' : `On Program for ${Math.floor(auto.shot_age)} s`
  $('#save-shot-timer').disabled = !livePreset || sw.busy || state.demo_restarting || savingShotTimer
  if (!changingSermonTimer) $('#sermon-timer').checked = auto.sermon_timer
  $('#sermon-timer').disabled = state.demo_restarting || changingSermonTimer
  $('#auto-preview-control').hidden = !Object.hasOwn(auto, 'auto_preview')
  const autoPreview = $('#auto-preview')
  if (!changingAutoPreview) autoPreview.checked = Boolean(auto.auto_preview)
  autoPreview.disabled = state.demo_restarting || state.setup_changing || changingAutoPreview
  autoPreview.title = auto.auto_preview && auto.preview_held
    ? 'Operator Preview held until the next Program change' : 'Stage the next timed candidate on ATEM Preview'
  const proposal = $('#proposal')
  proposal.hidden = !auto.proposal || auto.mode !== 'suggest'
  if (!proposal.hidden) proposal.textContent = `Suggested: ${sourceName(auto.proposal.source)} · ${auto.proposal.reason}`
  $('#format').textContent = capture.width ? `${capture.width} × ${capture.height}` : '—'
  $('#capture-fps').textContent = capture.live ? `${capture.fps.toFixed(1)} fps` : 'Signal stale'
  $('#capture-dot').className = capture.live ? 'good' : 'bad'
  $('#frame-age').textContent = capture.age === null ? '—' : `${Math.round(capture.age * 1000)} ms`
  $('#detection-dot').className = detection.status === 'Current' ? 'good' : 'bad'
  $('#detection-status').textContent = `${detection.status}${detection.elapsed === null ? '' : ` · ${Math.round(detection.elapsed * 1000)} ms`}`
  $('#detection-status').title = detection.label
  $('#recording').textContent = capture.recording
  $('#bridge-version').textContent = sw.api_version ? `ATEM protocol ${sw.api_version}` : ''
  $('#bridge-version').title = sw.liveness || ''
  if (state.log.length && lastLog !== state.log[0].id) {
    lastLog = state.log[0].id
    $('#logs').replaceChildren(...state.log.map(entry => {
      const item = node('li', entry.kind)
      const at = node('time', '', new Date(entry.time).toLocaleTimeString([], {hour12: false}))
      at.dateTime = entry.time
      item.append(at, node('strong', '', entry.kind),
        node('p', '', entry.source === null ? entry.reason : `${sourceName(entry.source)} · ${entry.reason}`))
      return item
    }))
  }
}

function disconnected() {
  $('#connection').className = 'connection disconnected'
  $('#connection span').textContent = 'Dashboard disconnected'
  for (const control of all('#cut, #transition, #direct-cut, #arm, #pause-auto, #sermon-timer, #auto-preview, #save-shot-timer, .camera-pick, .camera-toggle input')) control.disabled = true
}

const eventStream = new EventSource('/api/events')
eventStream.onmessage = message => {
  state = JSON.parse(message.data)
  if (state.production_setup && captureDevices === null) {
    captureDevices = []
    update(refreshCaptureDevices)
  }
  if (!livePreset || (currentEpoch !== state.epoch && !dirty)) update(fetchPresets)
  renderState()
  paint()
}
eventStream.onerror = disconnected

function canvasFrame(canvas, box, cam = null) {
  const width = canvas.clientWidth, height = canvas.clientHeight
  if (!width || !height) return
  const scale = Math.min(window.devicePixelRatio || 1, 2)
  const pixelsX = Math.round(width * scale), pixelsY = Math.round(height * scale)
  if (canvas.width !== pixelsX) canvas.width = pixelsX
  if (canvas.height !== pixelsY) canvas.height = pixelsY
  const context = canvas.getContext('2d')
  context.clearRect(0, 0, pixelsX, pixelsY)
  const valid = Boolean(box && image && state?.capture.live)
  canvas.parentElement.classList.toggle('has-video', valid)
  if (!valid) return
  const sourceWidth = image.width * box.w, sourceHeight = image.height * box.h
  const fit = Math.min(pixelsX / sourceWidth, pixelsY / sourceHeight)
  const w = sourceWidth * fit, h = sourceHeight * fit
  const x = (pixelsX - w) / 2, y = (pixelsY - h) / 2
  context.drawImage(image, image.width * box.x, image.height * box.y, sourceWidth, sourceHeight, x, y, w, h)
  const shot = cam ? state.detection.shots[cam.source] : null
  function outline(region, color, {dashed = false, width = 1.4} = {}) {
    if (!region) return
    context.strokeStyle = color
    context.lineWidth = width * scale
    context.setLineDash(dashed ? [5 * scale, 3 * scale] : [])
    context.strokeRect(x + region.x * w, y + region.y * h, region.w * w, region.h * h)
  }
  if (cam && overlayInputs.zones.checked) {
    for (const [key, color] of Object.entries(colors)) outline(cam[key], color, {dashed: true})
  }
  if (overlayInputs.person.checked && shot?.person) {
    outline(shot.person, '#071015', {width: 5})
    outline(shot.person, '#58e7ff', {width: 2.5})
  }
  if (overlayInputs.face.checked) outline(shot?.face, '#f2be76')
}

function paint() {
  if (!state || !livePreset) return
  for (const bus of ['program', 'preview']) {
    const source = state.switcher[bus]
    const cam = cameras.find(item => item.cam.source === source)?.cam
    const composite = !state.switcher.simulated && livePreset[`${bus}_crop`]
    canvasFrame($(`#${bus}-pane canvas`), composite || cam?.crop, composite ? null : cam)
  }
  if (tab === 'monitor') {
    for (const {cam, canvas} of cameras) canvasFrame(canvas, cam.crop, cam)
    const canvas = $('#multiview')
    const stage = canvas.parentElement
    const ratio = image ? image.width / image.height : 16 / 9
    const heightLimit = stage.parentElement.classList.contains('enlarged') ? Infinity : 234
    const width = Math.min(stage.clientWidth, heightLimit * ratio)
    canvas.style.width = `${width}px`
    canvas.style.height = `${width / ratio}px`
    canvasFrame(canvas, full)
  }
  if (tab === 'calibration') paintEditor()
}

function videoSocket() {
  const ws = new WebSocket(`ws://${location.host}/video`)
  ws.binaryType = 'blob'
  ws.onopen = () => ws.send('frame')
  ws.onmessage = async message => {
    try {
      if (message.data.size > 8) {
        const bitmap = await createImageBitmap(message.data.slice(8, undefined, 'image/jpeg'))
        image?.close()
        image = bitmap
        paint()
      }
    } catch (error) {
      console.warn('Video frame could not be decoded', error)
    } finally {
      if (ws.readyState === WebSocket.OPEN) setTimeout(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send('frame')
      }, 22)
    }
  }
  ws.onclose = () => setTimeout(videoSocket, 600)
}

$('#expand-mv').onclick = event => {
  const enlarged = $('.multiview').classList.toggle('enlarged')
  event.target.textContent = enlarged ? 'Reduce' : 'Enlarge'
  paint()
}
for (const input of Object.values(overlayInputs)) input.onchange = paint
window.addEventListener('resize', paint)
new ResizeObserver(paint).observe($('.main-column'))

function changeTab(next) {
  tab = next
  document.body.classList.toggle('calibrating', tab === 'calibration')
  $('#page-title').textContent = pageLabels[tab]
  for (const section of all('.page-section')) section.hidden = section.id !== tab
  for (const button of all('[data-tab]')) {
    const active = button.dataset.tab === tab
    button.classList.toggle('active', active)
    if (active) button.setAttribute('aria-current', 'page')
    else button.removeAttribute('aria-current')
  }
  updateEditor()
  paint()
}
for (const button of all('[data-tab]')) button.onclick = () => changeTab(button.dataset.tab)

function markDirty() {
  dirty = true
  for (const button of all('[data-save]')) button.textContent = 'Save changes'
}

const cameraSpecs = [
  ['name', 'Camera name', 'text'], ['source', 'ATEM input ID', 'number', 1, 65535, 1],
  ['role', 'Automation role', roles], ['priority', 'Priority (higher first)', 'number', 0, 100, 1],
  ['enabled', 'Enable automation', 'checkbox'],
  ['person_conf', 'Person confidence', 'number', 0, 1, .01],
  ['person_min', 'Min subject height', 'number', 0, 1, .01],
  ['person_max', 'Max subject height', 'number', 0, 1, .01],
  ['face_required', 'Require a face', 'checkbox'],
  ['face_conf', 'Face confidence', 'number', 0, 1, .01],
  ['face_min', 'Min face height', 'number', 0, 1, .01],
  ['headroom_min', 'Min headroom (0–1)', 'number', 0, 1, .005],
  ['motion_limit', 'Motion limit (% diagonals/s, 0 off)', 'number', 0, 300, .1],
  ['check_exposure', 'Check for images that are too bright or too dark', 'checkbox'],
  ['dark_face_limit', 'Face darkness cutoff (0–255, 0 off)', 'number', 0, 255, 1],
]
const timingSpecs = [
  ['framing', 'Framing protection', 'checkbox'],
  ['interval_mode', 'Interval style', {fixed: 'Fixed', random: 'Random range'}],
  ['fixed', 'Fixed interval (s)', 'number', .01, 3600], ['random_min', 'Random minimum (s)', 'number', .01, 3600],
  ['random_max', 'Random maximum (s)', 'number', .01, 3600], ['eligible_dwell', 'Eligibility dwell (s)', 'number'],
  ['edge_dwell', 'Sustain at edge (s)', 'number'], ['return_dwell', 'Stable return (s)', 'number'],
  ['missing_grace', 'Missing / unusable grace (s)', 'number'], ['manual_hold', 'Manual hold (s)', 'number'],
  ['min_shot', 'Minimum timed shot (s)', 'number'], ['min_gap', 'Minimum cut gap (s)', 'number'],
  ['avoid_repeat', 'Avoid previous shot', 'checkbox'], ['edge_margin', 'Exit proximity margin', 'number', 0, .25, .005],
  ['frame_stale', 'Max frame age (s)', 'number', .11, 30], ['detection_stale', 'Max detection age (s)', 'number', .11, 30],
  ['atem_stale', 'Max control age (s)', 'number', .26, 30], ['confirm_timeout', 'Cut confirmation (s)', 'number', .11, 30],
]

function makeFields(parent, data, specs) {
  const availableSpecs = specs.filter(([key]) => Object.hasOwn(data, key))
  parent.replaceChildren(...availableSpecs.map(([key, title, type, min = 0, max = 3600, step = .01]) => {
    const label = node('label', type === 'checkbox' ? 'toggle-field' : '')
    const input = node(typeof type === 'object' ? 'select' : 'input')
    if (typeof type === 'object') selectOptions(input, Object.entries(type), data[key])
    else {
      input.type = type
      if (type === 'checkbox') input.checked = data[key]
      else input.value = data[key]
      if (type === 'text') input.maxLength = 60
      if (type === 'number') Object.assign(input, {min, max, step})
    }
    input.oninput = () => {
      if (type === 'number' && (input.value === '' || !input.validity.valid)) return
      data[key] = type === 'checkbox' ? input.checked : type === 'number' ? input.valueAsNumber : input.value
      markDirty()
      if (key === 'name') $('#edit-camera').options[selected].textContent = input.value
    }
    if (type === 'checkbox') label.append(input, document.createTextNode(title))
    else label.append(document.createTextNode(title), input)
    return label
  }))
}

function buildFields() {
  if (!draft) return
  makeFields($('#camera-fields'), draft.cameras[selected], cameraSpecs)
  makeFields($('#timing-fields'), draft.timing, timingSpecs)
  for (const button of all('[data-save]')) button.textContent = 'Save preset'
}

function activeRegion() { return $('#edit-region').value }
function editingFull() { return activeRegion() === 'crop' || activeRegion().endsWith('_crop') }
function activeCrop() { return editingFull() ? full : draft.cameras[selected].crop }
function regionValue() {
  const key = activeRegion()
  return key.endsWith('_crop') ? draft[key] : draft.cameras[selected][key]
}
function setRegion(box) {
  const key = activeRegion()
  if (key.endsWith('_crop')) draft[key] = box
  else draft.cameras[selected][key] = box
  markDirty()
}

function updateEditor() {
  if (!draft) return
  $('#add-camera').disabled = draft.cameras.length >= cameraLimit
  $('#remove-camera').disabled = draft.cameras.length <= 1
  const key = activeRegion()
  $('#edit-hint').textContent = editingFull()
    ? 'Draw a crop on the captured Multiview. Drag its interior to move it or a corner handle to resize it.'
    : 'Move or resize the selected zone over the live camera tile. Keep Return inside Exit and Exit inside Tracking.'
  $('#clear-region').hidden = !key.endsWith('_crop') || !regionValue()
  $('#learn-signal').disabled = false
  $('#clear-signal').disabled = !draft.cameras[selected].signal_ref
  $('#rect-fields').replaceChildren(...keys.map((key, index) => {
    const label = node('label', '', ['Left', 'Top', 'Width', 'Height'][index])
    const input = node('input')
    Object.assign(input, {type: 'number', min: index < 2 ? 0 : .01, max: 1, step: 'any'})
    input.value = regionValue()?.[key] ?? ''
    input.onchange = () => {
      if (input.value === '' || !input.reportValidity()) return
      const next = {...(regionValue() || {x: .05, y: .05, w: .45, h: .45}), [key]: input.valueAsNumber}
      if (next.x + next.w > 1.0000001 || next.y + next.h > 1.0000001) {
        input.value = regionValue()?.[key] ?? ''
        toast('Rectangle must fit inside the video', true)
        return
      }
      setRegion(next)
      drawRegions()
    }
    label.append(input)
    return label
  }))
  drawRegions()
  paint()
}

function updateCameraList() {
  selectOptions($('#edit-camera'), draft.cameras.map((cam, index) => [index, cam.name]), selected)
  makeFields($('#camera-fields'), draft.cameras[selected], cameraSpecs)
  setDrawing(false)
  markDirty()
  updateEditor()
}

$('#add-camera').onclick = () => {
  if (!draft || draft.cameras.length >= cameraLimit) return
  const usedSources = new Set(draft.cameras.map(camera => camera.source))
  const source = Array.from({length: cameraLimit}, (_, index) => index + 1).find(id => !usedSources.has(id))
  const slots = Array.from({length: 8}, (_, index) => ({
    x: (index % 4) * .25, y: .5 + Math.floor(index / 4) * .25, w: .25, h: .25,
  }))
  const crop = slots.find(slot => draft.cameras.every(camera => {
    const x = camera.crop.x + camera.crop.w / 2, y = camera.crop.y + camera.crop.h / 2
    return x < slot.x || x >= slot.x + slot.w || y < slot.y || y >= slot.y + slot.h
  })) || slots[draft.cameras.length]
  draft.cameras.push({
    ...structuredClone(draft.cameras[0]), source, crop, name: `Camera ${source}`,
    role: 'manual', active: true, enabled: false, priority: 0, signal_ref: null,
  })
  selected = draft.cameras.length - 1
  $('#edit-region').value = 'crop'
  updateCameraList()
}

$('#remove-camera').onclick = () => {
  if (!draft || draft.cameras.length <= 1) return
  draft.cameras.splice(selected, 1)
  selected = Math.min(selected, draft.cameras.length - 1)
  updateCameraList()
}

function drawRegions() {
  if (!draft) return
  const key = activeRegion()
  const cam = draft.cameras[selected]
  const items = key === 'crop'
    ? draft.cameras.map((camera, index) => ({box: camera.crop, title: camera.name, key: '', active: index === selected}))
    : key.endsWith('_crop')
      ? [{box: draft[key], title: regions[key], key: '', active: true}]
      : Object.keys(colors).map(region => ({box: cam[region], title: regions[region], key: region, active: key === region}))
  editor.replaceChildren(...items.filter(item => item.box)
    .sort((a, b) => Number(a.active) - Number(b.active))
    .map(({box, title, key, active}) => {
      const region = node('div', `region ${key === 'tracking' ? 'track' : key.replace('_', '-')} ${active ? 'active' : ''}`)
      Object.assign(region.style, {left: `${100 * box.x}%`, top: `${100 * box.y}%`, width: `${100 * box.w}%`, height: `${100 * box.h}%`})
      region.append(node('span', '', title))
      if (active) for (const direction of ['nw', 'ne', 'sw', 'se']) {
        const handle = node('div', `handle ${direction}`)
        handle.dataset.handle = direction
        region.append(handle)
      }
      return region
    }))
}

function paintEditor() {
  const box = activeCrop()
  const ratio = image ? (image.width * box.w) / (image.height * box.h) : 16 / 9
  const stage = $('#editor-video')
  const width = Math.min(stage.parentElement.clientWidth - 28, 475 * ratio)
  stage.style.width = `${Math.max(0, width)}px`
  stage.style.aspectRatio = String(ratio)
  canvasFrame($('#calibration-canvas'), box)
}

function setDrawing(value) {
  drawing = value
  $('#draw').setAttribute('aria-pressed', String(value))
  editor.classList.toggle('drawing', value)
}
$('#draw').onclick = () => setDrawing(!drawing)
$('#clear-region').onclick = () => { setRegion(null); updateEditor() }
$('#edit-camera').onchange = event => {
  selected = Number(event.target.value)
  setDrawing(false)
  makeFields($('#camera-fields'), draft.cameras[selected], cameraSpecs)
  updateEditor()
}
$('#edit-region').onchange = () => { setDrawing(false); updateEditor() }
$('#learn-signal').onclick = () => update(async () => {
  const camera = draft.cameras[selected]
  camera.signal_ref = (await api('/api/calibration/signal', 'POST', {crop: camera.crop})).hash
  markDirty()
  updateEditor()
}, 'No-signal image learned. Save to apply.')
$('#clear-signal').onclick = () => {
  draft.cameras[selected].signal_ref = null
  markDirty()
  updateEditor()
}

function clamp(value, min = 0, max = 1) { return Math.min(max, Math.max(min, value)) }
function pointer(event) {
  const bounds = editor.getBoundingClientRect()
  return {x: clamp((event.clientX - bounds.x) / bounds.width), y: clamp((event.clientY - bounds.y) / bounds.height)}
}
editor.onpointerdown = event => {
  if (event.button !== 0) return
  const box = regionValue()
  const start = pointer(event)
  if (!drawing && (!box || !event.target.closest('.region.active'))) return
  gesture = {start, box: box && {...box}, action: drawing ? 'draw' : event.target.dataset.handle || 'move'}
  editor.setPointerCapture(event.pointerId)
}
editor.onpointermove = event => {
  if (!gesture) return
  const {start, box, action} = gesture
  const p = pointer(event)
  const dx = p.x - start.x, dy = p.y - start.y
  let next
  if (action === 'draw') {
    next = {x: Math.min(p.x, start.x), y: Math.min(p.y, start.y), w: Math.abs(dx), h: Math.abs(dy)}
  } else if (action === 'move') {
    next = {...box, x: clamp(box.x + dx, 0, 1 - box.w), y: clamp(box.y + dy, 0, 1 - box.h)}
  } else {
    const right = box.x + box.w, bottom = box.y + box.h
    const x = action.includes('w') ? clamp(box.x + dx, 0, right - .01) : box.x
    const y = action.includes('n') ? clamp(box.y + dy, 0, bottom - .01) : box.y
    const r = action.includes('e') ? clamp(right + dx, x + .01, 1) : right
    const b = action.includes('s') ? clamp(bottom + dy, y + .01, 1) : bottom
    next = {x, y, w: r - x, h: b - y}
  }
  if (next.w < .009999999 || next.h < .009999999) return
  setRegion(Object.fromEntries(keys.map(key => [key, Number(next[key].toFixed(6))])))
  drawRegions()
}
editor.onpointerup = editor.onpointercancel = () => {
  if (!gesture) return
  gesture = null
  setDrawing(false)
  updateEditor()
}

for (const button of all('[data-save]')) {
  button.onclick = () => update(async () => {
    if (!draft) return
    const invalid = all('input', $(`#${tab}`)).find(input => !input.validity.valid)
    if (invalid) { invalid.reportValidity(); throw new Error('Check the highlighted setting') }
    loadPreset(await api('/api/presets/active', 'PUT', {preset: draft, epoch: currentEpoch}))
  }, 'Preset saved')
}
$('#preset-list').onchange = event => update(async () => {
  if (dirty && !window.confirm('Discard unsaved changes and load this preset?')) {
    event.target.value = livePreset.name
    return
  }
  try {
    loadPreset(await api('/api/presets/activate', 'POST', {name: event.target.value}))
  } catch (error) {
    event.target.value = livePreset.name
    throw error
  }
})
for (const [selector, duplicate] of [['#create-preset', false], ['#copy-preset', true]]) {
  $(selector).onclick = () => update(async () => {
    if (dirty) throw new Error('Save changes before switching presets')
    loadPreset(await api(`/api/presets/new?duplicate=${duplicate}`, 'POST', {name: $('#new-name').value}))
    $('#new-name').value = ''
  }, 'Preset created')
}
$('#export-preset').onclick = () => { location.href = '/api/presets/export' }
$('#import-preset').onchange = event => update(async () => {
  try {
    if (dirty) throw new Error('Save changes before importing')
    if (!event.target.files.length) return
    const preset = JSON.parse(await event.target.files[0].text())
    loadPreset(await api('/api/presets/import', 'POST', preset))
    toast('Preset imported')
  } finally {
    event.target.value = ''
  }
})

update(fetchPresets)
videoSocket()
