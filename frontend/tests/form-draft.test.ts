// P0-C3 — unsaved form data must survive a session expiry.
// Real DOM, real sessionStorage; only the page is synthetic.
import { describe, it, expect, beforeEach } from 'vitest'
import {
  DRAFT_PREFIX,
  captureFormDrafts,
  clearDraft,
  loadDraft,
  restoreDraft,
  safeReturnTo,
  saveDraft,
  SESSION_EXPIRED_EVENT,
  DEFAULT_AFTER_LOGIN,
} from '@/lib/form-draft'

function mount(html: string): void {
  document.body.innerHTML = html
}

describe('captureFormDrafts', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    window.sessionStorage.clear()
  })

  it('snapshots text, textarea and select values by id or name', () => {
    mount(`
      <input id="full_name" value="Ирина Соколова" />
      <input name="phone" value="+7 916 220-14-07" />
      <textarea id="notes">важный текст</textarea>
      <select id="status"><option value="ACTIVE" selected>ACTIVE</option></select>
    `)
    const drafts = captureFormDrafts(document)
    expect(drafts).toEqual([
      { key: '#full_name', value: 'Ирина Соколова' },
      { key: '[name="phone"]', value: '+7 916 220-14-07' },
      { key: '#notes', value: 'важный текст' },
      { key: '#status', value: 'ACTIVE' },
    ])
  })

  it('never captures passwords, files, hidden or disabled fields', () => {
    mount(`
      <input id="password" type="password" value="secret" />
      <input id="file" type="file" />
      <input id="csrf" type="hidden" value="h" />
      <input id="locked" value="x" disabled />
      <input id="ro" value="y" readonly />
      <input id="email" value="a@b.c" />
    `)
    expect(captureFormDrafts(document)).toEqual([{ key: '#email', value: 'a@b.c' }])
  })

  it('keeps checked checkboxes and skips empty values', () => {
    mount(`
      <input id="agree" type="checkbox" value="yes" checked />
      <input id="other" type="checkbox" value="no" />
      <input id="blank" value="" />
    `)
    expect(captureFormDrafts(document)).toEqual([{ key: '#agree', value: 'yes' }])
  })
})

describe('draft storage', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    window.sessionStorage.clear()
  })

  it('stores per path and reads back', () => {
    saveDraft('/clients', [{ key: '#full_name', value: 'Анна' }])
    saveDraft('/deals', [{ key: '#title', value: 'Сделка' }])
    expect(loadDraft('/clients')).toEqual([{ key: '#full_name', value: 'Анна' }])
    expect(loadDraft('/deals')).toEqual([{ key: '#title', value: 'Сделка' }])
    expect(window.sessionStorage.getItem(DRAFT_PREFIX + '/clients')).toContain('Анна')
  })

  it('does not write an empty draft', () => {
    saveDraft('/clients', [])
    expect(loadDraft('/clients')).toEqual([])
  })

  it('survives malformed storage', () => {
    window.sessionStorage.setItem(DRAFT_PREFIX + '/clients', '{not json')
    expect(loadDraft('/clients')).toEqual([])
  })

  it('clears a draft', () => {
    saveDraft('/clients', [{ key: '#a', value: '1' }])
    clearDraft('/clients')
    expect(loadDraft('/clients')).toEqual([])
  })
})

describe('restoreDraft', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    window.sessionStorage.clear()
  })

  it('refills the fields and drops the snapshot once applied', () => {
    mount('<input id="full_name" /><textarea id="notes"></textarea>')
    saveDraft('/clients', [
      { key: '#full_name', value: 'Ирина Соколова' },
      { key: '#notes', value: 'перезвонить' },
    ])
    const filled = restoreDraft('/clients', document)
    expect(filled).toBe(2)
    expect((document.querySelector('#full_name') as HTMLInputElement).value).toBe(
      'Ирина Соколова'
    )
    expect((document.querySelector('#notes') as HTMLTextAreaElement).value).toBe(
      'перезвонить'
    )
    expect(loadDraft('/clients')).toEqual([])
  })

  it('keeps the snapshot when the screen has not rendered its fields yet', () => {
    mount('<div>загрузка</div>')
    saveDraft('/clients', [{ key: '#full_name', value: 'Анна' }])
    expect(restoreDraft('/clients', document)).toBe(0)
    expect(loadDraft('/clients')).toHaveLength(1)
  })

  it('does nothing without a snapshot', () => {
    mount('<input id="full_name" />')
    expect(restoreDraft('/clients', document)).toBe(0)
  })
})

describe('safeReturnTo', () => {
  it('accepts app paths', () => {
    expect(safeReturnTo('/clients')).toBe('/clients')
    expect(safeReturnTo('/deals?id=1')).toBe('/deals?id=1')
  })

  it('falls back for external, protocol-relative, empty and login paths', () => {
    for (const bad of [
      'https://evil.example/clients',
      '//evil.example',
      '',
      null,
      undefined,
      '/login',
      '/login?expired=1',
      '/login/reset',
    ]) {
      expect(safeReturnTo(bad as string | null | undefined)).toBe(DEFAULT_AFTER_LOGIN)
    }
  })
})

describe('session expiry contract', () => {
  beforeEach(() => {
    document.body.innerHTML = ''
    window.sessionStorage.clear()
  })

  it('names one event the app listens to', () => {
    expect(SESSION_EXPIRED_EVENT).toBe('auth:expired')
  })
})
