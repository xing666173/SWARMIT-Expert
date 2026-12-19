import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { realpathSync } from 'node:fs'
import { isAbsolute, relative } from 'node:path'

export const name = 'swarm-it'
export const inject = ['agents', 'subagents', 'tools']

const capabilities = [
  'swarm_it', 'tools/pre-execute', 'tools.guard', 'tools/result',
  'session/event', 'session/flush', 'subagent/start', 'subagent/end', 'agent/pre-step',
]
const delegation = new Set(['subagent', 'subagent_fork'])
const commands = new Set(['bash', 'pwsh', 'powershell', 'shell', 'run_code'])
const interrupt = new Set(['aborted', 'interrupted', 'cancelled'])
const coldUsageLimit = 256
const coldMetadataLimit = 64
const failure = 'SWARM_IT bridge unavailable. Check the isolated installation before retrying.'

function operation(args) {
  let i = 0
  while (i < args.length && args[i].startsWith('--')) {
    const flag = args[i++]
    if (flag === '--run' || flag === '--expect') i++
  }
  return args[i]
}

function longOperation(args) {
  const command = operation(args)
  return command === 'trial' || (command === 'pulse' && args.some(a => a === '--wait' || a.startsWith('--wait=')))
}

// Never forward provider secrets, tool transcripts or the user's startup options.
function startPython(config, action, options = {}) {
  const allowed = new Set([
    'PATH', 'PATHEXT', 'COMSPEC', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR',
    'TEMP', 'TMP', 'TMPDIR', 'HOME', 'USERPROFILE', 'LANG', 'LC_ALL', 'DSH_HOME',
  ])
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => allowed.has(k.toUpperCase())))
  return spawn(config.python, ['-I', '-S', '-B', '-X', 'utf8', config.bridge, action], {
    env, cwd: config.cwd, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true, ...options,
  })
}

function invoke(config, action, body, signal) {
  return new Promise((resolve, reject) => {
    const child = startPython(config, action, { timeout: action === 'tool' ? 150000 : 30000, signal })
    const chunks = []
    let size = 0
    const failed = () => reject(new Error(failure))
    child.on('error', failed)
    child.stdin.on('error', failed)
    child.stdout.on('data', chunk => {
      size += chunk.length
      if (size > 8 * 1024 * 1024) child.kill()
      else chunks.push(chunk)
    })
    child.on('close', code => {
      if (code !== 0 || size > 8 * 1024 * 1024) return failed()
      try {
        const reply = JSON.parse(Buffer.concat(chunks).toString('utf8'))
        if (typeof reply.active !== 'boolean') return failed()
        resolve(reply)
      } catch { failed() }
    })
    child.stdin.end(JSON.stringify(body))
  })
}

// The serialized root queue owns exactly one outstanding request. On a broken
// pipe we cannot know whether its last mutation committed, so never replay it.
export function streamBridge() {
  const channels = new Map()
  const stopping = new Set()
  function connect(config, key) {
    const child = startPython(config, 'stream')
    const stopped = new Promise(resolve => child.once('close', resolve))
    let timer, pending, buffer = '', closed = false
    function close() {
      if (closed) return
      closed = true
      stopping.add(stopped)
      stopped.then(() => stopping.delete(stopped))
      clearTimeout(timer)
      channels.delete(key)
      pending?.signal?.removeEventListener('abort', close)
      pending?.reject(new Error(failure))
      pending = undefined
      child.ref()
      child.stdin.destroy()
      if (child.exitCode === null) child.kill()
    }
    child.once('error', close)
    child.once('close', close)
    child.stdin.on('error', close)
    child.stdout.on('error', close)
    child.stdout.setEncoding('utf8')
    child.stdout.on('data', chunk => {
      buffer += chunk
      if (!pending || buffer.length > 8 * 1024 * 1024) return close()
      const end = buffer.indexOf('\n')
      if (end < 0) return
      if (end !== buffer.length - 1) return close()
      let reply
      try { reply = JSON.parse(buffer) } catch { return close() }
      if (typeof reply?.active !== 'boolean') return close()
      buffer = ''
      clearTimeout(timer)
      pending.signal?.removeEventListener('abort', close)
      pending.resolve(reply)
      pending = undefined
      timer = setTimeout(close, 20000)
      timer.unref()
      child.unref()
      child.stdin.unref?.()
      child.stdout.unref?.()
    })
    function send(line, signal) {
      return new Promise((resolve, reject) => {
        if (pending || closed) return reject(new Error(failure))
        child.ref()
        child.stdin.ref?.()
        child.stdout.ref?.()
        clearTimeout(timer)
        timer = setTimeout(close, 30000)
        pending = { signal, resolve, reject }
        signal?.addEventListener('abort', close, { once: true })
        child.stdin.write(line)
      })
    }
    const channel = { send, close }
    channels.set(key, channel)
    return channel
  }
  async function bridge(config, action, packet, signal) {
    signal?.throwIfAborted()
    if (config.stream === false || (action === 'tool' && longOperation(packet.args))) {
      return invoke(config, action, packet, signal)
    }
    const line = JSON.stringify({ action, packet }) + '\n'
    if (Buffer.byteLength(line) > 1024 * 1024) throw new Error('SWARM_IT request exceeds 1 MiB')
    const key = packet.rootId
    const channel = channels.get(key) ?? connect(config, key)
    return channel.send(line, signal)
  }
  bridge.close = () => {
    for (const channel of channels.values()) channel.close()
    return Promise.all(stopping)
  }
  return bridge
}

