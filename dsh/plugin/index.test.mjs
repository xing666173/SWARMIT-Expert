import { test } from 'node:test'
import assert from 'node:assert/strict'
import { register, usageOf } from './index.mjs'

function fixture({ active = false, allow = true, fail = false, allowTrials, onTool, onProbe } = {}) {
  const hooks = new Map()
  const seen = []
  const warnings = []
  let guard, tool
  const root = {
    id: 'session-xyz', options: { model: 'test' },
    session: { id: 'session-xyz', header: { cwd: process.cwd() } },
  }
  const agent = { id: 'abc', session: { id: 'abc', header: { origin: 'subagent' } } }
  const ctx = {
    logger: { warn: message => warnings.push(message) },
    on(event, callback) { hooks.set(event, callback) },
    agents: { get: id => [root, agent].find(item => item.id === id) },
    subagents: {
      rootOf: () => root,
      capacityOf: () => ({ limit: 6, running: 2 }),
      resolveName: async () => root.id,
      listDescendants: async () => [{ mode: 'continuable', path: 'worker', id: agent.id }],
    },
    tools: {
      register(def) { tool = def },
      guard(fn) { guard = fn },
    },
  }
  const config = { python: process.execPath, cwd: process.cwd(), bridge: process.execPath, capacity: 8, allowTrials }
  register(ctx, config, async (_, action, body) => {
    seen.push({ action, body: structuredClone(body) })
    if (fail) throw new Error('bridge failed')
    if (action === 'probe' && onProbe) active = onProbe()
    if (action === 'tool' && onTool) {
      const reply = await onTool(body)
      active = reply.active
      return reply
    }
    if (action === 'tool') active = true
    return { active, allow, ok: true, result: 'done', reason: 'not ready' }
  })
  const emit = (name, ...args) => hooks.get(name)(...args)
  const exec = (name, args = {}, caller = root) => ({ name, arguments: args, agent: caller, callId: 'call-42' })
  const prepare = (x, kind = 'allow') => emit('tools/pre-execute', x, async () => ({ kind }))
  const flush = () => emit('session/flush', root.session)
  const events = () => seen.flatMap(x => x.body.events ?? [])
  return { seen, root, agent, tool, guard, exec, emit, prepare, events, flush, warnings }
}

function assistantUsage(f, seq, session = f.root.session) {
  f.emit('session/event', session, {
    type: 'assistant/message', seq, time: 1000 + seq,
    data: {
      message: { content: 'private model reply' },
      usage: { inputTokens: seq, cacheReadTokens: 10, cacheWriteTokens: 2, outputTokens: 3 },
    },
  })
}

async function runTool(f, args) {
  const exec = f.exec('swarm_it', { args })
  await f.prepare(exec)
  await f.tool.execute(exec.arguments, exec)
  f.emit('tools/result', exec, { isError: false })
  await f.flush()
}

test('all six root calls before init count once, including calls before the first probe', async () => {
  const f = fixture({
    onTool: packet => ({ active: packet.args.includes('init'), ok: true, result: 'done' }),
  })
  f.emit('session/event', f.root.session, { type: 'turn/start', seq: 1, time: 1001, data: { turn: 1 } })
  assistantUsage(f, 2)
  assistantUsage(f, 3, f.agent.session)
  await runTool(f, ['doctor'])
  assistantUsage(f, 4)
  await runTool(f, ['identify'])
  assistantUsage(f, 5)
  await f.prepare(f.exec('read'))
  assistantUsage(f, 6)
  assistantUsage(f, 6)
  await runTool(f, ['validate', 'plan.json'])
  assistantUsage(f, 7, f.agent.session)
  assistantUsage(f, 8)
  assistantUsage(f, 9)
  await f.flush()
  assert.deepEqual(f.events(), [])
  await runTool(f, ['--run', 'example', 'init', 'plan.json', '--capacity', '4'])
  assistantUsage(f, 10)
  await f.flush()
  await f.flush()
  const usage = f.events().filter(e => e.kind === 'usage')
  assert.deepEqual(usage.map(e => e.id), [2, 4, 5, 6, 8, 9, 10].map(seq => f.root.id + ':' + seq))
  assert.deepEqual(usage[0].usage, { input: 14, cached: 10, output: 3 })
  assert.equal(f.events().filter(e => e.kind === 'tool_start').length, 1)
  assert.equal(f.warnings.length, 0)
  assert.ok(!JSON.stringify(f.seen).includes('private model reply'))
})

