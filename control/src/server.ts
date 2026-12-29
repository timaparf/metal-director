import { createServer, IncomingMessage, ServerResponse } from 'node:http'
import { randomUUID } from 'node:crypto'
import { performance } from 'node:perf_hooks'
import { isIPv4 } from 'node:net'
import { Atem, AtemConnectionStatus, Enums } from 'atem-connection'

type Action = 'preview' | 'cut' | 'transition' | 'direct'
type Command = {
  action: Action
  source: number
  expectedProgram: number
  expectedPreview?: number
  guard: string
}

type State = {
  connected: boolean
  program: number | null
  preview: number | null
  transitioning: boolean
  model: string
  apiVersion: string | null
  videoMode: string | null
  transitionSupported: boolean
  transitionNote: string
  sources: Record<number, string>
}

const mode = process.env.ATEM_MODE ?? 'simulated'
if (mode !== 'physical' && mode !== 'simulated') throw new Error('ATEM_MODE must be simulated or physical')
const simulated = mode === 'simulated'
const initialIp = process.env.ATEM_IP
const port = Number(process.env.ATEM_PORT || 8766)
const transitionVerified = process.env.ATEM_TRANSITION === 'verified'
if (!simulated && initialIp && !isIPv4(initialIp)) throw new Error('ATEM_IP must be an IPv4 address')
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid ATEM_PORT')

const base: State = {
  connected: false, program: null, preview: null, transitioning: false,
  model: 'ATEM Television Studio HD', apiVersion: null, videoMode: null,
  transitionSupported: false, transitionNote: 'Enter the ATEM IP address', sources: {},
}
let state: State = simulated ? {
  ...base, connected: true, program: 1, preview: 2, model: 'Simulated ATEM',
  videoMode: 'Demo Multiview', transitionSupported: true, transitionNote: '',
} : base
let contact = performance.now()
let revision = 0
let busy = false
let suppressNext = false
let commandedProgram: number | null = null
let programIntent: number | null = null
let uncertainAck: Promise<void> | null = null
const instance = randomUUID()
const streams = new Set<ServerResponse>()
let atem: Atem | null = null
let ip: string | null = null
let configuring = false
let probing: Atem | null = null

function guard() { return `${instance}:${revision}` }

function usesTimeProbe() {
  return (atem?.state?.info.apiVersion ?? 0) >= Enums.ProtocolVersion.V8_0
}

function snapshot() {
  return {
    ...state, simulated, guard: guard(), contactAge: !simulated && usesTimeProbe() ? (performance.now() - contact) / 1000 : 0,
    liveness: simulated ? 'simulated' : usesTimeProbe() ? 'time request ACK' : 'ATEM transport keepalive',
    busy: busy || configuring || uncertainAck !== null, suppressNext, programIntent, ip,
  }
}

function broadcast() {
  const packet = 'data: ' + JSON.stringify(snapshot()) + '\n\n'
  for (const stream of streams) {
    // Disconnect slow clients so they reconnect to a complete snapshot.
    if (!stream.write(packet)) stream.destroy()
  }
}

function update(next: State) {
  if (next.program !== state.program || next.connected !== state.connected) {
    revision++
    programIntent = next.connected && next.program === commandedProgram ? commandedProgram : null
    commandedProgram = null
  }
  state = next
  broadcast()
}

function physicalState() {
  const live = atem?.state
  const me = live?.video.mixEffects[0]
  if (!live || !me) {
    if (state.connected) update({...state, connected: false, transitionSupported: false, transitionNote: 'Waiting for M/E state'})
    return
  }
  const compatible = live.info.model === Enums.Model.TVSHD
  const supported = transitionVerified && ip === initialIp && compatible && me.transitionProperties !== undefined
  update({
    connected: true, program: me.programInput, preview: me.previewInput, transitioning: me.transitionPosition.inTransition,
    model: live.info.productIdentifier ?? Enums.Model[live.info.model] ?? base.model,
    apiVersion: live.info.apiVersion == null ? null : String(live.info.apiVersion),
    videoMode: Enums.VideoMode[live.settings.videoMode] ?? String(live.settings.videoMode),
    transitionSupported: supported, transitionNote: supported ? '' : 'ATEM transition awaits off-air verification',
    sources: Object.fromEntries(Object.values(live.inputs).flatMap(input => input ? [[input.inputId, input.longName]] : [])),
  })
}

