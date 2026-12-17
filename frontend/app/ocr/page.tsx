'use client'
// OCR-песочница: распознавание документа без привязки к организации.
//
// Страница нужна, чтобы проверить распознавание «на лету»: выбрать файл,
// задать язык и DPI, включить LLM-разбор, подправить промт и увидеть результат
// (текст, метрики, JSON) до того, как документ попадёт в карточку организации.
// Готовый результат можно выгрузить в txt/json/md либо сохранить в документы
// организации повторной загрузкой того же файла штатным эндпоинтом.
//
// Все запросы идут через authFetch/api (Bearer + X-Organization-ID): голый fetch
// получает 403 и выглядит как неработающая кнопка.

import { useEffect, useState, type ChangeEvent } from 'react'
import { useRouter } from 'next/navigation'
import { toast } from 'sonner'
import { Sidebar } from '@/components/layout/sidebar'
import { api, authFetch } from '@/lib/api-client'
import { uploadDocument } from '@/lib/api'
import { label, money, num, pct } from '@/lib/i18n'
import {
  DOCUMENT_TYPE,
  OBLIGATION_TYPE,
  PARTY_ROLE,
  TAX_KIND,
  TAX_PAYER,
} from '@/lib/i18n/codes'

// ── Контракт API ──────────────────────────────────────────────────────────────
const OCR_LAB = '/api/v1/ocr/lab'
const OCR_LAB_PROMPT = '/api/v1/ocr/lab/prompt'

const ALLOWED_EXT = ['PDF', 'JPG', 'JPEG', 'PNG', 'DOCX', 'XLSX', 'TXT']
const ACCEPT = '.pdf,.jpg,.jpeg,.png,.webp,.doc,.docx,.xls,.xlsx,.txt,.csv,.md,.log'
const TEMPLATE_KEY = 'realtor-ocr-templates'

type OcrLanguage = 'rus+eng' | 'rus' | 'eng'

type OcrLabResult = {
  token?: string
  filename?: string
  text: string
  pages?: number | null
  ocr_confidence?: number | null
  ocr_ms?: number | null
  analysis?: unknown
  llm_ms?: number | null
  model?: string | null
  warnings?: string[]
}

type AnalysisLike = {
  title?: string
  document_type?: string
  date?: string
  number?: string
  place?: string
  persons?: any[]
  organizations?: any[]
  properties?: any[]
  amounts?: any[]
  obligations?: any[]
  tax_notes?: any[]
  key_dates?: Record<string, unknown>
  warnings?: string[]
} & Record<string, any>

type OcrTemplate = {
  id: string
  name: string
  languages: OcrLanguage
  dpi: number
  use_llm: boolean
  prompt: string
}

// ── Вспомогательные функции ───────────────────────────────────────────────────

function uid(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
}

function readTemplates(): OcrTemplate[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(TEMPLATE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? (parsed as OcrTemplate[]) : []
  } catch {
    return []
  }
}

function writeTemplates(list: OcrTemplate[]): void {
  try {
    window.localStorage.setItem(TEMPLATE_KEY, JSON.stringify(list))
  } catch {
    // Квота localStorage исчерпана — шаблон просто не сохранится.
  }
}

function langLabel(value: string): string {
  switch (value) {
    case 'rus':
      return 'Русский'
    case 'eng':
      return 'Английский'
    case 'rus+eng':
      return 'Русский + английский'
    default:
      return value
  }
}

function amountKindLabel(kind?: string): string {
  switch (kind) {
    case 'price':
      return 'Цена договора'
    case 'total':
      return 'Итого по договору'
    case 'deposit':
      return 'Задаток (аванс)'
    case 'advance':
      return 'Аванс'
    case 'remainder':
      return 'Остаток к оплате'
    case 'rent':
      return 'Арендная плата'
    case 'penalty':
      return 'Неустойка (штраф)'
    default:
      return kind || 'Сумма'
  }
}

function normalizeAnalysis(raw: unknown): AnalysisLike | null {
  if (!raw) return null
  if (typeof raw === 'string') {
    try {
      return JSON.parse(raw) as AnalysisLike
    } catch {
      return null
    }
  }
  if (typeof raw === 'object') return raw as AnalysisLike
  return null
}

function orDash(value: unknown): string {
  const s = value === null || value === undefined ? '' : String(value).trim()
  return s || '—'
}

