import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, writeFileSync, rmdirSync, unlinkSync, existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { streamBridge } from './index.mjs'

const python = process.env.SWARM_IT_TEST_PYTHON
test('stdio isolates roots, reuses processes, and never replays broken writes', {
  skip: !python && 'Set SWARM_IT_TEST_PYTHON to an absolute Python 3.11+ executable path.',
  timeout: 90000,
}, async () => {
  const cwd = mkdtempSync(resolve('.swarm-pipe-test-'))
  const config = { cwd, python, bridge: join(cwd, 'bridge.py') }
  const log = join(cwd, 'events.txt')
  const call = streamBridge()
  try {
    writeFileSync(config.bridge, `import json,sys,os
def answer(action, packet):
    with open('events.txt', 'a', encoding='utf8') as f:
        print(packet['rootId'], action, file=f)
    if action=='break':
        print('invalid JSON',flush=True)
    else:
        print(json.dumps(dict(active=True, ok=True, pid=os.getpid(), user=packet['agentId'])),flush=True)
if sys.argv[-1]=='stream':
    for line in sys.stdin:
        data=json.loads(line)
        answer(data['action'], data['packet'])
else:
    answer(sys.argv[-1],json.load(sys.stdin))
`)
    const packet = { rootId: 'root-a', agentId: 'root-a' }
    const first = await call(config, 'probe', packet)
    const second = await call(config, 'event', { ...packet, agentId: 'child-a' })
    assert.equal(first.pid, second.pid)
    assert.equal(second.user, 'child-a')
    const other = await call(config, 'probe', { rootId: 'root-b', agentId: 'root-b' })
    assert.notEqual(other.pid, first.pid)
    const long = await call(config, 'tool', { ...packet, args: ['pulse', '--wait', '1'] })
    assert.notEqual(long.pid, first.pid)
    await assert.rejects(call(config, 'break', packet), /bridge unavailable/)
    await call(config, 'probe', packet)
    assert.equal(readFileSync(log, 'utf8').match(/root-a break/g)?.length, 1)
    await assert.rejects(call(config, 'event', { ...packet, value: 'x'.repeat(1 << 20) }), /1 MiB/)
  } finally {
    await call.close()
    for (const file of [config.bridge, log]) if (existsSync(file)) unlinkSync(file)
    rmdirSync(cwd)
  }
})