async function connectPhysical(address: string) {
  if (simulated) throw new RequestError(404, 'Physical setup is unavailable in the simulator')
  if (configuring || busy || uncertainAck || state.transitioning) throw new RequestError(409, 'Switcher busy')
  configuring = true
  const previous = atem
  atem = null
  ip = address
  revision++
  commandedProgram = programIntent = null
  update({...base, transitionNote: `Waiting for ATEM at ${address}`})
  try {
    if (previous) await previous.destroy()
    const client = new Atem()
    atem = client
    client.on('connected', () => {
      if (atem !== client) return
      contact = performance.now()
      physicalState()
    })
    client.on('stateChanged', () => { if (atem === client) physicalState() })
    client.on('receivedCommands', () => { if (atem === client) contact = performance.now() })
    client.on('disconnected', () => {
      if (atem !== client) return
      uncertainAck = null
      update({...state, connected: false, transitioning: false, transitionSupported: false,
              transitionNote: `Waiting for ATEM at ${address}`})
    })
    client.on('error', message => console.error('ATEM:', message))
    await client.connect(address)
  } finally {
    configuring = false
    broadcast()
  }
}

if (!simulated) {
  setInterval(() => {
    const client = atem
    if (!client || !state.connected || probing === client || !usesTimeProbe()) return
    probing = client
    // A read-only request. Its transport ACK distinguishes an idle switcher from a broken network.
    client.requestTime().then(() => { if (atem === client) contact = performance.now() }).catch(() => {})
      .finally(() => { if (probing === client) probing = null })
  }, 500).unref()
}
setInterval(broadcast, 250).unref()

class RequestError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

function validate(value: unknown): Command {
  if (typeof value !== 'object' || value === null) throw new RequestError(422, 'Invalid command')
  const body = value as Command
  if (!['preview', 'cut', 'direct', 'transition'].includes(body.action) || typeof body.guard !== 'string' ||
      !Number.isInteger(body.source) || body.source < 0 || body.source > 65535 || !Number.isInteger(body.expectedProgram)) {
    throw new RequestError(422, 'Invalid switcher command')
  }
  return body
}

async function execute(c: Command) {
  if (!state.connected || (atem && (atem.status !== AtemConnectionStatus.CONNECTED ||
      (usesTimeProbe() && performance.now() - contact > 2000))))
    throw new RequestError(503, 'ATEM contact is stale')
  if (busy || configuring || uncertainAck || state.transitioning) throw new RequestError(409, 'Switcher busy')
  if (guard() !== c.guard || state.program !== c.expectedProgram)
    throw new RequestError(409, 'Program changed before dispatch')
  if ((c.action === 'preview' || c.action === 'cut' || c.action === 'transition') &&
      (state.preview !== c.expectedPreview || (c.action !== 'preview' && state.preview !== c.source)))
    throw new RequestError(409, 'Preview changed before dispatch')
  if (c.action === 'transition' && !state.transitionSupported)
    throw new RequestError(409, state.transitionNote)
  if (c.action !== 'preview' && c.source === state.program)
    throw new RequestError(409, 'Source is already on Program')
  const allowed = state.sources[c.source] !== undefined
  if (!simulated && (c.action === 'preview' || c.action === 'direct') && !allowed)
    throw new RequestError(422, 'Source is not reported by ATEM')
  busy = true
  if (c.action !== 'preview') commandedProgram = c.source
  let timeout: NodeJS.Timeout | undefined
  try {
    if (simulated) {
      if (c.action === 'preview') update({...state, preview: c.source})
      else if (suppressNext) {
        suppressNext = false
        commandedProgram = null
        broadcast()
      } else {
        update({...state, program: c.source, preview: c.action === 'direct' ? state.preview : state.program})
      }
      return
    }
    if (!atem) throw new RequestError(503, 'ATEM is unavailable')
    const ack = c.action === 'preview' ? atem.changePreviewInput(c.source, 0)
      : c.action === 'cut' ? atem.cut(0)
      : c.action === 'transition' ? atem.autoTransition(0)
      : atem.changeProgramInput(c.source, 0)
    const clearTransportHold = () => {
      if (uncertainAck === ack) {
        uncertainAck = null
        broadcast()
      }
    }
    ack.then(clearTransportHold, clearTransportHold)
    await Promise.race([ack, new Promise<never>((_, reject) => {
      timeout = setTimeout(() => {
        uncertainAck = ack
        reject(new RequestError(504, 'ATEM command transport timed out'))
      }, 2500)
    })])
  } finally {
    clearTimeout(timeout)
    busy = false
    broadcast()
  }
}