export function usageOf(raw) {
  const count = n => Number.isSafeInteger(n) && n >= 0
  const usage = {}
  if (count(raw.inputTokens)) {
    usage.input = raw.inputTokens + (raw.cacheReadTokens ?? 0) + (raw.cacheWriteTokens ?? 0)
  }
  if (count(raw.cacheReadTokens)) usage.cached = raw.cacheReadTokens
  if (count(raw.outputTokens)) usage.output = raw.outputTokens
  return usage
}

function serialize(state, callback) {
  const current = state.tail.then(callback)
  state.tail = current.catch(() => {})
  return current
}

function eventOf(e, root) {
  switch (e.type) {
    case 'turn/start': if (root) return { kind: 'start' }; break
    case 'turn/end': {
      const status = e.data.reason.kind
      if (root) return { kind: interrupt.has(status) ? 'interrupt' : 'stop', status }
      break
    }
    case 'request/header': if (e.data.reason === 'resume') return { kind: 'restore' }; break
    case 'compaction/start': return { kind: 'compact_start' }
    case 'compaction/end': return { kind: 'compact_end' }
    case 'assistant/message':
      if (e.data.usage) return { kind: 'usage', usage: usageOf(e.data.usage) }
      break
    case 'user/message':
      if (e.data.source?.kind === 'agent-message') {
        return { kind: 'message', status: 'received', peer: e.data.source.senderSessionId }
      }
  }
}

export function apply(ctx, config) {
  return register(ctx, config, streamBridge())
}