test('an earlier unbound turn is excluded from intake, including when the root was already probed', async () => {
  for (const probeFirst of [false, true]) {
    const f = fixture()
    f.emit('session/event', f.root.session, { type: 'turn/start', seq: 1, time: 1, data: { turn: 1 } })
    assistantUsage(f, 2)
    if (probeFirst) await f.prepare(f.exec('pwsh'))
    f.emit('session/event', f.root.session, { type: 'turn/end', seq: 3, time: 3, data: { reason: { kind: 'completed' } } })
    f.emit('session/event', f.root.session, { type: 'turn/start', seq: 4, time: 4, data: { turn: 2 } })
    assistantUsage(f, 5)
    assistantUsage(f, 6)
    await runTool(f, ['intake', '--goal', 'example'])
    assert.deepEqual(f.events().filter(e => e.kind === 'usage').map(e => e.usage.input), [17, 18])
    assert.equal(f.events()[0].id, f.root.id + ':4')
  }
})

test('bounded cold usage survives busy tool traffic, reports truncation and flushes in batches', async () => {
  const f = fixture()
  f.emit('session/event', f.root.session, { type: 'turn/start', seq: 1, time: 1, data: { turn: 1 } })
  for (let seq = 2; seq <= 261; seq++) {
    assistantUsage(f, seq)
    if (seq < 120) await f.prepare(f.exec('read'))
    if (seq === 150) await f.prepare(f.exec('pwsh'))
  }
  assert.equal(f.warnings.length, 0)
  await runTool(f, ['init', 'plan.json'])
  const usage = f.events().filter(e => e.kind === 'usage')
  assert.deepEqual(usage.map(e => e.id), Array.from({ length: 256 }, (_, i) => f.root.id + ':' + (i + 6)))
  assert.equal(f.events()[0].kind, 'start')
  assert.equal(f.warnings.length, 1)
  assert.match(f.warnings[0], /incomplete.*256/)
  assert.ok(f.seen.filter(x => x.action === 'event').every(x => x.body.events.length <= 64))
})

test('cold root stays dormant until tool activation, then flushes ordered receipts', async () => {
  const f = fixture()
  f.emit('session/event', f.root.session, { type: 'turn/start', seq: 7, time: 123, data: {} })
  await f.flush()
  assert.equal(f.seen.length, 0)
  const start = f.exec('swarm_it', { args: ['init', '计划.json'] })
  await f.prepare(start)
  assert.equal(await f.tool.execute(start.arguments, start), 'done')
  f.emit('tools/result', start, { isError: false, content: [{ text: 'private' }] })
  await f.flush()
  const { body } = f.seen.find(x => x.action === 'tool')
  assert.equal(body.capacity, 6)
  assert.equal(body.sessionId, f.root.id)
  assert.equal(body.allowTrials, false)
  assert.deepEqual(f.events().map(e => e.kind), ['start', 'tool_start', 'tool_end'])
  assert.equal(f.events()[0].id, 'session-xyz:7')
  assert.equal(f.events()[0].source, 'activation')
  assert.ok(!JSON.stringify(f.events()).includes('private'))
})