function baseName(name?: string | null): string {
  const cleaned = (name || 'ocr-result').replace(/\.[^.]+$/, '').trim()
  return cleaned || 'ocr-result'
}

function msText(value?: number | null): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—'
  return `${num(value)} мс`
}

async function errorDetail(res: Response): Promise<string> {
  const raw = await res.text()
  try {
    const parsed = JSON.parse(raw)
    const detail = parsed?.detail
    if (typeof detail === 'string' && detail) return detail
    if (detail && typeof detail?.message === 'string') return detail.message
    if (typeof parsed?.error?.message === 'string') return parsed.error.message
  } catch {
    // Тело ошибки не JSON — покажем как есть.
  }
  return raw || `Ошибка сервера: ${res.status}`
}

function triggerDownload(filename: string, content: string, mime: string): void {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

function buildMeta(result: OcrLabResult, languages: OcrLanguage, dpi: number, useLlm: boolean) {
  return {
    filename: result.filename ?? null,
    token: result.token ?? null,
    pages: result.pages ?? null,
    ocr_confidence: result.ocr_confidence ?? null,
    ocr_ms: result.ocr_ms ?? null,
    llm_ms: result.llm_ms ?? null,
    model: result.model ?? null,
    languages,
    dpi,
    use_llm: useLlm,
    created_at: new Date().toISOString(),
  }
}

function buildMarkdown(result: OcrLabResult): string {
  const a = normalizeAnalysis(result.analysis) || ({} as AnalysisLike)
  const lines: string[] = []

  lines.push(`# ${orDash(a.title || result.filename)}`)
  lines.push('')
  lines.push(`- Тип документа: ${a.document_type ? label(DOCUMENT_TYPE, a.document_type) : '—'}`)
  lines.push(`- Дата: ${orDash(a.date)}`)
  lines.push(`- Номер: ${orDash(a.number)}`)
  if (a.place) lines.push(`- Место: ${orDash(a.place)}`)
  lines.push(`- Страниц: ${orDash(result.pages)}`)
  lines.push(`- Уверенность OCR: ${result.ocr_confidence != null ? pct(result.ocr_confidence) : '—'}`)

  const persons: any[] = Array.isArray(a.persons) ? a.persons : []
  const orgs: any[] = Array.isArray(a.organizations) ? a.organizations : []
  if (persons.length > 0 || orgs.length > 0) {
    lines.push('')
    lines.push('## Контрагенты')
    for (const p of persons) {
      const role = p?.role ? label(PARTY_ROLE, p.role) : 'Физическое лицо'
      const ident = p?.inn ? `, ИНН ${p.inn}` : ''
      lines.push(`- ${role}: ${orDash(p?.full_name || p?.name)}${ident}`)
    }
    for (const o of orgs) {
      const role = o?.role ? label(PARTY_ROLE, o.role) : 'Организация'
      const ident = o?.inn ? `, ИНН ${o.inn}` : ''
      lines.push(`- ${role}: ${orDash(o?.name)}${ident}`)
    }
  }

  const props: any[] = Array.isArray(a.properties) ? a.properties : []
  if (props.length > 0) {
    lines.push('')
    lines.push('## Объект')
    for (const p of props) {
      if (p?.address) lines.push(`- Адрес: ${p.address}`)
      if (p?.cadastral_number) lines.push(`- Кадастровый номер: ${p.cadastral_number}`)
      if (p?.area_sqm) lines.push(`- Площадь: ${p.area_sqm} м²`)
      if (p?.purpose) lines.push(`- Назначение: ${p.purpose}`)
    }
  }

  const amounts: any[] = Array.isArray(a.amounts) ? a.amounts : []
  if (amounts.length > 0) {
    lines.push('')
    lines.push('## Суммы')
    for (const m of amounts) {
      const vat = m?.vat_included ? ', НДС включён' : ''
      lines.push(`- ${amountKindLabel(m?.kind)}: ${m?.amount != null ? money(m.amount) : '—'}${vat}`)
    }
  }

  const obligations: any[] = Array.isArray(a.obligations) ? a.obligations : []
  if (obligations.length > 0) {
    lines.push('')
    lines.push('## Обязанности')
    for (const o of obligations) {
      const party = o?.party ? label(PARTY_ROLE, o.party) : 'Сторона'
      const kind = o?.kind ? label(OBLIGATION_TYPE, o.kind) : 'Обязанность'
      const amount = o?.amount != null ? `, сумма ${money(o.amount)}` : ''
      const deadline = o?.deadline_date
        ? `, срок ${o.deadline_date}`
        : o?.deadline_days != null
          ? `, срок ${o.deadline_days} дн.`
          : ''
      lines.push(`- ${party} · ${kind}: ${orDash(o?.description)}${amount}${deadline}`)
    }
  }

  const taxes: any[] = Array.isArray(a.tax_notes) ? a.tax_notes : []
  if (taxes.length > 0) {
    lines.push('')
    lines.push('## Налоги')
    for (const t of taxes) {
      const kind = t?.kind ? label(TAX_KIND, t.kind) : 'Налог'
      const payer = t?.payer ? ` (платит ${label(TAX_PAYER, t.payer)})` : ''
      const basis = t?.legal_basis ? `: ${t.legal_basis}` : ''
      const amount = t?.amount != null ? `, ${money(t.amount)}` : ''
      lines.push(`- ${kind}${payer}${basis}${amount}`)
    }
  }

  lines.push('')
  lines.push('## Полный текст')
  lines.push('')
  lines.push(result.text || '')
  lines.push('')

  return lines.join('\n')
}

// ── Страница ──────────────────────────────────────────────────────────────────

export default function OcrLabPage() {
  const router = useRouter()

  const [file, setFile] = useState<File | null>(null)
  const [uploadKey, setUploadKey] = useState(0)
  const [languages, setLanguages] = useState<OcrLanguage>('rus+eng')
  const [dpi, setDpi] = useState(300)
  const [useLlm, setUseLlm] = useState(true)
  const [prompt, setPrompt] = useState('')
  const [defaultPrompt, setDefaultPrompt] = useState('')
  const [documentTypeHint, setDocumentTypeHint] = useState('')

  const [running, setRunning] = useState(false)
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState<OcrLabResult | null>(null)
  const [tab, setTab] = useState<'text' | 'json'>('text')
  const [errorText, setErrorText] = useState<string | null>(null)

  const [templates, setTemplates] = useState<OcrTemplate[]>([])
  const [templateName, setTemplateName] = useState('')

  // Типовой промт подтягиваем один раз; без него страница тоже работает.
  useEffect(() => {
    let cancelled = false
    api
      .get<{ prompt: string }>(OCR_LAB_PROMPT)
      .then((data) => {
        if (cancelled) return
        const value = typeof data?.prompt === 'string' ? data.prompt : ''
        setDefaultPrompt(value)
        setPrompt((prev) => (prev ? prev : value))
      })
      .catch(() => {
        // Типовой промт недоступен — поле остаётся пустым, оператор впишет свой.
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    setTemplates(readTemplates())
  }, [])

  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    setFile(event.target.files?.[0] ?? null)
    setErrorText(null)
  }

  const resetAll = () => {
    setFile(null)
    setUploadKey((k) => k + 1)
    setLanguages('rus+eng')
    setDpi(300)
    setUseLlm(true)
    setPrompt(defaultPrompt)
    setDocumentTypeHint('')
    setResult(null)
    setTab('text')
    setErrorText(null)
    toast.success('Параметры сброшены')
  }

  const runOcr = async () => {
    if (!file) {
      toast.error('Выберите файл для распознавания')
      return
    }
    const ext = file.name.split('.').pop()?.toUpperCase() ?? ''
    if (!ALLOWED_EXT.includes(ext)) {
      toast.error('Недопустимый формат файла')
      return
    }
    if (!Number.isFinite(dpi) || dpi < 72 || dpi > 1200) {
      toast.error('DPI должен быть в пределах от 72 до 1200')
      return
    }

    setRunning(true)
    setErrorText(null)
    try {
      const form = new FormData()
      form.append('file', file)
      form.append('languages', languages)
      form.append('dpi', String(dpi))
      form.append('use_llm', useLlm ? 'true' : 'false')
      form.append('prompt', prompt)
      form.append('document_type_hint', documentTypeHint)

      const res = await authFetch(OCR_LAB, { method: 'POST', body: form })
      if (!res.ok) throw new Error(await errorDetail(res))

      const data = (await res.json()) as OcrLabResult
      setResult(data)
      setTab('text')
      toast.success('Документ распознан')
    } catch (err) {
      const message = err instanceof Error && err.message ? err.message : 'Не удалось распознать документ'
      setErrorText(message)
      toast.error(message)
    } finally {
      setRunning(false)
    }
  }

  const restoreDefaultPrompt = () => {
    setPrompt(defaultPrompt)
    toast.success('Вставлен типовой промт')
  }

  // ── Шаблоны параметров ──

  const saveTemplate = () => {
    const name = templateName.trim()
    if (!name) {
      toast.error('Укажите название шаблона')
      return
    }
    const next: OcrTemplate[] = [
      ...templates,
      { id: uid(), name, languages, dpi, use_llm: useLlm, prompt },
    ]
    setTemplates(next)
    writeTemplates(next)
    setTemplateName('')
    toast.success('Шаблон сохранён')
  }

  const applyTemplate = (tpl: OcrTemplate) => {
    setLanguages(tpl.languages)
    setDpi(tpl.dpi)
    setUseLlm(tpl.use_llm)
    setPrompt(tpl.prompt)
    toast.success(`Шаблон «${tpl.name}» применён`)
  }

  const deleteTemplate = (id: string) => {
    const next = templates.filter((t) => t.id !== id)
    setTemplates(next)
    writeTemplates(next)
    toast.success('Шаблон удалён')
  }

  // ── Сохранение результата ──

  const base = baseName(result?.filename || file?.name)

  const downloadTxt = () => {
    if (!result) return
    triggerDownload(`${base}.txt`, result.text || '', 'text/plain;charset=utf-8')
  }

  const downloadJson = () => {
    if (!result) return
    const payload = {
      meta: buildMeta(result, languages, dpi, useLlm),
      text: result.text || '',
      analysis: normalizeAnalysis(result.analysis),
    }
    triggerDownload(`${base}.json`, JSON.stringify(payload, null, 2), 'application/json;charset=utf-8')
  }

  const downloadMd = () => {
    if (!result) return
    triggerDownload(`${base}.md`, buildMarkdown(result), 'text/markdown;charset=utf-8')
  }

  const saveToDocuments = async () => {
    if (!file) {
      toast.error('Файл недоступен — выберите его заново')
      return
    }
    setSaving(true)
    try {
      await uploadDocument({
        file,
        documentType: 'other',
        title: result?.filename || file.name,
      })
      toast.success('Документ сохранён в организации')
      router.push('/documents/')
    } catch (err) {
      const raw = err instanceof Error ? err.message : ''
      let message = raw
      try {
        const parsed = JSON.parse(raw)
        message = parsed?.detail || parsed?.error?.message || raw
      } catch {
        // не JSON — оставляем исходный текст
      }
      toast.error(message || 'Не удалось сохранить документ')
    } finally {
      setSaving(false)
    }
  }

  const analysis = result ? normalizeAnalysis(result.analysis) : null
  const warnings: string[] = Array.isArray(result?.warnings) ? result!.warnings! : []
  const inputClass =
    'w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none'

  return (
    <div className="flex min-h-screen bg-gray-50">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="max-w-5xl mx-auto space-y-5">
          <div>
            <h1 className="text-2xl font-semibold">OCR-песочница</h1>
            <p className="text-sm text-gray-500 mt-1">
              Распознавание документа без привязки к организации: подберите язык, разрешение и промт,
              посмотрите текст и разбор, затем сохраните результат.
            </p>
          </div>

          {/* ── Параметры распознавания ── */}
          <div className="bg-white rounded-xl border p-6 space-y-4">
            <div>
              <label htmlFor="ocr-file" className="block text-sm font-medium mb-1">
                Файл документа
              </label>
              <input
                key={uploadKey}
                id="ocr-file"
                type="file"
                accept={ACCEPT}
                onChange={onFileChange}
                className="block w-full text-sm border rounded-lg p-2"
              />
              <p className="text-xs text-gray-500 mt-1">
                Форматы: PDF, JPG, PNG, DOCX, XLSX, TXT.
                {file ? ` Выбран: ${file.name}` : ''}
              </p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label htmlFor="ocr-languages" className="block text-sm font-medium mb-1">
                  Язык OCR
                </label>
                <select
                  id="ocr-languages"
                  value={languages}
                  onChange={(e) => setLanguages(e.target.value as OcrLanguage)}
                  className={inputClass}
                >
                  <option value="rus+eng">Русский + английский</option>
                  <option value="rus">Русский</option>
                  <option value="eng">Английский</option>
                </select>
              </div>

              <div>
                <label htmlFor="ocr-dpi" className="block text-sm font-medium mb-1">
                  Разрешение (DPI)
                </label>
                <input
                  id="ocr-dpi"
                  type="number"
                  min={72}
                  max={1200}
                  step={1}
                  value={Number.isFinite(dpi) ? String(dpi) : ''}
                  onChange={(e) => setDpi(e.target.value === '' ? NaN : Number(e.target.value))}
                  className={inputClass}
                />
              </div>
            </div>

            <label className="flex items-center gap-2 text-sm cursor-pointer">
              <input
                type="checkbox"
                className="h-4 w-4"
                checked={useLlm}
                onChange={(e) => setUseLlm(e.target.checked)}
              />
              <span>Использовать LLM-анализ</span>
            </label>

            <div>
              <div className="flex items-center justify-between gap-3 mb-1">
                <label htmlFor="ocr-prompt" className="block text-sm font-medium">
                  Промт
                </label>
                <button
                  type="button"
                  onClick={restoreDefaultPrompt}
                  className="text-xs text-blue-600 underline"
                >
                  Вернуть типовой
                </button>
              </div>
              <textarea
                id="ocr-prompt"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                rows={5}
                placeholder="Инструкция для модели: что извлечь из документа"
                className={inputClass}
              />
            </div>

            <div>
              <label htmlFor="ocr-hint" className="block text-sm font-medium mb-1">
                Подсказка типа документа (необязательно)
              </label>
              <input
                id="ocr-hint"
                type="text"
                value={documentTypeHint}
                onChange={(e) => setDocumentTypeHint(e.target.value)}
                placeholder="Например: договор купли-продажи"
                className={inputClass}
              />
            </div>

            <div className="flex flex-wrap gap-3 pt-1">
              <button
                type="button"
                onClick={runOcr}
                disabled={running || !file}
                className="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50"
              >
                {running ? 'Распознаю…' : 'Распознать'}
              </button>
              <button
                type="button"
                onClick={resetAll}
                disabled={running}
                className="px-4 py-2 rounded-lg text-sm border border-gray-300 hover:bg-gray-50 disabled:opacity-50"
              >
                Сбросить
              </button>
            </div>

            {errorText && (
              <div className="p-3 border border-red-200 bg-red-50 rounded-lg text-sm text-red-700">
                {errorText}
              </div>
            )}
          </div>

          {/* ── Шаблоны параметров ── */}
          <div className="bg-white rounded-xl border p-6 space-y-4">
            <div>
              <h2 className="text-base font-semibold">Шаблоны параметров</h2>
              <p className="text-xs text-gray-500 mt-0.5">
                Сохраняются в этом браузере: название, язык, DPI, LLM-разбор и промт.
              </p>
            </div>

            <div className="flex flex-wrap items-end gap-3">
              <div className="flex-1 min-w-[220px]">
                <label htmlFor="ocr-template-name" className="block text-xs text-gray-500 mb-1">
                  Название шаблона
                </label>
                <input
                  id="ocr-template-name"
                  type="text"
                  value={templateName}
                  onChange={(e) => setTemplateName(e.target.value)}
                  placeholder="Например: договор купли-продажи"
                  className={inputClass}
                />
              </div>
              <button
                type="button"
                onClick={saveTemplate}
                disabled={!templateName.trim()}
                className="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50"
              >
                Сохранить шаблон
              </button>
            </div>

            {templates.length === 0 ? (
              <p className="text-sm text-gray-500">Сохранённых шаблонов пока нет.</p>
            ) : (
              <ul className="divide-y border rounded-lg">
                {templates.map((tpl) => (
                  <li key={tpl.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
                    <div className="min-w-0">
                      <p className="text-sm font-medium break-words">{tpl.name}</p>
                      <p className="text-xs text-gray-500">
                        {langLabel(tpl.languages)} · {tpl.dpi} · LLM: {tpl.use_llm ? 'включён' : 'выключен'}
                      </p>
                    </div>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => applyTemplate(tpl)}
                        className="px-3 py-1.5 rounded-lg text-xs border border-gray-300 hover:bg-gray-50"
                      >
                        Применить
                      </button>
                      <button
                        type="button"
                        onClick={() => deleteTemplate(tpl.id)}
                        className="px-3 py-1.5 rounded-lg text-xs border border-red-200 text-red-600 hover:bg-red-50"
                      >
                        Удалить
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* ── Результат распознавания ── */}
          {result && (
            <div className="bg-white rounded-xl border p-6 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="text-base font-semibold">Результат распознавания</h2>
                  <p className="text-xs text-gray-500 mt-0.5 break-words">
                    {orDash(result.filename || file?.name)}
                    {result.model ? ` · модель: ${result.model}` : ''}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-sm">
                <div className="rounded-lg border p-3">
                  <div className="text-[10px] uppercase tracking-wide text-gray-500">Время OCR</div>
                  <div className="mt-0.5 font-semibold">{msText(result.ocr_ms)}</div>
                </div>
                <div className="rounded-lg border p-3">
                  <div className="text-[10px] uppercase tracking-wide text-gray-500">Время LLM</div>
                  <div className="mt-0.5 font-semibold">{msText(result.llm_ms)}</div>
                </div>
                <div className="rounded-lg border p-3">
                  <div className="text-[10px] uppercase tracking-wide text-gray-500">Уверенность</div>
                  <div className="mt-0.5 font-semibold">
                    {result.ocr_confidence != null ? pct(result.ocr_confidence) : '—'}
                  </div>
                </div>
                <div className="rounded-lg border p-3">
                  <div className="text-[10px] uppercase tracking-wide text-gray-500">Страниц</div>
                  <div className="mt-0.5 font-semibold">{result.pages != null ? num(result.pages) : '—'}</div>
                </div>
              </div>

              {warnings.length > 0 && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 p-3">
                  <p className="text-sm font-semibold text-amber-900">Предупреждения</p>
                  <ul className="mt-1 text-xs text-amber-800 list-disc pl-4 space-y-0.5">
                    {warnings.map((w, i) => (
                      <li key={`${w}-${i}`}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex flex-wrap gap-1 border-b">
                <button
                  type="button"
                  onClick={() => setTab('text')}
                  className={[
                    'px-4 py-2 text-sm rounded-t-lg -mb-px border-b-2',
                    tab === 'text'
                      ? 'border-blue-600 text-blue-700 font-medium bg-white'
                      : 'border-transparent text-gray-600 hover:text-gray-900',
                  ].join(' ')}
                >
                  Текст
                </button>
                <button
                  type="button"
                  onClick={() => setTab('json')}
                  className={[
                    'px-4 py-2 text-sm rounded-t-lg -mb-px border-b-2',
                    tab === 'json'
                      ? 'border-blue-600 text-blue-700 font-medium bg-white'
                      : 'border-transparent text-gray-600 hover:text-gray-900',
                  ].join(' ')}
                >
                  Разбор JSON
                </button>
              </div>

              {tab === 'text' && (
                <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words bg-gray-50 border rounded-lg p-3 text-xs leading-relaxed">
                  {result.text || 'Текст не распознан'}
                </pre>
              )}

              {tab === 'json' && (
                <div>
                  {analysis ? (
                    <pre className="max-h-96 overflow-auto bg-gray-50 border rounded-lg p-3 text-[11px] leading-relaxed">
                      {JSON.stringify(analysis, null, 2)}
                    </pre>
                  ) : (
                    <p className="text-sm text-gray-500">
                      Разбор JSON отсутствует — включите LLM-анализ или документ не содержит данных для разбора.
                    </p>
                  )}
                </div>
              )}

              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  onClick={downloadTxt}
                  className="px-4 py-2 rounded-lg text-sm border border-gray-300 hover:bg-gray-50"
                >
                  Скачать .txt
                </button>
                <button
                  type="button"
                  onClick={downloadJson}
                  className="px-4 py-2 rounded-lg text-sm border border-gray-300 hover:bg-gray-50"
                >
                  Скачать .json
                </button>
                <button
                  type="button"
                  onClick={downloadMd}
                  className="px-4 py-2 rounded-lg text-sm border border-gray-300 hover:bg-gray-50"
                >
                  Скачать .md
                </button>
                <button
                  type="button"
                  onClick={saveToDocuments}
                  disabled={saving || !file}
                  className="px-4 py-2 rounded-lg text-sm font-medium text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50"
                >
                  {saving ? 'Сохраняю…' : 'Сохранить в документы организации'}
                </button>
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  )
}