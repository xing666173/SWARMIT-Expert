// Standalone DSH observer for an isolated headless A/B run. See measure.md.
import { createHash } from 'node:crypto'
import { closeSync, openSync, realpathSync, writeFileSync } from 'node:fs'
import { basename, dirname, isAbsolute, join, relative, sep } from 'node:path'

const digest = value => typeof value === 'string' && value
  ? createHash('sha256').update(value).digest('hex') : null
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : null
const stop = value => ['completed', 'error', 'aborted', 'interrupted', 'cancelled', 'stopped',
  'max_steps', 'shutdown', 'failed'].includes(value) ? value : 'other'

// DSH's pi adapter splits cache hits and writes out of inputTokens and
// omits zero cache counts. Missing measurements must not look like free work.
export function usageOf(raw) {
  if (!raw || typeof raw !== 'object') return null
  const input = count(raw.inputTokens)
  const output = count(raw.outputTokens)
  const total = count(raw.totalTokens)
  const read = count(raw.cacheReadTokens)
  const write = count(raw.cacheWriteTokens)
  const balanced = input !== null && output !== null &&
    total === input + output + (read ?? 0) + (write ?? 0)
  const cached = read ?? (balanced ? 0 : null)
  const cache_write = write ?? (balanced ? 0 : null)
  const uncached = input === null || cache_write === null ? null : input + cache_write
  return {
    input: uncached === null || cached === null ? null : uncached + cached,
    uncached, cached, cache_write, output, total, input_tokens: input,
  }
}

function openOutput(output) {
  if (typeof output !== 'string' || !isAbsolute(output) || !output.endsWith('.jsonl')) {
    throw new Error('measure requires an absolute config.output ending in .jsonl')
  }
  const directory = realpathSync(dirname(output))
  const rel = relative(realpathSync(process.cwd()), directory)
  if (!(isAbsolute(rel) || rel === '..' || rel.startsWith('..' + sep))) {
    throw new Error('Store measurements outside the task workspace')
  }
  // Opening a fresh file also rejects links and prevents appending to a previous trial.
  return openSync(join(directory, basename(output)), 'wx', 0o600)
}

export function apply(ctx, config) {
  const fd = openOutput(config?.output)
  const parents = new Map()
  const sessions = new Map()
  const active = new Map()
  const calls = new Set()
  const seen = new Map()
  const totals = {
    assistant_messages: 0, unknown_usage: 0, send_calls: 0, send_ok: 0, send_errors: 0,
    agent_inbox: 0, settlements: 0, activations: 0, terminations: 0, peak_active: 0,
  }
  let started, ended, failed = false
  const elapsed = (a, b) => a != null && b >= a ? b - a : null
  const write = (type, time, fields) => {
    if (failed) return
    try {
      writeFileSync(fd, JSON.stringify({ type, at: new Date(time).toISOString(), ...fields }) + '\n')
    } catch {
      failed = true
      console.error('DSH measurement incomplete: output write failed')
    }
  }

  function identity(id) {
    let root = id
    const visited = new Set()
    while (parents.has(root) && !visited.has(root)) {
      visited.add(root)
      root = parents.get(root)
    }
    if (!sessions.has(id)) sessions.set(id, digest(id))
    return { root: digest(root), agent: sessions.get(id), parent: digest(parents.get(id)) }
  }
  function lifecycle(type, info) {
    const time = Date.now()
    parents.set(info.id, info.parentSessionId)
    const row = { ...identity(info.id), activation: digest(info.runId), local: info.local === true }
    if (type === 'subagent/start') {
      active.set(info.runId, time)
      totals.activations++
      totals.peak_active = Math.max(totals.peak_active, active.size)
    } else {
      row.elapsed_ms = elapsed(active.get(info.runId), time)
      row.status = stop(info.stopReason)
      active.delete(info.runId)
      totals.terminations++
    }
    write(type, time, row)
  }
  for (const type of ['subagent/start', 'subagent/end']) {
    ctx.on(type, info => lifecycle(type, info))
  }

  const turnStarts = new Map()
  ctx.on('session/event', (session, event) => {
    const { type, seq, data, time } = event
    const id = session.id
    if (seq < session.firstLiveSeq || seq < session.inheritedEventCount || seq <= (seen.get(id) ?? -1)) return
    seen.set(id, seq)
    if (session.header?.origin === 'subagent') parents.set(id, session.header.parentSession)
    if (type === 'tool/call' && data.name !== 'send_message') return
    if (type === 'user/message' && !['agent-message', 'subagent-settled'].includes(data.source?.kind)) return
    if (!['turn/start', 'turn/end', 'assistant/message', 'user/message', 'tool/call', 'tool/result'].includes(type)) return
    const row = { ...identity(id), seq }
    switch (type) {
      case 'turn/start':
        turnStarts.set(id, time)
        if (row.root === row.agent) { started ??= time; ended = undefined }
        break
      case 'turn/end':
        row.status = stop(data.reason?.kind)
        row.elapsed_ms = elapsed(turnStarts.get(id), time)
        turnStarts.delete(id)
        if (row.root === row.agent) ended = time
        break
      case 'assistant/message':
        row.usage = usageOf(data.usage)
        totals.assistant_messages++
        if (row.usage?.total == null) totals.unknown_usage++
        break
      case 'tool/call':
        row.call = digest(data.callId)
        calls.add(row.agent + row.call)
        totals.send_calls++
        return write('send_message/call', time, row)
      case 'tool/result':
        row.call = digest(data.message?.toolCallId)
        if (!calls.delete(row.agent + row.call)) return
        row.ok = data.message.isError === false
        if (row.ok) totals.send_ok++
        else totals.send_errors++
        return write('send_message/result', time, row)
      case 'user/message':
        row.sender = digest(data.source.senderSessionId)
        // DSH uses agent-message for the initial subagent assignment too.
        // Never count these inbox receipts as send_message invocations.
        if (data.source.kind === 'agent-message') totals.agent_inbox++
        else totals.settlements++
        return write(data.source.kind, time, row)
    }
    write(type, time, row)
    // The headless launcher may exit without calling Cordis disposal.
    if (type === 'turn/end' && row.agent === row.root) {
      write('summary', time, {
        ...totals, elapsed_ms: elapsed(started, ended),
        distinct_children: parents.size, unresolved_sends: calls.size,
        open_activations: active.size, open_turns: turnStarts.size,
      })
    }
  })
  ctx.on('dispose', () => closeSync(fd))
}