test('host denials survive and unchecked or failed dispatch is denied', async () => {
  for (const name of ['subagent', 'subagent_fork', 'pwsh', 'bash', 'send_message']) {
    const f = fixture({ active: true, allow: false })
    const x = f.exec(name)
    assert.ok(f.guard(x))
    assert.equal((await f.prepare(x, 'deny')).kind, 'deny')
    assert.equal(f.seen.length, 0)
    assert.equal((await f.prepare(x)).kind, 'deny')
    assert.ok(f.guard(x))
    assert.equal(f.events()[0].tool, name)
    const broken = fixture({ fail: true })
    assert.equal((await broken.prepare(broken.exec(name))).kind, 'deny')
  }
  const f = fixture({ active: true })
  const x = f.exec('subagent')
  assert.equal((await f.prepare(x, 'ask')).kind, 'ask')
  assert.equal(f.guard(x), undefined)
  const cold = fixture()
  assert.equal((await cold.prepare(cold.exec('subagent'))).kind, 'allow')
  assert.deepEqual(cold.seen.map(x => x.action), ['probe'])
})

test('child identity comes from DSH, contacts and peer checks are scoped', async () => {
  const f = fixture({ active: true })
  const info = { id: f.agent.id, parentSessionId: f.root.id, local: true, runId: 'a1' }
  f.emit('subagent/start', info)
  const read = f.exec('swarm_it', { args: ['contacts'] }, f.agent)
  await f.tool.execute(read.arguments, read)
  const body = f.seen.find(x => x.action === 'tool').body
  assert.equal(body.agentId, f.agent.id)
  assert.equal(body.rootId, f.root.id)
  assert.equal(body.contacts.abc, 'worker')
  const msg = f.exec('send_message', { agent: 'lead', message: 'private text' }, f.agent)
  await f.prepare(msg)
  f.emit('session/event', f.agent.session, {
    type: 'user/message', seq: 7, time: 233,
    data: { id: 'assignment', source: { kind: 'agent-message', senderSessionId: f.root.id } },
  })
  f.emit('tools/result', msg, { isError: false, value: { messageId: 'mail-1' } })
  f.emit('session/event', f.root.session, {
    type: 'user/message', seq: 8, time: 234,
    data: { id: 'mail-1', source: { kind: 'agent-message', senderSessionId: f.agent.id } },
  })
  f.emit('subagent/end', { ...info, stopReason: 'completed' })
  await f.flush()
  assert.deepEqual(f.events().filter(e => e.kind === 'message').map(e => [e.status, e.peer]),
    [['sent', f.root.id], ['received', f.agent.id]])
  assert.deepEqual(f.events().map(e => e.kind), ['start', 'tool_start', 'tool_end', 'message', 'message', 'stop'])
  assert.ok(!JSON.stringify(f.seen).includes('private text'))
})

test('resume probes the existing root and captures compaction, usage and interruption', async () => {
  const f = fixture({ active: true })
  const events = [['request/header', { reason: 'resume' }], ['compaction/start', {}],
    ['compaction/end', {}], ['assistant/message', { usage: { outputTokens: 42 } }],
    ['turn/end', { reason: { kind: 'aborted' } }]]
  for (const [seq, [type, data]] of events.entries()) {
    f.emit('session/event', f.root.session, { type, seq, data, time: 33 })
  }
  await f.flush()
  assert.equal(f.seen[0].action, 'probe')
  assert.deepEqual(f.events().map(e => e.kind), ['restore', 'compact_start', 'compact_end', 'usage', 'interrupt'])
  assert.deepEqual(f.events()[3].usage, { output: 42 })
  const enter = async () => ({ kind: 'enter', messages: [] })
  const step = await f.emit('agent/pre-step', { agent: f.root }, enter)
  assert.equal(step.messages.length, 1)
  assert.equal(step.messages[0].source.kind, 'swarm-it-recovery')
  assert.equal((await f.emit('agent/pre-step', { agent: f.root }, enter)).messages.length, 0)
  assert.deepEqual(usageOf({ inputTokens: 2, cacheReadTokens: 4, cacheWriteTokens: 6, outputTokens: 7, reasoningTokens: 3 }),
    { input: 12, cached: 4, output: 7 })
})

