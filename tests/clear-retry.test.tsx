import { expect, mock, test } from 'claude-code/testing'

const before = '9448fcda-0000-4000-8000-000000000001'
const after = '9448fcda-0000-4000-8000-000000000002'
const file = `/work/agent-team-evidence/status/shop--${before}.json`
const folder = { isOn: true, source: 'folder' }

// A /clear resets host state, not the plugin store. The first *poll* must
// leave the next poll able to recover, with no prompt or command in between.
for (const fault of ['read', 'write'] as const) {
  test(`/clear: polling recovers after a transient store ${fault} failure`, { options: { teamFolders: '/' } }, async ($, on) => {
    const now = Date.parse('2026-12-17T00:00:00Z')
    const clock = mock.clock(on, { now })
    let id = before
    const atoms = new Map<string, { value: unknown; version: number }>()
    const store = new Map<string, unknown>()
    let unavailable = false
    let failures = 0
    let writes = 0
    on('state.get', (_, e) => ({ value: atoms.get(e.key) ?? { value: undefined, version: 0 } }))
    on('state.set', (_, e) => {
      const version = atoms.get(e.key)?.version ?? 0
      if (e.ifVersion !== undefined && e.ifVersion !== version) return { value: { isSet: false, version } }
      atoms.set(e.key, { value: e.value, version: version + 1 })
      return { value: { isSet: true, version: version + 1 } }
    })
    on('store.keys', () => ({ value: [...store.keys()] }))
    on('store.get', (_, e) => {
      if (unavailable && fault === 'read' && e.key === `session:${before}`) {
        failures++
        throw new Error('temporary read failure')
      }
      return { value: store.get(e.key) }
    })
    on('store.set', (_, e) => {
      if (e.key === `session:${after}`) {
        if (unavailable && fault === 'write') {
          failures++
          throw new Error('temporary write failure')
        }
        writes++
      }
      store.set(e.key, e.value)
      return { value: undefined }
    })
    on('command.register', (_, e) => ({ value: { command: e.name } }))
    on('ui.open', () => ({ value: { isPlaced: true } }))
    on('env.get', () => ({ value: '/work' }))
    on('session.id', () => ({ value: id }))
    on('session.start', (_, e) => ({ cwd: e.cwd }))
    let announcements = 0
    on('session.append', (_, e, next) => {
      announcements++
      return next(e)
    })
    const decision = { id: 'layout', kind: 'Ürün kararı', text: 'Görünüm?', options: ['Liste', 'Kart'] }
    const body = JSON.stringify({ v: 1, decisions: [decision] })
    let mtime = now
    on('fs.exists', (_, e) => ({ value: e.path === file }))
    on('fs.stat', () => ({ value: { kind: 'file', size: body.length, mtimeMs: mtime, isLink: false } }))
    on('fs.read', () => ({ value: body }))
    on('fs.list', () => ({ value: [] }))
    const submitted: string[] = []
    let context = ''
    on('prompt.submit', (_, e) => {
      submitted.push(e.text)
      context = (e.context ?? []).join('\n')
      return { text: e.text }
    })

    await $.session.start({ cwd: '/work/shop', surface: 'desktop', isInteractive: true })
    expect(store.get(`session:${before}`)).toMatchObject({ file, mode: folder, announced: file })
    id = after
    atoms.clear()
    unavailable = true
    await clock.advance(500)
    expect(failures).toBe(1)
    expect(store.has(`session:${after}`)).toBe(false)
    expect(atoms.has('mode')).toBe(false)

    unavailable = false
    await clock.advance(500)
    expect(store.get(`session:${after}`)).toMatchObject({ file, owner: before, mode: folder, announced: file })
    expect(atoms.get('status')?.value).toMatchObject({ value: { file, mtime, error: null } })

    // Same id, newer file: ordinary polling must refresh without replaying
    // the carry, answering a pending decision, or resubmitting a prompt.
    mtime = now + 1500
    await clock.advance(500)
    expect(atoms.get('status')?.value).toMatchObject({ value: { file, mtime, data: { decisions: [decision] } } })
    expect(atoms.get('outbox')?.value).toMatchObject({ value: { queue: [], sent: [], said: [] } })
    expect(submitted).toEqual([])
    await $.prompt.submit({ wait: false, origin: { kind: 'composer' }, text: 'merhaba' })
    expect(context).toContain(`${file} `)
    expect(submitted).toEqual(['merhaba'])
    expect(announcements).toBe(1)
    expect(writes).toBe(1)
  })
}