async function readJson(req: IncomingMessage): Promise<unknown> {
  let body = ''
  for await (const chunk of req) {
    body += chunk.toString()
    if (body.length > 8192) throw new RequestError(413, 'Request too large')
  }
  try { return JSON.parse(body) } catch { throw new RequestError(400, 'Invalid JSON') }
}

function simulate(value: unknown) {
  if (!simulated) throw new RequestError(404, 'Simulation is disabled')
  if (typeof value !== 'object' || value === null) throw new RequestError(422, 'Invalid simulator command')
  const body = value as { action?: string, source?: number }
  if (body.action === 'connection') {
    const connected = !state.connected
    update({...state, connected, transitionSupported: connected, transitionNote: connected ? '' : 'ATEM disconnected'})
  } else if (body.action === 'confirm') {
    suppressNext = !suppressNext
    broadcast()
  } else if (body.action === 'panel' && Number.isInteger(body.source) && body.source! > 0 && body.source! <= 65535) {
    if (!state.connected) throw new RequestError(503, 'Simulated ATEM disconnected')
    commandedProgram = null
    update({...state, program: body.source!})
  } else {
    throw new RequestError(422, 'Invalid simulator command')
  }
}

createServer(async (req, res) => {
  try {
    if (req.method === 'GET' && req.url === '/events') {
      res.writeHead(200, {'Content-Type':'text/event-stream', 'Cache-Control':'no-store', Connection:'keep-alive'})
      streams.add(res)
      res.on('close', () => streams.delete(res))
      res.write('data: ' + JSON.stringify(snapshot()) + '\n\n')
      return
    }
    if (req.method === 'GET' && req.url === '/state') {
      res.writeHead(200, {'Content-Type':'application/json', 'Cache-Control':'no-store'})
      res.end(JSON.stringify(snapshot()))
      return
    }
    if (req.method !== 'POST') throw new RequestError(404, 'Unknown bridge route')
    if (!(req.headers['content-type'] || '').startsWith('application/json'))
      throw new RequestError(415, 'Expected JSON')
    if (req.headers.origin) throw new RequestError(403, 'Direct browser control is disabled')
    const value = await readJson(req)
    if (req.url === '/command') await execute(validate(value))
    else if (req.url === '/simulate') simulate(value)
    else if (req.url === '/connect') {
      const address = (value as { ip?: unknown } | null)?.ip
      if (typeof address !== 'string' || !isIPv4(address)) throw new RequestError(422, 'Enter a valid IPv4 address')
      await connectPhysical(address)
    }
    else throw new RequestError(404, 'Unknown bridge route')
    res.writeHead(200, {'Content-Type':'application/json'})
    res.end(JSON.stringify(snapshot()))
  } catch (error) {
    res.writeHead(error instanceof RequestError ? error.status : 502, {'Content-Type':'application/json'})
    res.end(JSON.stringify({error: error instanceof Error ? error.message : String(error)}))
  }
}).listen(port, '127.0.0.1', () => {
  console.log(`ATEM bridge on http://127.0.0.1:${port} (${simulated ? 'simulation' : 'physical'})`)
  if (!simulated && initialIp) connectPhysical(initialIp).catch(error => console.error('ATEM connection:', error))
})