// Separate injection point for testing with a deterministic in-memory bridge.
export function register(ctx, config, bridge) {
  if (![config.python, config.bridge, config.cwd].every(value => typeof value === 'string' && isAbsolute(value))
      || !Number.isSafeInteger(config.capacity) || config.capacity < 1) throw new Error('Invalid SWARM_IT profile')
  const project = realpathSync(config.cwd)
  const roots = new Map()
  const owners = new Map()
  const checked = new WeakSet()
  const calls = new WeakMap()

  function bind(agent) {
    if (!agent) return
    const root = ctx.subagents.rootOf(agent)
    const path = root.session.header.cwd ?? process.cwd()
    if (relative(project, realpathSync(path))) return
    let state = roots.get(root.id)
    if (!state) {
      state = {
        tail: Promise.resolve(), pending: [], active: undefined,
        mail: new Map(), recovery: new Map(), opening: new Set(),
      }
      roots.set(root.id, state)
    }
    const { limit } = ctx.subagents.capacityOf(agent)
    const selection = agent.model?.current?.() ?? agent.options
    const identity = {
      rootId: root.id, agentId: agent.id, sessionId: agent.id, cwd: config.cwd,
      capacity: Math.min(config.capacity, limit), capabilities,
      model: selection?.model, effort: selection?.reasoningEffort,
    }
    const bound = { state, identity }
    owners.set(agent.id, bound)
    return bound
  }

  function lookup(id) {
    const agent = ctx.agents.get(id)
    if (agent) {
      try { return bind(agent) } catch { /* child may already be closing */ }
    }
    return owners.get(id)
  }

  async function probe(bound) {
    const { state, identity } = bound
    if (state.active === undefined) {
      const reply = await bridge(config, 'probe', identity)
      state.active = reply.active
      if (!state.active) {
        const cold = state.pending
        state.pending = []
        for (const item of cold) {
          if (retainUnbound(state, item)) state.pending.push(item)
        }
      }
    }
  }

  async function drain(state) {
    clearTimeout(state.timer)
    state.timer = undefined
    while (state.active && state.pending.length) {
      const [first] = state.pending
      const events = []
      for (const item of state.pending) {
        if (item.identity.agentId !== first.identity.agentId || events.length >= 64) break
        events.push(item.event)
        if (item.event.kind === 'restore' || item.event.kind === 'compact_end') break
      }
      state.pending.splice(0, events.length)
      const reply = await bridge(config, 'event', { ...first.identity, events })
      state.active = reply.active
      const last = events.at(-1)
      if (reply.active && state.recovery.has(first.identity.agentId) &&
          ['start', 'restore', 'compact_end'].includes(last.kind)) {
        state.recovery.set(first.identity.agentId, String(reply.context ?? '').slice(0, 4096))
      }
    }
  }

  function flush(state) {
    return serialize(state, () => drain(state)).catch(() => ctx.logger.warn(failure))
  }

  function retainUnbound(state, { identity, event }) {
    if (identity.agentId !== identity.rootId) return false
    if (event.kind === 'start') state.pending = []
    else if (event.kind === 'tool_start' && event.tool === 'swarm_it') {
      state.pending = state.pending.filter(x => ['start', 'restore', 'usage'].includes(x.event.kind))
    } else if (event.kind !== 'usage' && event.kind !== 'restore') return false
    return true
  }

  function rootUsage(item) {
    return item.event.kind === 'usage' && item.identity.agentId === item.identity.rootId
  }

  function enqueue(bound, event) {
    const { state, identity } = bound
    const item = { identity, event }
    if (!state.active) {
      if (state.active === false && !retainUnbound(state, item)) return
      // No message text or tool arguments. Keep the root's current turn costs
      // independent of the bounded pre-probe queue of other event metadata.
      if (event.kind === 'start' && identity.agentId === identity.rootId) {
        state.pending = state.pending.filter(x => !rootUsage(x))
        state.truncated = false
      }
      const usage = state.pending.filter(rootUsage)
      if (rootUsage(item)) {
        if (usage.some(x => x.event.id === event.id)) return
        if (usage.length >= coldUsageLimit) {
          state.pending.splice(state.pending.indexOf(usage[0]), 1)
          state.truncated = true
        }
      } else if (state.pending.length - usage.length >= coldMetadataLimit) {
        const start = state.pending.findLast(x => x.event.kind === 'start' && x.identity.agentId === x.identity.rootId)
        const oldest = state.pending.findIndex(x => x !== start && !rootUsage(x))
        state.pending.splice(oldest, 1)
      }
    }
    state.pending.push(item)
    if (state.active && !state.timer) state.timer = setTimeout(() => flush(state), 100)
  }

  // DSH also uses agent-message to carry the initial assignment. Correlate
  // both directions by the inbox ID returned from the actual send_message.
  function trackDelivery(bound, messageId, event) {
    if (typeof messageId !== 'string' || !messageId || !bound.state.active) return
    const { mail } = bound.state
    const entry = mail.get(messageId) ?? {}
    const actor = bound.identity.agentId
    if (event.status === 'sent') entry.send = { actor, peer: event.peer }
    else entry.receipt = { actor, bound, event }
    const { send, receipt } = entry
    if (send && receipt) {
      if (send.actor === receipt.event.peer && send.peer === receipt.actor) {
        enqueue(receipt.bound, receipt.event)
      }
      mail.delete(messageId)
    } else {
      mail.set(messageId, entry)
      if (mail.size > 512) mail.delete(mail.keys().next().value)
    }
  }

  ctx.on('session/event', (session, e) => {
    if (e.type === 'tool/result') {
      owners.get(session.id)?.state.opening.delete(e.data.message.toolCallId)
      return
    }
    if (e.type === 'tool/call') {
      if (e.data.name !== 'swarm_it') return
      let args
      try { args = JSON.parse(e.data.arguments).args } catch { return }
      if (Array.isArray(args) && args.every(s => typeof s === 'string') &&
          ['intake', 'init'].includes(operation(args))) {
        lookup(session.id)?.state.opening.add(e.data.callId)
      }
      return
    }
    const bound = lookup(session.id)
    if (!bound) return
    const detail = eventOf(e, bound.identity.rootId === session.id)
    if (!detail) return
    // A new root turn (e.g. a child's completion notice) is not a restart.
    if (detail.kind === 'start' && bound.state.active) return
    const event = { id: session.id + ':' + e.seq, at: e.time, ...detail }
    if (detail.kind === 'message') return trackDelivery(bound, e.data.id, event)
    // request/header:resume follows the first pre-step. A restored root with
    // previous turns can already probe its binding before that first request.
    const resumed = detail.kind === 'start' && e.data.turn > 1 && bound.state.active === undefined
    const lateHeader = detail.kind === 'restore' && bound.state.announced === session.id
    if (lateHeader) bound.state.announced = undefined
    if (resumed || (detail.kind === 'restore' && !lateHeader) || detail.kind === 'compact_end') {
      bound.state.recovery.set(session.id, null)
    }
    enqueue(bound, event)
    if (resumed || (detail.kind === 'restore' && bound.state.active === undefined)) {
      if (resumed) bound.state.announced = session.id
      serialize(bound.state, async () => { await probe(bound); await drain(bound.state) })
        .catch(() => ctx.logger.warn(failure))
    }
  })

  ctx.on('session/flush', session => {
    const bound = owners.get(session.id)
    if (bound) return flush(bound.state)
  })

  // Add one scoped notice to an existing model step. Never create a new turn
  // or treat the notice as a worker's four-file read or a user's confirmation.
  ctx.on('agent/pre-step', async ({ agent, signal }, next) => {
    const decision = await next()
    const state = owners.get(agent.id)?.state
    if (decision.kind !== 'enter' || !state?.recovery.has(agent.id)) return decision
    await flush(state)
    if (signal?.aborted) return decision
    const text = state.recovery.get(agent.id)
    state.recovery.delete(agent.id)
    if (!state.active || text == null) return decision
    const notice = Object.freeze({
      id: randomUUID(), role: 'user',
      source: Object.freeze({ kind: 'swarm-it-recovery', form: 'notice', summary: 'SWARM_IT recovery' }),
      content: Object.freeze([Object.freeze({
        type: 'text',
        text: '[SWARM_IT plugin • recovery data only, no approval] Check current ledger and gates. Workers must reread their authorized records.\n' + text,
      })]),
    })
    return { ...decision, messages: [...decision.messages, notice] }
  })

  function lifecycle(info, kind) {
    const parent = lookup(info.parentSessionId)
    if (!parent || !info.local) return
    const bound = {
      state: parent.state,
      identity: { ...parent.identity, agentId: info.id, sessionId: info.id, model: undefined, effort: undefined },
    }
    owners.set(info.id, bound)
    enqueue(bound, {
      id: info.id + ':' + info.runId + ':' + kind, at: Date.now(), kind,
      peer: info.parentSessionId, status: info.stopReason,
    })
  }
  ctx.on('subagent/start', info => lifecycle(info, 'start'))
  ctx.on('subagent/end', info => lifecycle(info, interrupt.has(info.stopReason) ? 'interrupt' : 'stop'))

  const critical = exec => delegation.has(exec.name) || commands.has(exec.name) || exec.name === 'send_message'
  ctx.on('tools/pre-execute', async (exec, next) => {
    const policy = await next()
    if (policy.kind !== 'allow' && policy.kind !== 'ask') return policy
    if (!exec.agent) return policy
    let bound
    try {
      bound = bind(exec.agent)
      if (!bound) return policy
      const { state, identity } = bound
      const call = { tool: exec.name, callId: exec.callId }
      const id = randomUUID()
      calls.set(exec, { bound, call, id })
      const event = { id: id + ':before', kind: 'tool_start', at: Date.now(), ...call }
      if (!critical(exec)) {
        enqueue(bound, event)
        return policy
      }
      return await serialize(state, async () => {
        await probe(bound)
        if (!state.active && state.opening.size) {
          return { kind: 'deny', reason: 'Wait for SWARM_IT initialization before starting managed tools.' }
        }
        if (state.active) {
          await drain(state)
          if (commands.has(exec.name)) event.tool_input = exec.arguments
          if (exec.name === 'send_message') {
            event.peerPath = exec.arguments.agent
            event.peer = await ctx.subagents.resolveName(exec.agent, event.peerPath, exec.signal)
            call.peer = event.peer
          }
          const reply = await bridge(config, 'event', { ...identity, events: [event] }, exec.signal)
          state.active = reply.active
          if (reply.allow !== true) return { kind: 'deny', reason: reply.reason || 'SWARM_IT declined this action' }
        }
        checked.add(exec)
        return policy
      })
    } catch {
      if (critical(exec)) return { kind: 'deny', reason: failure }
      ctx.logger.warn(failure)
      return policy
    }
  })

  // DSH's final guard is synchronous. Never promote an approval or override a denial.
  ctx.tools.guard(exec => {
    if (!critical(exec) || !exec.agent || checked.has(exec)) return
    try { if (!bind(exec.agent)) return } catch { return failure }
    return 'SWARM_IT did not receive a pre-execution decision'
  })

  ctx.on('tools/result', (exec, result) => {
    const tracked = calls.get(exec)
    if (!tracked) return
    const { bound, call, id } = tracked
    enqueue(bound, {
      id: id + ':after', kind: 'tool_end', at: Date.now(), ...call,
      status: result.isError ? 'error' : 'ok',
    })
    if (exec.name === 'send_message' && !result.isError) {
      const sent = {
        id: id + ':message', kind: 'message', at: Date.now(), status: 'sent',
        peer: call.peer, peerPath: exec.arguments.agent, callId: exec.callId,
      }
      enqueue(bound, sent)
      trackDelivery(bound, result.value?.messageId, sent)
    }
  })

  ctx.tools.register({
    name: 'swarm_it', host: 'independent',
    description: 'Use the SWARM_IT ledger for this project. Supply a subcommand and its arguments as separate strings. Session identity comes from DSH.',
    parameters: {
      type: 'object', additionalProperties: false, required: ['args'],
      properties: { args: { type: 'array', items: { type: 'string' } } },
    },
    output: { schema: { type: 'string' }, render: (_, text) => [{ type: 'text', text }] },
    async execute(input, exec) {
      if (!Array.isArray(input?.args) || !input.args.length || !input.args.every(x => typeof x === 'string')
          || Object.keys(input).length !== 1) throw new Error('Expected {args: string[]}')
      const bound = bind(exec.agent)
      if (!bound) throw new Error('SWARM_IT requires an agent in the configured project')
      const { state, identity } = bound
      const command = operation(input.args)
      async function execute() {
        const request = { ...identity, args: input.args, allowTrials: config.allowTrials === true }
        if (command === 'contacts') {
          const members = await ctx.subagents.listDescendants(identity.rootId, exec.signal)
          request.contacts = Object.fromEntries(members
            .filter(m => m.mode === 'continuable' && m.path)
            .map(m => [m.id, m.path]))
          request.contacts[identity.rootId] = 'lead'
        }
        let reply
        try { reply = await bridge(config, 'tool', request, exec.signal) }
        catch (error) {
          // init may have committed before a lost response. Never treat the
          // previously inactive root as unbound until a fresh read-only probe.
          if (!state.active) state.active = undefined
          throw error
        }
        const result = typeof reply.result === 'string' ? reply.result : JSON.stringify(reply.result)
        if (reply.ok !== true) {
          if (!state.active && reply.active) state.active = undefined
          throw new Error(reply.error || result || 'SWARM_IT operation failed')
        }
        return { active: reply.active, result: result ?? '{}' }
      }
      const waited = await serialize(state, async () => {
        await probe(bound)
        await drain(state)
        // A blocked pulse must not hold up the very report it waits for.
        if (state.active && longOperation(input.args)) return
        const reply = await execute()
        const activated = !state.active && reply.active
        state.active = reply.active
        if (activated) {
          if (state.truncated) {
            ctx.logger.warn(`SWARM_IT pre-activation usage incomplete: only the latest ${coldUsageLimit} root records were retained.`)
          }
          for (const { event } of state.pending) {
            if (event.kind === 'start' || event.kind === 'tool_start') event.source = 'activation'
          }
          await drain(state)
        }
        return reply
      })
      return (waited ?? await execute()).result
    },
  })

  ctx.on('dispose', async () => {
    try { await Promise.all([...roots.values()].map(flush)) }
    finally { await bridge.close?.() }
  })
}