test('rejects identity overrides, malformed argv and invalid tool invocations', async () => {
  const f = fixture({ allowTrials: true })
  for (const args of [{ args: ['init'], agentId: 'other' }, { args: [12] }, { args: [] }]) {
    await assert.rejects(f.tool.execute(args, f.exec('swarm_it')), /Expected/)
  }
  await assert.rejects(f.tool.execute({ args: ['identify'] }, {}), /agent/)
  await f.tool.execute({ args: ['trial'] }, f.exec('swarm_it'))
  assert.equal(f.seen.find(x => x.action === 'tool').body.allowTrials, true)
})

test('blocked pulse or trial does not starve a child report', { timeout: 3000 }, async () => {
  for (const args of [['--run', 'r', '--brief', 'pulse', '--wait', '30'], ['trial']]) {
    let release, start
    const ready = new Promise(resolve => { start = resolve })
    const done = new Promise(resolve => { release = resolve })
    const f = fixture({
      active: true,
      async onTool(packet) {
        if (packet.args[0] === 'report') release()
        else { start(); await done }
        return { active: true, ok: true, result: 'done' }
      },
    })
    const pending = f.tool.execute({ args }, f.exec('swarm_it'))
    await ready
    const report = f.tool.execute({ args: ['report'] }, f.exec('swarm_it', {}, f.agent))
    assert.deepEqual(await Promise.all([pending, report]), ['done', 'done'])
  }
})

test('failed preflight reports actionable issues and unrelated history stays out', async () => {
  const f = fixture({
    active: true,
    onTool: () => ({ active: true, ok: false, result: { issues: ['missing evidence'] } }),
  })
  await assert.rejects(f.tool.execute({ args: ['preflight'] }, f.exec('swarm_it')), /missing evidence/)
  const g = fixture()
  await g.prepare(g.exec('read'))
  const init = g.exec('swarm_it', { args: ['init'] })
  await g.prepare(init)
  await g.tool.execute(init.arguments, init)
  assert.deepEqual(g.events().map(e => e.tool), ['swarm_it'])
})

test('restoring an active root sends one notice before its first model request', async () => {
  const f = fixture({ active: true })
  const enter = async () => ({ kind: 'enter', messages: [] })
  f.emit('session/event', f.root.session, { type: 'turn/start', seq: 12, time: 42, data: { turn: 2 } })
  const step = await f.emit('agent/pre-step', { agent: f.root }, enter)
  assert.equal(step.messages.length, 1)
  f.emit('session/event', f.root.session, { type: 'request/header', seq: 13, time: 43, data: { reason: 'resume' } })
  await f.flush()
  assert.equal((await f.emit('agent/pre-step', { agent: f.root }, enter)).messages.length, 0)
})

test('a dispatch in the same cold batch as init cannot pass as unrelated traffic', async () => {
  const f = fixture()
  f.emit('session/event', f.root.session, {
    type: 'tool/call', data: { name: 'swarm_it', callId: 'one', arguments: '{"args":["--run","r","init"]}' },
  })
  const x = f.exec('subagent')
  assert.equal((await f.prepare(x)).kind, 'deny')
  f.emit('session/event', f.root.session, {
    type: 'tool/result', data: { message: { toolCallId: 'one', isError: true } },
  })
  assert.equal((await f.prepare(f.exec('subagent'))).kind, 'allow')
})

test('a lost init response forces a read-only recheck before dispatch', async () => {
  let committed = false
  const f = fixture({
    allow: false,
    onProbe: () => committed,
    onTool() { committed = true; throw new Error('broken pipe') },
  })
  const init = f.exec('swarm_it', { args: ['init'] })
  await assert.rejects(f.tool.execute(init.arguments, init), /broken pipe/)
  assert.equal((await f.prepare(f.exec('subagent'))).kind, 'deny')
  assert.deepEqual(f.seen.map(x => x.action), ['probe', 'tool', 'probe', 'event'])
})
