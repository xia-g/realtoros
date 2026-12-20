'use client'
import { useState, useEffect, useCallback, useRef } from 'react'
import { useRouter } from 'next/navigation'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from 'sonner'
import { ApiError, api, authFetch, endpoints, uploadMultipart } from '@/lib/api-client'
import { label, money, num, date } from '@/lib/i18n'
import { DOCUMENT_TYPE, PARTY_ROLE } from '@/lib/i18n/codes'

const API_URL = process.env.NEXT_PUBLIC_API_URL || ''
const OCR_NODE_URL = process.env.NEXT_PUBLIC_OCR_NODE_URL || ''
const SUPPORTED = ['PDF', 'JPG', 'JPEG', 'PNG', 'ZIP', 'DOC', 'DOCX', 'XLS', 'XLSX', 'XML', 'TXT']

// Подписи полей карточки объекта — для сводки «что обновила выписка».
const PROPERTY_FIELD_LABELS: Record<string, string> = {
  property_type: 'Тип объекта',
  total_area: 'Площадь, м²',
  floor: 'Этаж',
  address_raw: 'Адрес',
}

type Step = 'select' | 'upload' | 'ocr' | 'analyze' | 'deal' | 'deal_created' | 'done'

const STEP_LABELS: Record<Step, string> = {
  select: 'Выбор файла',
  upload: 'Загрузка на сервер',
  ocr: 'Распознавание (OCR)',
  analyze: 'Анализ документа',
  deal: 'Контекст сделки',
  deal_created: 'Сделка создана',
  done: 'Готово',
}

const STEP_ICONS: Record<Step, string> = {
  select: '📁',
  upload: '📤',
  ocr: '🔍',
  analyze: '🧠',
  deal: '🤝',
  deal_created: '✅',
  done: '✅',
}

/** Map transport/auth failures to user-facing text (no silent continuation). */
function describeUploadError(e: unknown): string {
  const err = e as Partial<ApiError> & { message?: string }
  const body = err?.message || ''
  if (err?.status === 401 || body.includes('AUTH_REQUIRED')) {
    return 'Сессия истекла. Войдите заново — документ не загружен.'
  }
  if (body.includes('TENANT_COMPANY_MISMATCH')) {
    return 'Выбранная компания недоступна для вашей организации.'
  }
  if (err?.status === 403) return 'Нет доступа к загрузке документов для этой организации.'
  if (err?.status === 404) return 'Документ или OCR-задача не найдена.'
  return body || 'Ошибка при обработке документа'
}

export default function DocumentsImportPage() {
  const router = useRouter()
  const [file, setFile] = useState<File | null>(null)
  const [companies, setCompanies] = useState<any[]>([])
  const [companyId, setCompanyId] = useState('')
  const [step, setStep] = useState<Step>('select')
  const [dragOver, setDragOver] = useState(false)
  const [result, setResult] = useState<any>(null)
  const [dealResult, setDealResult] = useState<any>(null)
  const [uploading, setUploading] = useState(false)
  const [analysis, setAnalysis] = useState<any>(null)
  const [deals, setDeals] = useState<any[]>([])
  const [dealStep, setDealStep] = useState('')
  const [ocrJobId, setOcrJobId] = useState('')
  const [pendingDeal, setPendingDeal] = useState<string | null>(null)
  // Сделка, к которой привяжем документ: оператор должен видеть её номер, а не
  // безликую «текущую сделку».
  const [pendingDealInfo, setPendingDealInfo] = useState<any>(null)
  const [error, setError] = useState<string | null>(null)
  // Ответ оператора «документ подписан?»: галочка в панели данных и вопрос при
  // создании сделки заполняют одно и то же состояние.
  const [signature, setSignature] = useState<boolean | null>(null)
  const [transferred, setTransferred] = useState<boolean | null>(null)

  // Доказанная из текста подпись (ЭЦП, собственноручные подписи) сразу
  // проставляет галочку: оператор видит это и может снять, если не так.
  const applyDetectedExecution = (r: any) => {
    const ex = r?.analysis?.execution
    if (!ex) return
    if (typeof ex.contract_signed === 'boolean') setSignature(ex.contract_signed)
    if (typeof ex.transfer_completed === 'boolean') setTransferred(ex.transfer_completed)
  }
  // Всплывающее окно «Документ подписан?» при нажатии «Создать сделку» без отметки
  const [askSignature, setAskSignature] = useState<'create_deal' | null>(null)
  // Результат применения выписки/справки об объекте: сделки нет, показываем,
  // что именно обновилось в карточке.
  const [extractResult, setExtractResult] = useState<any>(null)
  // Результат проведения выписки: сколько операций ушло в журнал.
  const [statementResult, setStatementResult] = useState<any>(null)
  // Предпросмотр проведения: что будет записано, без записи.
  const [statementPreview, setStatementPreview] = useState<any>(null)
  // Текущие настройки post-OCR и промт — берём из платформы, а не пишем руками.
  const [postOcrConfig, setPostOcrConfig] = useState<{
    model?: string
    endpoint?: string
    temperature?: number
    max_tokens?: number
    timeout_s?: number
    enabled?: boolean
  } | null>(null)
  const [analysisPrompt, setAnalysisPrompt] = useState('')
  const [promptOpen, setPromptOpen] = useState(false)
  // Уже проведённая выписка: показываем итог, а не пустую кнопку.
  useEffect(() => {
    if (result?.statement_posting) setStatementResult(result.statement_posting)
  }, [result?.statement_posting])
  // Выписка по счёту: у неё нет сделки — ни этапов, ни контрагента-покупателя.
  const isStatement =
    result?.analysis?.analysis_mode === 'statement' ||
    result?.analysis?.document_type === 'bank_statement'

// Русификация значений бэкенда: тип сделки и стадия приходят кодами
// (APARTMENT, DRAFT, ...) и без словаря печатались как есть.
const DEAL_TYPE_LABELS: Record<string, string> = {
  APARTMENT: 'Квартира',
  ROOM: 'Комната',
  HOUSE: 'Дом',
  COMMERCIAL: 'Коммерческая недвижимость',
  LAND: 'Земельный участок',
  PARKING: 'Парковка',
  OTHER: 'Прочее',
}
const DEAL_STAGE_LABELS: Record<string, string> = {
  DRAFT: 'Черновик',
  INITIATION: 'Инициация',
  DEAL_CANDIDATE: 'Кандидат в сделки',
}
  const pendingDealRef = useRef<string | null>(null)
  const lifecycleDocIdRef = useRef<string | null>(null)

  useEffect(() => { fetchCompanies() }, [])

  // Настройки post-OCR и текущий промт: показываем в инструкции реальные
  // значения платформы (модель, адрес, температура, лимиты), а не статичный текст.
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const r = await authFetch('/api/v1/platform/settings')
        if (r.ok) {
          const d = await r.json()
          const s = d?.settings || {}
          if (!cancelled) {
            setPostOcrConfig({
              model: s['ai.post_ocr.model'],
              endpoint: s['ai.post_ocr.endpoint'],
              temperature: s['ai.post_ocr.temperature'],
              max_tokens: s['ai.post_ocr.max_tokens'],
              timeout_s: s['ai.post_ocr.timeout_s'],
              enabled: s['ai.post_ocr.enabled'],
            })
          }
        }
      } catch {}
      try {
        const r = await authFetch('/api/v1/ocr/lab/prompt')
        if (r.ok) {
          const d = await r.json()
          if (!cancelled && typeof d?.prompt === 'string') setAnalysisPrompt(d.prompt)
        }
      } catch {}
    })()
    return () => { cancelled = true }
  }, [])

  // Check URL params for pending deal context
  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const dealParam = params.get('deal_id')
    if (dealParam) {
      setPendingDeal(dealParam)
      pendingDealRef.current = dealParam
    }
    // Возобновление wizard по ?job=<job_id>: карточка документа ведёт сюда,
    // когда распознавание уже шло (документ в статусе черновика).
    const jobParam = params.get('job')
    const docParam = params.get('doc')
    if (jobParam) resumeJob(jobParam, docParam)
  }, [])

  const fetchCompanies = async () => {
    try {
      const r = await authFetch(`/api/v1/companies`)
      const data = await r.json()
      setCompanies(data.companies || [])
      if ((data.companies || []).length > 0) setCompanyId(data.companies[0].id)
    } catch {}
  }

  const ext = file ? file.name.split('.').pop()?.toUpperCase() : ''
  const isSupported = ext ? SUPPORTED.includes(ext) : true

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault()
    setDragOver(false)
    const f = e.dataTransfer.files?.[0]
    if (f) setFile(f)
  }, [])

  // ── MAIN UPLOAD FLOW ──

  const doUpload = async () => {
    if (!file || !companyId) return
    setStep('upload')
    setResult(null)
    setAnalysis(null)

    try {
      // Step 1: Upload file → returns job_id immediately.
      // company_id travels as a query restriction (single transport); the server
      // derives the tenant from the Bearer token and rejects a mismatch with 403.
      const fd = new FormData()
      fd.append('file', file)
      const query = companyId ? `?company_id=${encodeURIComponent(companyId)}` : ''
      const uploadResult = await uploadMultipart<any>(`/api/v1/upload/document${query}`, fd)
      const jobId = uploadResult.job_id
      if (!jobId) throw new Error('No job_id returned')

      // Step 2: Poll for OCR completion
      setStep('ocr')
      setOcrJobId(jobId)
      const ocrResult = await pollJob(jobId)
      setResult(ocrResult)
      applyDetectedExecution(ocrResult)

      // Step 3: Integrate with document lifecycle (Epic 3)
      setStep('analyze')
      await new Promise(r => setTimeout(r, 600)) // brief visual pause

      // 3a: Ensure lifecycle record exists in document_intake table (fatal on failure)
      const lifecycleDocId = await ensureLifecycleRecord()
      lifecycleDocIdRef.current = lifecycleDocId

      // 3b: Walk lifecycle transitions UPLOADED → VALIDATED → ACCEPTED
      await walkLifecycleTransitions(lifecycleDocId, ['VALIDATED', 'ACCEPTED'])
      // 3c: Start processing pipeline (replaces client-side analyzeDocument)
      const pipelineResult = await startDocumentPipeline(lifecycleDocId)
      if (pipelineResult) {
        console.log('Pipeline completed:', pipelineResult.status)
      }

      // 3d: Build analysis context from OCR result (still needed for deal UI)
      const dealAnalysis = await analyzeDocument(
        ocrResult.classification || 'unknown',
        ocrResult.extracted_fields?.amounts || [],
        ocrResult.extracted_fields?.inn || '',
        ocrResult.extracted_fields?.counterparty || '',
        ocrResult.extracted_fields?.dates || [],
      )
      setAnalysis(dealAnalysis)

      // Step 4: Show deal context
      setStep('deal')
      toast.success(`📄 Распознан: ${label(DOCUMENT_TYPE, ocrResult.classification)}`)
    } catch (e: any) {
      const msg = describeUploadError(e)
      setError(msg)
      setStep('select')
      toast.error(msg)
    }
  }

  // Возобновление wizard для уже загруженного документа: OCR мог завершиться
  // раньше, чем оператор дошёл до сделки. Тот же пост-OCR путь, что в doUpload,
  // но без загрузки файла — результат читается из /upload/job/{id}.
  const resumeJob = async (jobId: string, docId?: string | null) => {
    setOcrJobId(jobId)
    setStep('ocr')
    try {
      const ocrResult = await pollJob(jobId, 1)
      setResult(ocrResult)
      applyDetectedExecution(ocrResult)
      setStep('analyze')

      // Документ уже заведён при загрузке: запись не пересоздаём и переходы
      // не повторяем, иначе мастеру снова понадобился бы файл.
      if (docId) {
        lifecycleDocIdRef.current = docId
      } else {
        const lifecycleDocId = await ensureLifecycleRecord()
        lifecycleDocIdRef.current = lifecycleDocId
        await walkLifecycleTransitions(lifecycleDocId, ['VALIDATED', 'ACCEPTED'])
        await startDocumentPipeline(lifecycleDocId)
      }

      const dealAnalysis = await analyzeDocument(
        ocrResult.classification || 'unknown',
        ocrResult.extracted_fields?.amounts || [],
        ocrResult.extracted_fields?.inn || '',
        ocrResult.extracted_fields?.counterparty || '',
        ocrResult.extracted_fields?.dates || [],
      )
      setAnalysis(dealAnalysis)
      setStep('deal')
    } catch (e: any) {
      const msg = describeUploadError(e)
      setError(msg)
      setStep('select')
      toast.error(msg)
    }
  }

  // ── JOB POLLING ──

  const pollJob = async (jobId: string, maxPolls = 120): Promise<any> => {
    for (let i = 0; i < maxPolls; i++) {
      await new Promise(r => setTimeout(r, 3000))
      try {
        const resp = await authFetch(`/api/v1/upload/job/${jobId}`)
        if (!resp.ok) {
          if (i < 3) continue // retry first 3 failures
          throw new Error(`Ошибка сервера: ${resp.status}`)
        }
        const data = await resp.json()
        if (data.status === 'unknown' || data.status === 'failed') {
          // OCR node unreachable — show clear warning
          throw new Error(data.error || 'OCR Node (GPU) недоступен. Распознавание временно не работает.')
        }
        if (data.status === 'completed') {
          // Check resolution for auto-attach suggestion
          if (data.resolution?.decision === 'auto_attach' && !pendingDealRef.current) {
            pendingDealRef.current = data.resolution.matched_deal_id
            setPendingDeal(data.resolution.matched_deal_id)
          }
          return data
        }
        if (data.status === 'failed') {
          throw new Error(data.error || 'OCR не удалось распознать документ')
        }
        if (data.status === 'error') {
          throw new Error(data.error || 'Ошибка распознавания')
        }
        // Still pending — keep polling
      } catch (e: any) {
        if (i >= maxPolls - 1) throw e
        // else retry
      }
    }
    throw new Error('OCR не завершился за ' + (maxPolls * 3) + ' сек')
  }

  // ── DOCUMENT ANALYSIS ──

  const analyzeDocument = async (
    docType: string,
    amounts: number[],
    inn: string,
    counterparty: string,
    dates: string[],
  ): Promise<any> => {
    // Fetch existing deals for this company
    let existingDeals: any[] = []
    try {
      const r = await authFetch(`/api/v1/deals?company_id=${companyId}`)
      if (r.ok) {
        const data = await r.json()
        existingDeals = data.items || data.deals || []
      }
    } catch {}

    setDeals(existingDeals)

    const mainAmount = amounts.length > 0 ? Math.max(...amounts) : 0

    // Determine if this is a new or existing deal
    const dealTypesForDoc: Record<string, string> = {
      contract: 'purchase',
      municipal_contract: 'purchase',
      invoice: 'payment',
      receipt: 'expense',
      act: 'acceptance',
      payment_order: 'payment',
      property_doc: 'registration',
      bank_statement: 'reconciliation',
    }

    const suggestedDealType = dealTypesForDoc[docType] || 'other'

    // Determine missing documents
    const missingDocsByType: Record<string, string[]> = {
      purchase: ['ДКП (договор купли-продажи)', 'Акт приема-передачи', 'Выписка ЕГРН', 'Платёжное поручение'],
      payment: ['Счёт на оплату', 'Платёжное поручение', 'Акт сверки'],
      expense: ['Кассовый чек', 'Авансовый отчёт', 'Товарный чек'],
      acceptance: ['Договор', 'Акт выполненных работ', 'Счёт-фактура'],
      registration: ['Свидетельство о праве', 'Кадастровый паспорт', 'Выписка ЕГРН'],
    }

    // Determine what's missing based on current doc type
    const allRequired = missingDocsByType[suggestedDealType] || []
    const currentDocLabel = docTypeLabel(docType).toLowerCase()
    const currentDocCode = docType.toLowerCase()
    const stillMissing = allRequired.filter(d => {
      const dl = d.toLowerCase()
      // Skip docs that match the uploaded document type
      if (dl.includes('дкп') && (currentDocCode === 'contract' || currentDocCode === 'municipal_contract')) return false
      if (dl.includes('счёт') && currentDocCode === 'invoice') return false
      if (dl.includes('акт') && currentDocCode === 'act') return false
      if (dl.includes('чек') && currentDocCode === 'receipt') return false
      if (dl.includes('платёж') && currentDocCode === 'payment_order') return false
      if (dl.includes('выписк') && currentDocCode === 'bank_statement') return false
      if (dl.includes('кадастр') && currentDocCode === 'property_doc') return false
      if (dl.includes('свидетельств') && currentDocCode === 'property_doc') return false
      if (currentDocLabel.includes(dl.slice(0, 8))) return false
      return true
    })

    // Suggested next stage
    const stages = ['Осмотр объекта', 'Оценка', 'Переговоры', 'Договор', 'Оплата', 'Регистрация', 'Закрытие']
    const suggestedStage = docType === 'contract' ? 'Договор'
      : docType === 'payment_order' ? 'Оплата'
      : docType === 'property_doc' ? 'Регистрация'
      : 'Осмотр объекта'

    return {
      isNewDeal: existingDeals.length === 0,
      existingDeals,
      suggestedDealType,
      currentDocLabel,
      mainAmount,
      inn,
      counterparty,
      dealTypeLabel: dealTypeLabel(suggestedDealType),
      stillMissing,
      suggestedStage,
      stages,
    }
  }

  const docTypeLabel = (t: string): string => {
    const labels: Record<string, string> = {
      contract: 'Договор / ДКП',
      invoice: 'Счёт-фактура',
      receipt: 'Чек / Квитанция',
      act: 'Акт выполненных работ',
      payment_order: 'Платёжное поручение',
      municipal_contract: 'Муниципальный контракт',
      property_doc: 'Выписка / Свидетельство',
      bank_statement: 'Банковская выписка',
    }
    return labels[t] || t
  }

  const dealTypeLabel = (t: string): string => {
    const labels: Record<string, string> = {
      purchase: 'Покупка недвижимости',
      payment: 'Платёж / Оплата',
      expense: 'Расход / Затраты',
      acceptance: 'Приёмка работ',
      registration: 'Регистрация прав',
      reconciliation: 'Сверка',
    }
    return labels[t] || t
  }

  // ── LIFECYCLE INTEGRATION (Epic 3) ──

  /** Ensure the document exists in the lifecycle document_intake table.
   *  After OCR completes (job_id known), create a lifecycle record if missing,
   *  then walk transitions through to ACCEPTED so the processing pipeline can start.
   */
  const ensureLifecycleRecord = async (): Promise<string> => {
    // No silent degradation: without a lifecycle record the pipeline must not run.
    if (!file) throw new Error('Файл не выбран: lifecycle-запись не создана')
    const fd = new FormData()
    fd.append('file', file)
    if (companyId) {
      fd.append('company_id', companyId)
      fd.append('organization_id', companyId)
    }
    const data = await uploadMultipart<{ document_id?: string }>('/api/v1/documents/upload', fd)
    if (!data?.document_id) throw new Error('Lifecycle API не вернул document_id')
    return data.document_id
  }

  /** Walk a lifecycle document through the specified transition states.
   *  The lifecycle: UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED
   *  Silently skips transitions that fail (non-critical for import flow).
   */
  const walkLifecycleTransitions = async (docId: string, states: string[]): Promise<void> => {
    for (const targetStatus of states) {
      try {
        const resp = await authFetch(`/api/v1/documents/${docId}/transition`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target_status: targetStatus }),
        })
        if (!resp.ok) {
          const errText = await resp.text()
          console.warn(`Transition ${targetStatus} skipped:`, errText)
        }
      } catch (e) {
        console.warn(`Transition ${targetStatus} failed:`, e)
      }
    }
  }

  /** Mark a lifecycle document as READY — triggers document.ready event.
   *  Call this AFTER promote-to-deal or bind-to-deal succeeds.
   */
  const markDocumentReady = async (documentId: string): Promise<boolean> => {
    try {
      const resp = await authFetch(`/api/v1/documents/${documentId}/mark-ready`, {
        method: 'POST',
      })
      if (resp.status === 409) {
        // Документ уже в READY — игнорируем конфликт
        console.log('Document already in READY state, continuing...')
        return true
      }
      if (!resp.ok) {
        const errText = await resp.text()
        console.warn('mark-ready failed:', errText)
        return false
      }
      return true
    } catch (e) {
      console.warn('mark-ready error:', e)
      return false
    }
  }

  /** Start the document processing pipeline (replaces client-side analyzeDocument).
   *  Pipeline handles: OCR → Classification → Extraction → Knowledge.
   *  Document must be in ACCEPTED status.
   */
  const startDocumentPipeline = async (documentId: string): Promise<any | null> => {
    try {
      const resp = await authFetch(`/api/v1/processing/pipelines/start/${documentId}`, {
        method: 'POST',
      })
      if (!resp.ok) {
        const errText = await resp.text()
        console.warn('Pipeline start failed:', errText)
        return null
      }
      return await resp.json()
    } catch (e) {
      console.warn('Pipeline start error:', e)
      return null
    }
  }

  // ── TARGET DEAL (когда документ добавляют в существующую сделку) ──
  useEffect(() => {
    let cancelled = false
    if (!pendingDeal) {
      setPendingDealInfo(null)
      return
    }
    api
      .get<any>(endpoints.deal(pendingDeal))
      .then((deal) => {
        if (!cancelled) setPendingDealInfo(deal)
      })
      .catch(() => {
        if (!cancelled) setPendingDealInfo(null)
      })
    return () => {
      cancelled = true
    }
  }, [pendingDeal])

  const pendingDealLabel = pendingDealInfo?.deal_number || pendingDealInfo?.title || pendingDeal?.slice(0, 8)

  // ── NAVIGATION ──

  // Создание сделки или привязка к существующей — по явной команде оператора.
  //
  // Кнопка раньше звала POST /documents/{id}/promote-to-deal, который после
  // перехода на post-OCR-план отвечает 422 "deal_id is required": клик не делал
  // ничего. Теперь решение оператора уходит в /upload/job/{id}/apply — тот же
  // сервис, что и автоматическая стадия, но с разрешением на запись.
  // signedOverride — ответ из всплывающего окна: setState не успевает до чтения
  // из замыкания, поэтому значение передаётся параметром.
  const goToDeal = async (signedOverride?: boolean) => {
    if (!result?.job_id) return
    const pending = pendingDealRef.current
    const proposed = result?.application?.proposed_action
    const action = pending ? 'attach_to_deal' : 'create_deal'
    const dealId = pending || result?.resolution?.matched_deal_id || null
    let signed = signedOverride ?? signature ?? (result?.analysis?.execution?.contract_signed ?? null)

    // Анализ должен быть готов: обычным документам нужен LLM-разбор, иначе
    // бэкенд вернёт 409 ANALYSIS_NOT_READY. Платёжное поручение и выписка
    // разбираются по правилам — им LLM не обязателен (бэкенд это разрешает).
    const analysisMode = result?.analysis?.analysis_mode
    const isPaymentOrderDoc =
      result?.analysis?.document_role === 'payment_order' ||
      result?.analysis?.final_document_type === 'payment_order' ||
      result?.analysis?.document_type === 'payment_order'
    const isStatementDoc =
      analysisMode === 'statement' || result?.analysis?.document_type === 'bank_statement'
    if (!result?.analysis || (analysisMode !== 'llm' && !isPaymentOrderDoc && !isStatementDoc)) {
      toast.error('Анализ документа ещё не готов. Подождите завершения распознавания.')
      return
    }

    // Галочка «подписан» не отдельная кнопка: ответ спрашивается здесь, в момент
    // создания сделки. Нет ответа — показываем всплывающее окно с двумя вариантами.
    const isExtract = analysis?.document_type === 'egrn'
    if (
      action === 'create_deal' &&
      signed === null &&
      !isExtract &&
      !isStatementDoc &&
      !isPaymentOrderDoc
    ) {
      setAskSignature('create_deal')
      return
    }

    setUploading(true)
    try {
      if (typeof signed === 'boolean') {
        await authFetch(`/api/v1/upload/job/${result.job_id}/execution`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ contract_signed: signed, transfer_completed: transferred }),
        }).catch(() => {})
      }

      const resp = await authFetch(`/api/v1/upload/job/${result.job_id}/apply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, deal_id: dealId, contract_signed: signed }),
      })
      const data = await resp.json().catch(() => ({}))

      if (!resp.ok) {
        const detail = typeof data?.detail === 'string' ? data.detail : data?.detail?.message || `HTTP ${resp.status}`
        toast.error(detail)
        return
      }
      // Выписка ЕГРН не создаёт сделку: она уточняет карточку объекта и права.
      // Если документ добавлен к сделке — сразу открываем её (как и при обычной
      // привязке): оператор видит обновлённую карточку и журнал, а не остаётся
      // на импорте с кнопкой, которую можно нажать второй раз.
      if (data.status === 'property_updated') {
        setExtractResult(data)
        toast.success('Объект обновлён по документу')
        if (data.deal_id) {
          const docId = lifecycleDocIdRef.current || ''
          if (docId) markDocumentReady(docId).catch(() => {})
          setPendingDeal(null)
          pendingDealRef.current = null
          router.push(`/deals/${data.deal_id}`)
        }
        return
      }
      // Выписка по счёту: сделка не создаётся, операции проводятся в журнал.
      // Проверка стоит ДО applied: при повторном нажатии проводок уже нет
      // (posted=0, skipped=85), и предупреждение «Сделка не создана» было бы ложью.
      if (data.status === 'statement_posted' || data.status === 'statement_preview') {
        const st = data.statement || {}
        setStatementResult(st)
        if (data.status === 'statement_preview') {
          setStatementPreview(st)
          toast.success('План проведения построен — ничего не записано')
          return
        }
        if ((st.posted ?? 0) > 0) {
          toast.success(
            `Проведено операций: ${st.posted}` +
              (st.deals_linked ? `, привязано к сделкам: ${st.deals_linked}` : '') +
              (st.drafts_created ? `, черновиков сделок: ${st.drafts_created}` : ''),
          )
        } else {
          toast.info('Новых операций нет — выписка уже проведена')
        }
        if (st.skipped) toast.info(`Пропущено строк: ${st.skipped}`)
        return
      }

      if (!data.applied) {
        toast.warning(`Действие не выполнено: ${(data.plan?.reasons || [data.status]).join(', ')}`)
        return
      }

      const docId = lifecycleDocIdRef.current || ''
      if (docId) markDocumentReady(docId).catch(() => {})
      const draft = data.deal_stage === 'DRAFT'
      setDealResult({
        action,
        deal_id: data.deal_id,
        deal_number: data.deal_number,
        deal_title: data.deal_number ? `Сделка ${data.deal_number}` : 'Сделка',
        deal_stage: data.deal_stage || 'INITIATION',
        status: action === 'attach_to_deal' ? 'bound' : 'created',
        price: (analysis?.amounts || []).find((m: any) => m?.kind === 'price')?.amount || 0,
        document_requirements: [],
        confidence_level: 'auto_promote',
      })
      setStep('deal_created')
      setPendingDeal(null)
      pendingDealRef.current = null
      setAnalysis((prev: any) => ({ ...prev, dealId: data.deal_id }))
      toast.success(action === 'attach_to_deal'
        ? 'Документ привязан к сделке'
        : `${draft ? 'Создан черновик сделки' : 'Создана сделка'}${data.deal_number ? ` ${data.deal_number}` : ''}`)
      // Открываем рабочее место сделки — так же, как это делает список документов:
      // оператор сразу видит объект, цену, участников и исходник.
      if (data.deal_id) router.push(`/deals/${data.deal_id}`)
    } catch (e: any) {
      toast.error(e?.message || 'Ошибка применения решения')
    } finally {
      setUploading(false)
    }
  }

  // Предпросмотр проведения выписки: тот же разбор, но без записи в журнал.
  const previewStatement = async () => {
    setUploading(true)
    try {
      const resp = await authFetch(`/api/v1/upload/job/${result?.job_id}/apply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'create_deal', dry_run: true }),
      })
      const data = await resp.json().catch(() => null)
      if (!resp.ok || !data) {
        throw new Error(data?.error?.message || `Не удалось получить план проведения (${resp.status})`)
      }
      setStatementPreview(data.statement || {})
      toast.success('План проведения построен — ничего не записано')
    } catch (e: any) {
      toast.error(e?.message || 'Не удалось получить план проведения')
    } finally {
      setUploading(false)
    }
  }

  const goToMissingDoc = (req: any) => {
    toast.info(`Загрузите: ${req.label}`)
    setFile(null)
    setStep('select')
  }

  // ── RENDER ──

  const stepOrder: Step[] = ['select', 'upload', 'ocr', 'analyze', 'deal', 'deal_created', 'done']

  const renderStepIndicator = () => (
    <div className="flex items-center gap-0 mb-8 bg-white rounded-xl border p-3">
      {stepOrder.map((s, i) => {
        const currentIdx = stepOrder.indexOf(step)
        const isDone = stepOrder.indexOf(s) < currentIdx
        const isActive = s === step
        return (
          <div key={s} className="flex items-center flex-1">
            <div className={`flex items-center gap-1.5 text-xs ${
              isActive ? 'text-blue-700 font-semibold' : isDone ? 'text-green-600' : 'text-gray-400'
            }`}>
              <span className={`w-6 h-6 rounded-full flex items-center justify-center text-[11px] font-bold ${
                isDone ? 'bg-green-100 text-green-700' :
                isActive ? 'bg-blue-100 text-blue-700' : 'bg-gray-100 text-gray-400'
              }`}>
                {isDone ? '✓' : i + 1}
              </span>
              <span className="hidden sm:inline">{STEP_LABELS[s]}</span>
            </div>
            {i < stepOrder.length - 1 && (
              <div className={`flex-1 h-px mx-2 ${isDone ? 'bg-green-300' : 'bg-gray-200'}`} />
            )}
          </div>
        )
      })}
    </div>
  )

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto bg-gray-50">
        <h1 className="text-2xl font-bold mb-2">📄 Импорт документов</h1>
        <p className="text-sm text-gray-500 mb-6">Загрузите документ — OCR распознает, система определит контекст сделки</p>

        {renderStepIndicator()}

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2 space-y-6">
            {/* ── Upload Panel ── */}
            {step === 'select' && (
              <div className="bg-white rounded-xl border p-6">
                <h2 className="text-lg font-semibold mb-4">Загрузить документ</h2>

                <div className="mb-4">
                  <label className="block text-sm font-medium text-gray-700 mb-1">Компания</label>
                  <select value={companyId} onChange={e => setCompanyId(e.target.value)}
                    className="w-full border rounded-lg px-3 py-2 text-sm bg-white">
                    {companies.map(c => (
                      <option key={c.id} value={c.id}>{c.name} ({c.inn})</option>
                    ))}
                  </select>
                </div>

                      {error && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-4 mb-4">
          <div className="flex items-start gap-3">
            <span className="text-xl">⚠️</span>
            <div>
              <p className="font-medium text-red-800">Ошибка обработки</p>
              <p className="text-sm text-red-600 mt-1">{error}</p>
              <button
                onClick={() => setError(null)}
                className="text-sm text-red-500 underline mt-2"
              >
                Закрыть
              </button>
            </div>
          </div>
        </div>
      )}
<div className={`border-2 border-dashed rounded-xl p-8 text-center transition-colors cursor-pointer
                  ${dragOver ? 'border-blue-500 bg-blue-50' : 'border-gray-300 hover:border-blue-400'}`}
                  onDragOver={e => { e.preventDefault(); setDragOver(true) }}
                  onDragLeave={() => setDragOver(false)}
                  onDrop={handleDrop}
                  onClick={() => document.getElementById('file-input')?.click()}>
                  <input id="file-input" type="file"
                    accept=".pdf,.jpg,.jpeg,.png,.webp,.doc,.docx,.xls,.xlsx,.txt,.csv,.md,.log"
                    className="hidden"
                    onChange={e => setFile(e.target.files?.[0] || null)} />
                  <div className="text-4xl mb-2">📤</div>
                  <p className="text-gray-600 text-sm mb-2">
                    {file ? file.name : 'Перетащите файл или нажмите для выбора'}
                  </p>
                  {file && <p className="text-xs text-gray-400">{(file.size / 1024 / 1024).toFixed(2)} MB · {ext}</p>}
                  {!isSupported && file && <p className="text-xs text-red-500 mt-1">Формат не поддерживается</p>}
                </div>

                <button onClick={doUpload}
                  disabled={!file || !companyId || !isSupported}
                  className="mt-4 w-full px-4 py-2.5 bg-blue-600 text-white rounded-lg text-sm font-medium
                    disabled:opacity-50 disabled:cursor-not-allowed hover:bg-blue-700 transition-colors">
                  📤 Загрузить и распознать
                </button>
              </div>
            )}

            {/* ── Progress during processing ── */}
            {(step === 'upload' || step === 'ocr' || step === 'analyze') && (
              <div className="bg-white rounded-xl border p-12 text-center">
                <div className="text-5xl mb-4 animate-pulse">{STEP_ICONS[step]}</div>
                <h3 className="text-lg font-semibold mb-2">{STEP_LABELS[step]}</h3>
                <div className="flex items-center justify-center gap-2 text-sm text-gray-500">
                  <span className="w-4 h-4 border-2 border-blue-500 border-t-transparent rounded-full animate-spin inline-block" />
                  {step === 'upload' && 'Загрузка файла на сервер...'}
                  {step === 'ocr' && 'Распознавание текста через OCR (до 30 сек)...'}
                  {step === 'analyze' && 'Анализ документа и определение контекста...'}
                </div>
                {ocrJobId && step === 'ocr' && (
                  <p className="text-xs text-gray-400 mt-2">Job ID: {ocrJobId.slice(0, 8)}...</p>
                )}
              </div>
            )}

            {/* ── Deal Context ── */}
            {step === 'deal' && analysis && (
              <div className="space-y-4">
                {/* Recognition result card */}
                {result && (
                  <div className="bg-white rounded-xl border p-6">
                    <h2 className="text-lg font-semibold mb-4">✅ Распознано</h2>
                    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 text-sm">
                      <div className="bg-gray-50 p-3 rounded-lg">
                        <span className="text-xs text-gray-500">Тип</span>
                        <p className="font-semibold mt-0.5">{analysis.currentDocLabel}</p>
                      </div>
                      <div className="bg-gray-50 p-3 rounded-lg">
                        <span className="text-xs text-gray-500">Точность</span>
                        <p className="font-semibold mt-0.5">{Math.round((result.confidence || 0) * 100)}%</p>
                      </div>
                      {analysis.mainAmount > 0 && (
                        <div className="bg-gray-50 p-3 rounded-lg">
                          <span className="text-xs text-gray-500">Сумма</span>
                          <p className="font-semibold mt-0.5">{analysis.mainAmount.toLocaleString('ru-RU')} ₽</p>
                        </div>
                      )}
                      {analysis.inn && (
                        <div className="bg-gray-50 p-3 rounded-lg">
                          <span className="text-xs text-gray-500">ИНН</span>
                          <p className="font-semibold mt-0.5 font-mono">{analysis.inn}</p>
                        </div>
                      )}
                    </div>
                    {result.extracted_text_preview && (
                      <pre className="text-xs bg-gray-50 p-3 rounded-lg mt-4 overflow-auto max-h-28 whitespace-pre-wrap">
                        {result.extracted_text_preview}
                      </pre>
                    )}
                  </div>
                )}

                {/* Deal card */}
                <div className="bg-gradient-to-br from-blue-50 to-indigo-50 rounded-xl border border-blue-200 p-6">
                  <div className="flex items-center gap-3 mb-4">
                    <span className="text-2xl">{isStatement ? '🏦' : pendingDeal ? '📎' : analysis.isNewDeal ? '🆕' : '📋'}</span>
                    <div>
                      <h2 className="text-lg font-semibold">
                        {isStatement
                          ? 'Выписка по счёту'
                          : pendingDeal
                            ? 'Привязка к сделке'
                            : analysis.isNewDeal
                              ? 'Новая сделка'
                              : 'Существующая сделка'}
                      </h2>
                      <p className="text-sm text-gray-600">
                        {isStatement
                          ? `Операций в файле: ${num(result?.statement?.operations || 0)} · сделка не создаётся`
                          : `Тип: ${analysis.dealTypeLabel} · Этап: ${analysis.suggestedStage}`}
                      </p>
                    </div>
                  </div>

                  {analysis.counterparty && (
                    <div className="text-sm text-gray-700 mb-3">
                      Контрагент: <span className="font-medium">{analysis.counterparty}</span>
                    </div>
                  )}

                  {/* Missing documents — existing step */}
                  {analysis.stillMissing?.length > 0 && (
                    <div className="mt-4">
                      <h3 className="text-sm font-semibold text-gray-700 mb-2">Не хватает документов:</h3>
                      <div className="flex flex-wrap gap-2">
                        {analysis.stillMissing.map((doc: string, i: number) => (
                          <button key={i} onClick={() => goToMissingDoc({label: doc})}
                            className="px-3 py-1.5 bg-white border border-dashed border-gray-300 rounded-lg text-xs
                              hover:border-blue-400 hover:text-blue-600 transition-colors cursor-pointer">
                            + {doc}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Что даёт подтверждение выписки: проводки, привязка, черновики */}
                  {isStatement && (
                    <div className="rounded-lg border border-blue-200 bg-white/60 p-3 text-xs text-gray-700">
                      <p className="font-medium mb-1">Что будет сделано при подтверждении:</p>
                      <ul className="space-y-0.5 list-disc list-inside">
                        <li>каждая операция станет проводкой в журнале (счёт 51 ↔ 60/62/76);</li>
                        <li>платежи привязываются к сделкам по договору и сумме, если сделка найдена;</li>
                        <li>черновики сделок создаются только если это включено в настройках;</li>
                        <li>сделка для самой выписки не создаётся — это не документ сделки.</li>
                      </ul>
                      <p className="mt-2 text-[11px] text-gray-500">
                        Оператор может поправить строки до проведения — они сохраняются в документе.
                      </p>
                    </div>
                  )}

                  {statementPreview && (
                    <div className="mt-3 rounded-lg border bg-white p-3">
                      <p className="text-sm font-medium">
                        План проведения: {num(statementPreview.transactions || 0)} операций
                        {statementPreview.posted !== undefined
                          ? ` · к записи ${num(statementPreview.posted)}`
                          : ''}
                      </p>
                      <p className="text-[11px] text-muted-foreground">
                        Ничего не записано — это предпросмотр. Первые строки и счета проводок:
                      </p>
                      <table className="mt-2 w-full text-xs">
                        <thead className="text-muted-foreground">
                          <tr>
                            <th className="py-1 text-left font-medium">Дата</th>
                            <th className="py-1 text-left font-medium">Контрагент</th>
                            <th className="py-1 text-left font-medium">Направление</th>
                            <th className="py-1 text-right font-medium">Сумма</th>
                            <th className="py-1 text-left font-medium">Счета</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(statementPreview.preview?.plan || []).slice(0, 10).map((row: any, i: number) => (
                            <tr key={i} className="border-t">
                              <td className="py-1 whitespace-nowrap">{date(row.date)}</td>
                              <td className="py-1 max-w-[16rem] truncate" title={row.counterparty}>{row.counterparty}</td>
                              <td className="py-1">{row.direction === 'IN' ? 'приход' : 'расход'}</td>
                              <td className="py-1 text-right whitespace-nowrap">{money(Number(row.amount))}</td>
                              <td className="py-1 font-mono text-[11px]">{row.debit} / {row.credit}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {(statementPreview.preview?.plan || []).length > 10 && (
                        <p className="mt-1 text-[11px] text-muted-foreground">
                          Показаны первые 10 из {num((statementPreview.preview?.plan || []).length)}.
                        </p>
                      )}
                    </div>
                  )}

                  {statementResult && (
                    <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm">
                      <p className="font-medium text-emerald-900">Выписка проведена</p>
                      <ul className="mt-1 space-y-0.5 text-xs text-emerald-900">
                        <li>Проведено операций: {num(statementResult.posted ?? 0)}</li>
                        {statementResult.deals_linked > 0 && (
                          <li>Привязано к сделкам: {num(statementResult.deals_linked)}</li>
                        )}
                        {statementResult.drafts_created > 0 && (
                          <li>Создано черновиков сделок: {num(statementResult.drafts_created)}</li>
                        )}
                        {statementResult.skipped > 0 && (
                          <li>Пропущено строк: {num(statementResult.skipped)}</li>
                        )}
                      </ul>
                      {(statementResult.errors || []).slice(0, 3).map((e: string, i: number) => (
                        <p key={i} className="mt-1 text-[11px] text-amber-700">{e}</p>
                      ))}
                      <div className="mt-2 flex gap-3 text-xs">
                        <a href="/ledger/entries" className="text-blue-700 hover:underline">Журнал проводок →</a>
                        <a href="/reconciliation/runs" className="text-blue-700 hover:underline">Сверка →</a>
                      </div>
                    </div>
                  )}

                  {/* Stage selector — у выписки этапов сделки нет */}
                  {!isStatement && (
                  <div className="mt-4">
                    <h3 className="text-sm font-semibold text-gray-700 mb-2">Этап сделки:</h3>
                    <div className="flex flex-wrap gap-1.5">
                      {analysis.stages.map((stageName: string) => (
                        <button key={stageName}
                          onClick={() => setDealStep(stageName)}
                          className={`px-2.5 py-1 rounded-lg text-xs border transition-colors ${
                            (dealStep || analysis.suggestedStage) === stageName
                              ? 'bg-blue-600 text-white border-blue-600'
                              : 'bg-white text-gray-600 border-gray-200 hover:border-blue-300'
                          }`}>
                          {stageName}
                        </button>
                      ))}
                    </div>
                  </div>
                  )}

                  {/* Resolution info */}
                  {result.resolution && analysis && (
                    <div className={`mt-4 p-3 rounded-lg border ${
                      result.resolution.decision === 'auto_attach' ? 'bg-emerald-50 border-emerald-200' :
                      result.resolution.decision === 'review_required' ? 'bg-amber-50 border-amber-200' :
                      pendingDeal ? 'bg-blue-50 border-blue-200' : 
                      'bg-gray-50 border-gray-200'
                    }`}>
                      <div className="flex items-center gap-2">
                        {pendingDeal ? <span className="text-lg">📎</span> :
                         result.resolution.decision === 'auto_attach' ? <span className="text-lg">🔗</span> :
                         result.resolution.decision === 'review_required' ? <span className="text-lg">⚠️</span> :
                         <span className="text-lg">🆕</span>}
                        <div className="text-xs">
                          {pendingDeal ? (
                            <div>
                              <p className="font-medium text-blue-800">
                                📎 Документ будет добавлен в сделку {pendingDealLabel}
                              </p>
                              <p className="text-gray-500 mt-0.5">
                                {pendingDealInfo?.property_id
                                  ? 'Сделка уже существует: новая не создаётся, документ только прикрепляется.'
                                  : 'Сделка уже существует — документ будет прикреплён к ней.'}
                              </p>
                            </div>
                          ) : result.resolution.decision === 'auto_attach' ? (
                            <p className="font-medium text-emerald-800">
                              ✅ Документ соответствует сделке ({result.resolution.score}%)
                            </p>
                          ) : result.resolution.decision === 'review_required' ? (
                            <p className="font-medium text-amber-800">
                              ⚠ Найдено {result.resolution.candidate_count} похожих сделок
                            </p>
                          ) : (
                            <p className="font-medium text-gray-600">
                              🆕 Документ не соответствует существующим сделкам
                            </p>
                          )}
                          {!pendingDeal && result.resolution.evidence?.slice(0, 3).map((e: any, i: number) => (
                            <p key={i} className="text-gray-500 mt-0.5">
                              {e.matched ? '✓' : '✗'} {e.field}: {e.weight}%
                            </p>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Выписка по счёту (обмен 1С): строки операций из файла */}
                  {result?.statement?.rows?.length > 0 && (
                    <div className="mb-4 rounded-lg border overflow-hidden">
                      <div className="flex items-center justify-between bg-slate-50 px-3 py-2">
                        <p className="text-sm font-medium">
                          Выписка по счёту: {num(result.statement.operations)} операций
                        </p>
                        {result.analysis?.account_number && (
                          <p className="text-xs text-muted-foreground">
                            счёт {result.analysis.account_number}
                            {result.analysis.period_from && result.analysis.period_to
                              ? ` · ${date(result.analysis.period_from)} — ${date(result.analysis.period_to)}`
                              : ''}
                          </p>
                        )}
                      </div>
                      <table className="w-full text-xs">
                        <thead className="bg-white text-muted-foreground">
                          <tr>
                            <th className="px-3 py-1 text-left font-medium">Дата</th>
                            <th className="px-3 py-1 text-left font-medium">№</th>
                            <th className="px-3 py-1 text-left font-medium">Контрагент</th>
                            <th className="px-3 py-1 text-right font-medium">Приход</th>
                            <th className="px-3 py-1 text-right font-medium">Расход</th>
                          </tr>
                        </thead>
                        <tbody>
                          {result.statement.rows.slice(0, 20).map((row: any, i: number) => (
                            <tr key={i} className="border-t">
                              <td className="px-3 py-1 whitespace-nowrap">{date(row.operation_date)}</td>
                              <td className="px-3 py-1 whitespace-nowrap">{row.document_number}</td>
                              <td className="px-3 py-1 max-w-[22rem] truncate" title={row.purpose}>
                                {row.counterparty}
                              </td>
                              <td className="px-3 py-1 text-right whitespace-nowrap">
                                {Number(row.credit) > 0 ? money(Number(row.credit)) : ''}
                              </td>
                              <td className="px-3 py-1 text-right whitespace-nowrap">
                                {Number(row.debit) > 0 ? money(Number(row.debit)) : ''}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {result.statement.rows.length > 20 && (
                        <p className="px-3 py-2 text-[11px] text-muted-foreground">
                          Показаны первые 20 из {num(result.statement.rows.length)} — файл сохранён целиком.
                        </p>
                      )}
                    </div>
                  )}

                  {/* Выписка об объекте: что изменилось в карточке */}
                  {extractResult && (
                    <div className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm">
                      <p className="font-medium text-emerald-900">Объект обновлён по документу</p>
                      <ul className="mt-1 space-y-0.5 text-xs text-emerald-900">
                        {extractResult.deal_id && (
                          <li>
                            Документ прикреплён к сделке{' '}
                            {extractResult.deal_number || extractResult.deal_id.slice(0, 8)}
                          </li>
                        )}
                        {Object.entries(extractResult.property_updates || {}).map(([field, change]: any) => (
                          <li key={field}>
                            {PROPERTY_FIELD_LABELS[field] || field}: {String(change?.from ?? '—')}
                            {' → '}
                            {String(change?.to ?? '—')}
                          </li>
                        ))}
                        {extractResult.rights_added > 0 && (
                          <li>Добавлено правообладателей: {extractResult.rights_added}</li>
                        )}
                        {extractResult.extracted?.registration_date && (
                          <li>Дата регистрации права: {extractResult.extracted.registration_date}</li>
                        )}
                        {extractResult.extracted?.cadastral_value && (
                          <li>Кадастровая стоимость: {money(Number(extractResult.extracted.cadastral_value))}</li>
                        )}
                        {extractResult.extracted?.encumbrances?.length > 0 && (
                          <li>Обременения: {extractResult.extracted.encumbrances.join('; ')}</li>
                        )}
                      </ul>
                      {(extractResult.warnings || []).map((w: string) => (
                        <p key={w} className="mt-1 text-[11px] text-amber-700">{w}</p>
                      ))}
                    </div>
                  )}

                  {/* Исполнение документа — галочки учитываются при нажатии «Создать сделку» */}
                  {!pendingDeal && analysis?.document_type !== 'egrn' && !isStatement && (
                    <div className="mb-3 rounded-lg border border-gray-200 bg-gray-50 p-3">
                      <div className="text-[10px] uppercase tracking-wide text-gray-500 mb-1">
                        Документ подписан?
                      </div>
                      <div className="flex flex-wrap gap-3 text-xs">
                        <label className="flex items-center gap-1.5 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={signature === true}
                            onChange={(e) => setSignature(e.target.checked)}
                          />
                          <span>Договор подписан</span>
                        </label>
                        <label className="flex items-center gap-1.5 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={transferred === true}
                            onChange={(e) => setTransferred(e.target.checked)}
                          />
                          <span>Объект передан по акту</span>
                        </label>
                      </div>
                      {signature === null && (
                        <p className="text-[10px] text-amber-600 mt-1">
                          Отметьте, подписан ли документ — от этого зависит статус сделки
                        </p>
                      )}
                    </div>
                  )}

                  {/* Action buttons */}
                  <div className="flex gap-3 mt-4">
                    {isStatement && !statementResult && (
                      <button onClick={previewStatement} disabled={uploading}
                        className="px-4 py-2.5 bg-white border border-blue-300 text-blue-700 rounded-lg text-sm font-medium hover:bg-blue-50 disabled:opacity-50">
                        🔍 Предпросмотр проведения
                      </button>
                    )}
                    {(!pendingDeal) ? (
                      <button onClick={() => goToDeal()} disabled={uploading || (isStatement && !!statementResult)}
                        className="flex-1 px-4 py-2.5 bg-blue-600 text-white rounded-lg text-sm font-medium hover:bg-blue-700 disabled:opacity-50">
                        {uploading
                          ? 'Применяю...'
                          : analysis?.document_type === 'egrn'
                            ? '🏠 Применить к объекту'
                            : isStatement
                              ? statementResult
                                ? '✅ Выписка проведена'
                                : '🏦 Подтвердить и провести выписку'
                              : '📋 Создать сделку'}
                      </button>
                    ) : (
                      <button onClick={() => goToDeal()} disabled={uploading}
                        className="flex-1 px-4 py-2.5 bg-emerald-600 text-white rounded-lg text-sm font-medium hover:bg-emerald-700 disabled:opacity-50">
                        {uploading ? 'Привязка...' : `🔗 Добавить в сделку ${pendingDealLabel}`}
                      </button>
                    )}
                    <button onClick={() => { setFile(null); setStep('select') }}
                      className="px-4 py-2 border border-gray-300 rounded-lg text-sm hover:bg-gray-50">
                      + Загрузить ещё
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* ── Deal Created ── */}
            {step === 'deal_created' && dealResult && (
              <div className="space-y-4">
                <div className="bg-gradient-to-br from-green-50 to-emerald-50 rounded-xl border border-green-200 p-6">
                  <div className="flex items-center gap-3 mb-4">
                    <span className="text-3xl">✅</span>
                    <div>
                      <h2 className="text-lg font-semibold">
                        {dealResult.action === 'attach_to_deal'
                          ? `Документ привязан к сделке${dealResult.deal_number ? ` ${dealResult.deal_number}` : ''}`
                          : 'Сделка создана'}
                      </h2>
                      <p className="text-sm text-gray-600">
                        {dealResult.action === 'attach_to_deal'
                          ? 'Сделка уже существовала — создана не была, документ добавлен к ней.'
                          : dealResult.deal_title?.slice(0, 80)}
                      </p>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-sm">
                    <div className="bg-white p-3 rounded-lg">
                      <span className="text-xs text-gray-500">Тип сделки</span>
                      <p className="font-semibold mt-0.5">{DEAL_TYPE_LABELS[dealResult.deal_type] || dealResult.deal_type}</p>
                    </div>
                    <div className="bg-white p-3 rounded-lg">
                      <span className="text-xs text-gray-500">Учётное назначение</span>
                      <p className="font-semibold mt-0.5">{dealResult.accounting_intent === 'postable' ? '📊 Подлежит проводке' : '📋 Только учёт'}</p>
                    </div>
                    {dealResult.price > 0 && (
                      <div className="bg-white p-3 rounded-lg">
                        <span className="text-xs text-gray-500">Сумма</span>
                        <p className="font-semibold mt-0.5">{dealResult.price.toLocaleString('ru-RU')} ₽</p>
                      </div>
                    )}
                    <div className="bg-white p-3 rounded-lg">
                      <span className="text-xs text-gray-500">Статус</span>
                      <p className={`font-semibold mt-0.5 ${dealResult.deal_stage === 'DRAFT' ? 'text-gray-500' : 'text-green-600'}`}>
                        {DEAL_STAGE_LABELS[dealResult.deal_stage] || dealResult.deal_stage || 'Кандидат в сделки'}
                      </p>
                    </div>
                  </div>

                  {/* Confidence level indicator */}
                  {dealResult.confidence_level && (
                    <div className="mt-3 text-xs">
                      <span className={`inline-block px-2 py-0.5 rounded-full ${
                        dealResult.confidence_level === 'auto_promote' ? 'bg-green-100 text-green-700' :
                        dealResult.confidence_level === 'review_required' ? 'bg-yellow-100 text-yellow-700' :
                        'bg-red-100 text-red-700'
                      }`}>
                        {dealResult.confidence_level === 'auto_promote' ? '✓ Автоматическое продвижение' :
                         dealResult.confidence_level === 'review_required' ? '⚠ Требует подтверждения' :
                         '✗ Ручная классификация'}
                      </span>
                    </div>
                  )}

                  {/* Received docs */}
                  <div className="mt-4">
                    <h3 className="text-sm font-semibold text-green-700 mb-2">✅ Получено:</h3>
                    <div className="flex flex-wrap gap-2">
                      {dealResult.document_requirements?.filter((r: any) => r.status === 'verified').map((r: any, i: number) => (
                        <span key={i} className="px-3 py-1.5 bg-green-50 border border-green-200 rounded-lg text-xs text-green-700">
                          ✓ {r.label}
                        </span>
                      ))}
                      {(!dealResult.document_requirements || dealResult.document_requirements.filter((r: any) => r.status === 'verified').length === 0) && (
                        <span className="text-xs text-gray-400">(основной документ)</span>
                      )}
                    </div>
                  </div>

                  {/* Missing docs */}
                  {dealResult.missing_count > 0 && (
                    <div className="mt-4">
                      <h3 className="text-sm font-semibold text-amber-700 mb-2">⏳ Требуется:</h3>
                      <div className="flex flex-wrap gap-2">
                        {dealResult.document_requirements?.filter((r: any) => r.status !== 'verified').map((r: any, i: number) => (
                          <button key={i} onClick={() => goToMissingDoc(r)}
                            className={`px-3 py-1.5 border rounded-lg text-xs transition-colors cursor-pointer ${
                              r.is_required
                                ? 'bg-white border-dashed border-amber-300 hover:border-blue-400 hover:text-blue-600'
                                : 'bg-gray-50 border-gray-200 text-gray-400 hover:border-blue-300'
                            }`}>
                            {r.is_required ? '+ ' : '○ '}{r.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Accounting intent */}
                  {dealResult.accounting_intent && (
                    <div className="mt-3 text-xs text-gray-500">
                      Учётное назначение: {' '}
                      <span className={`font-medium ${dealResult.accounting_intent === 'postable' ? 'text-blue-600' : 'text-gray-600'}`}>
                        {dealResult.accounting_intent === 'postable' ? 'Подлежит проводке' : 'Только учёт'}
                      </span>
                    </div>
                  )}

                  <div className="flex gap-3 mt-6">
                    <button onClick={() => router.push(`/deals/${dealResult.deal_id}`)}
                      className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm font-medium hover:bg-blue-700">
                      📋 Открыть сделку
                    </button>
                    <button onClick={() => { 
                      const d = dealResult?.deal_id
                      setFile(null); setResult(null); setAnalysis(null); 
                      if (d) { setPendingDeal(d); pendingDealRef.current = d }
                      setDealResult(null)
                      setStep('select') 
                    }}
                      className="px-4 py-2 border border-gray-300 rounded-lg text-sm hover:bg-gray-50">
                      + Загрузить ещё документ к сделке
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* ── Sidebar ── */}
          <div className="space-y-6">
            <div className="bg-white rounded-xl border p-6 space-y-3">
              <h2 className="text-lg font-semibold">📋 Текущая инструкция</h2>
              <ol className="text-sm space-y-2.5 text-gray-600 list-decimal pl-4">
                <li>Загрузите файл (PDF, JPG, DOCX, XLSX, TXT).</li>
                <li>OCR (Tesseract, rus+eng) распознаёт текст.</li>
                <li>
                  Модель{' '}
                  <code className="text-[11px] bg-gray-100 rounded px-1">
                    {postOcrConfig?.model || '—'}
                  </code>{' '}
                  разбирает текст в JSON: тип, стороны, реквизиты, суммы, обязанности, маршрут.
                </li>
                <li>Проверьте данные и подтвердите — сделка создаётся или документ привязывается.</li>
              </ol>

              {postOcrConfig && (
                <div className="rounded-lg border bg-gray-50 p-3 text-xs text-gray-600 space-y-1">
                  <p className="font-semibold text-gray-800">Настройки разбора (текущие)</p>
                  <p className="break-all">
                    адрес:{' '}
                    <code className="text-[11px]">{postOcrConfig.endpoint || '—'}</code>
                  </p>
                  <p>
                    температура: {postOcrConfig.temperature ?? '—'} · max_tokens:{' '}
                    {postOcrConfig.max_tokens ?? '—'} · таймаут: {postOcrConfig.timeout_s ?? '—'} с
                  </p>
                  <p>ИИ-этап: {postOcrConfig.enabled ? 'включён' : 'выключен'}</p>
                </div>
              )}

              {analysisPrompt && (
                <div className="text-xs">
                  <button
                    type="button"
                    onClick={() => setPromptOpen((v) => !v)}
                    className="text-blue-600 hover:underline"
                  >
                    {promptOpen ? '▾ Скрыть промт' : '▸ Показать промт'} ({analysisPrompt.length} симв.)
                  </button>
                  {promptOpen && (
                    <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg border bg-gray-50 p-2 text-[10px] leading-relaxed">
                      {analysisPrompt}
                    </pre>
                  )}
                </div>
              )}
            </div>

            {result && (
              <div className="bg-white rounded-xl border p-4 space-y-1 text-xs text-gray-600">
                <h3 className="text-sm font-semibold text-gray-800 mb-1">📊 Факт анализа</h3>
                <p className="break-all">
                  ID: <code className="text-[10px]">{result.job_id || '—'}</code>
                </p>
                <p>
                  модель: <code className="text-[11px]">{result.analysis?.model || '—'}</code>
                  {result.analysis?.analysis_mode && (
                    <> · режим: {result.analysis.analysis_mode === 'llm' ? 'модель' : 'только якоря'}</>
                  )}
                </p>
                {result.analysis?.latency_ms > 0 && (
                  <p>
                    время: {(result.analysis.latency_ms / 1000).toFixed(1)} с
                    {result.analysis.llm_ms > 0 && (
                      <> · LLM: {(result.analysis.llm_ms / 1000).toFixed(1)} с</>
                    )}
                  </p>
                )}
                {result.analysis?.total_tokens > 0 && (
                  <p>
                    токены: {result.analysis.prompt_tokens} + {result.analysis.completion_tokens} ={' '}
                    {result.analysis.total_tokens}
                    {result.analysis.llm_ms > 0 && result.analysis.completion_tokens > 0 && (
                      <>
                        {' '}· скорость:{' '}
                        {(result.analysis.completion_tokens / (result.analysis.llm_ms / 1000)).toFixed(1)}{' '}
                        ток/с
                      </>
                    )}
                  </p>
                )}
                {analysis && (
                  <p className="text-green-700 pt-1">
                    ✅ {analysis.currentDocLabel} — {analysis.dealTypeLabel}
                  </p>
                )}
              </div>
            )}
          </div>
        </div>
        {/* Полные данные, извлечённые из документа: показываем на шаге сделки и после создания */}
        {(step === 'deal' || step === 'deal_created') && result?.analysis && (
          <div className="mt-6">
            <DocumentDataPanel job={result} />
          </div>
        )}
      </main>

      {askSignature && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-2xl border border-gray-200">
            <div className="flex items-start gap-2">
              <span className="text-yellow-500">⚠️</span>
              <h3 className="text-base font-semibold">Документ подписан?</h3>
            </div>
            <p className="mt-2 text-sm text-gray-600">
              Отметьте, подписан ли документ. Это влияет на статус сделки.
            </p>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                className="flex-1 min-w-[120px] rounded-lg border px-4 py-2 text-sm text-gray-700 bg-gray-50"
                onClick={() => { setAskSignature(null); setSignature(false); goToDeal(false) }}
              >
                Не подписан — черновик
              </button>
              <button
                className="flex-1 min-w-[120px] rounded-lg bg-blue-600 px-4 py-2 text-sm text-white font-medium"
                onClick={() => { setAskSignature(null); setSignature(true); goToDeal(true) }}
              >
                Подписан
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Полные данные, извлечённые из документа ───────────────────────────────
// Показываем всё, что вернул анализ после OCR: реквизиты документа, стороны,
// организации, объект, суммы, обязанности, ключевые даты, предупреждения и
// итог применения (создана/привязана сделка). Сырой JSON — в раскрывающемся
// блоке, чтобы можно было сверить спорное поле.

// Подписи — из общего словаря (lib/i18n/codes.ts): страница и карточка сделки
// больше не расходятся.
const DOC_TYPE_LABELS: Record<string, string> = DOCUMENT_TYPE

const PERSON_ROLE_LABELS: Record<string, string> = PARTY_ROLE

const OBLIGATION_KIND_LABELS: Record<string, string> = {
  payment: 'Оплата',
  deposit: 'Задаток (аванс)',
  registration: 'Государственная регистрация',
  handover: 'Передача по акту',
  transfer: 'Передача по акту',
  deregistration: 'Снятие с учёта',
  utilities: 'Коммунальные платежи',
  notary: 'Нотариальное удостоверение',
  tax: 'Налог',
  other: 'Прочее',
}

const TAX_KIND_LABELS: Record<string, string> = {
  vat: 'НДС',
  vat_agent: 'НДС налогового агента',
  vat_seller: 'НДС продавца',
  vat_exempt: 'НДС не облагается',
  vat_zero: 'НДС 0 %',
  usn: 'УСН',
  lease: 'Аренда',
  ndfl: 'НДФЛ',
  profit_tax: 'Налог на прибыль',
  property_tax: 'Налог на имущество',
  land_tax: 'Земельный налог',
  transport_tax: 'Транспортный налог',
  duty: 'Госпошлина',
  other: 'Иной налог',
}

const KEY_DATE_LABELS: Record<string, string> = {
  contract_date: 'Подписание договора',
  signing_date: 'Подписание договора',
  payment_deadline: 'Срок оплаты',
  transfer_deadline: 'Срок передачи объекта',
  registration_deadline: 'Срок регистрации права',
  deregistration_deadline: 'Срок снятия с учёта',
}

const AMOUNT_KIND_LABELS: Record<string, string> = {
  price: 'Цена договора',
  total: 'Итого по договору',
  deposit: 'Задаток (аванс)',
  advance: 'Аванс',
  remainder: 'Остаток к оплате',
  rent: 'Арендная плата',
  vat: 'НДС',
  deposit_rent: 'Обеспечительный платёж',
  penalty: 'Неустойка (штраф)',
}

const APPLY_ACTION_LABELS: Record<string, string> = {
  create_deal: 'создание сделки',
  attach_to_deal: 'прикрепление к существующей сделке',
  review: 'отправлено на проверку человеком',
  off: 'применение выключено настройкой',
  dry_run: 'только план, без записи',
  none: 'ничего не сделано',
}

const APPLY_REASON_LABELS: Record<string, string> = {
  mode_off: 'применение выключено настройкой',
  resolved_existing_deal: 'найдена существующая сделка',
  no_deal_match: 'сделка не найдена',
  low_confidence: 'низкая уверенность разбора',
  property_unresolved: 'объект не найден в базе',
  price_unresolved: 'цена не найдена в документе',
  parties_missing: 'не найдены стороны сделки',
  auto_create_disabled: 'автосоздание сделки выключено настройкой',
  manual_review_required: 'документ требует проверки человеком',
}

const WARNING_LABELS: Record<string, string> = {
  text_truncated_for_model: 'текст документа обрезан перед отправкой модели',
  llm_timeout: 'модель не ответила вовремя — разбор по шаблонам',
  llm_disabled: 'ИИ-этап выключен настройкой — разбор по шаблонам',
  manual_review_required: 'документ требует проверки человеком',
}

const ROUTING_ACTION_LABELS: Record<string, string> = {
  match_deal: 'Найти сделку',
  create_deal: 'Создать сделку',
  update_client: 'Привязать стороны к карточкам',
  update_property: 'Обновить карточку объекта',
  attach_document: 'Приложить документ',
  attach_contract: 'Приложить договор',
  create_accounting_schedule: 'Сформировать график платежей',
  verify_ownership: 'Сверить правообладателя',
  update_client_identity: 'Обновить паспортные данные',
  verify_identity: 'Сверить личность',
  verify_representative: 'Проверить полномочия',
  close_deal_stage: 'Отметить передачу объекта',
  record_payment: 'Учесть платёж',
  create_accounting_posting: 'Сделать проводку',
  match_counterparty: 'Определить контрагента',
  manual_review: 'Проверить вручную',
  record_analysis: 'Сохранить результат разбора',
}

const ROUTING_TARGET_LABELS: Record<string, string> = {
  deal: 'сделка',
  client: 'клиент',
  property: 'объект',
  accounting: 'бухгалтерия',
  review: 'проверка человеком',
  audit: 'аудит',
}

const REVIEW_STATE_LABELS: Record<string, string> = {
  auto: 'можно применить автоматически',
  manual: 'нужна проверка человеком',
  blocked: 'применение заблокировано',
}

const FIELD_NAME_LABELS: Record<string, string> = {
  number: 'Номер документа',
  date: 'Дата документа',
  title: 'Название',
  place: 'Место',
  type: 'Тип документа',
  amounts: 'Суммы',
  amount: 'Сумма',
  persons: 'Физические лица',
  organizations: 'Организации',
  obligations: 'Обязанности',
  key_dates: 'Ключевые даты',
  property: 'Объект',
  cadastral_number: 'Кадастровый номер',
  address: 'Адрес',
  area: 'Площадь',
  inn: 'ИНН',
  ogrn: 'ОГРН',
  snils: 'СНИЛС',
  passport: 'Паспорт',
  full_name: 'ФИО',
  phone: 'Телефон',
  email: 'Электронная почта',
  price: 'Цена',
  currency: 'Валюта',
  vat: 'НДС',
  deadline_date: 'Срок',
  deadline_days: 'Срок, дней',
  confidence: 'Уверенность',
  review_state: 'Решение о применении',
}

/** Код предупреждения с деталью — по-русски; незнакомый код показывается как есть. */
const warningText = (raw: string) => {
  const [code, ...rest] = String(raw).split(':')
  const detail = rest.join(':').trim()
  const label = WARNING_LABELS[code.trim()]
  if (label) return detail ? `${label} (${detail})` : label
  if (code.trim().startsWith('llm_unavailable')) return 'модель недоступна — разбор по шаблонам'
  return raw
}

const fmtMoney = (value: unknown) => {
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n) || n === 0) return '—'
  return n.toLocaleString('ru-RU') + ' ₽'
}

const orDash = (value: unknown) => {
  const s = value === null || value === undefined ? '' : String(value).trim()
  return s || '—'
}

function Field({ label, value, mono }: { label: string; value: unknown; mono?: boolean }) {
  return (
    <div className="bg-white rounded-lg border p-2">
      <div className="text-[10px] uppercase tracking-wide text-gray-500">{label}</div>
      <div className={['text-sm mt-0.5 break-words', mono ? 'font-mono text-xs' : ''].join(' ')}>{orDash(value)}</div>
    </div>
  )
}

function DocumentDataPanel({
  job,
}: {
  job: any
}) {
  const a = job?.analysis
  if (!a) {
    return (
      <div className="bg-amber-50 border border-amber-200 rounded-xl p-4 text-sm text-amber-800">
        Анализ документа не получен — доступны только результаты OCR.
      </div>
    )
  }
  const persons: any[] = a.persons || []
  const orgs: any[] = a.organizations || []
  const props: any[] = a.properties || []
  const amounts: any[] = a.amounts || []
  const obligations: any[] = a.obligations || []
  const taxNotes: any[] = a.tax_notes || []
  const keyDates = Object.entries(a.key_dates || {}).filter(([, v]) => v)
  const our = a.our_participation as
    | {
        present?: boolean
        side?: string
        role?: string
        summary?: string
        participants?: Array<{ name?: string; role?: string; own_name?: string; matched_by?: string }>
        counterparties?: Array<{ name?: string; role?: string }>
      }
    | undefined
  const warnings: string[] = a.warnings || []
  const app = job?.application || {}

  return (
    <div className="bg-white rounded-xl border p-5 space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold">Данные из документа</h3>
          <p className="text-xs text-gray-500 mt-0.5">
            Режим анализа: {a.analysis_mode === 'llm' ? 'модель' : 'только якоря'} · роль: {orDash(job?.document_role)} · уверенность:{' '}
            {a.overall_confidence != null ? Math.round(Number(a.overall_confidence) * 100) + '%' : '—'}
          </p>
        </div>
        {a.routing?.review_state && (
          <span className={['text-xs px-2 py-1 rounded-full',
            a.routing.review_state === 'auto' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'].join(' ')}>
            {a.routing.review_state === 'auto' ? 'проверка не требуется' : 'нужна ручная проверка'}
          </span>
        )}
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <Field label="Тип" value={DOC_TYPE_LABELS[a.document_type] || a.document_type} />
        <Field label="Номер" value={a.number} mono />
        <Field label="Дата" value={a.date} />
        <Field label="Место" value={a.place} />
        {a.payment_deadline && <Field label="Срок оплаты" value={a.payment_deadline} />}
      </div>

      <p className="text-xs text-gray-500">
        Язык: {orDash(a.language)} · семейство: {orDash(a.document_family)} · схема: {orDash(a.schema_version)}
      </p>

      {a.title && <div className="text-sm text-gray-700">{a.title}</div>}

      {a.execution && (
        <section className="rounded-lg border p-3 bg-gray-50">
          <h4 className="text-sm font-semibold mb-1">Исполнение документа</h4>
          <p className="text-xs text-gray-700">
            Договор подписан: {a.execution.contract_signed === true ? 'да' : a.execution.contract_signed === false ? 'нет' : 'не определено'}
            {' · '}
            Объект передан по акту: {a.execution.transfer_completed === true ? 'да' : a.execution.transfer_completed === false ? 'нет' : 'не определено'}
          </p>
          {a.execution.evidence && (
            <p className="text-[11px] text-gray-500 mt-1 break-words">«{a.execution.evidence}»</p>
          )}
        </section>
      )}

      {our && (
        <section
          className={[
            'rounded-lg border p-3',
            our.present ? 'bg-emerald-50 border-emerald-200' : 'bg-gray-50',
          ].join(' ')}
        >
          <h4 className="text-sm font-semibold mb-1">Наше участие в документе</h4>
          <p className="text-xs text-gray-700">{our.summary || (our.present ? 'Наш участник найден' : 'Наше участие не найдено')}</p>
          {our.present && (
            <div className="mt-1.5 space-y-1 text-xs text-gray-700">
              {(our.participants || []).map((p, i) => (
                <div key={i}>
                  <span className="font-medium">{orDash(p.own_name || p.name)}</span>
                  {p.role ? ` — ${PERSON_ROLE_LABELS[p.role] || p.role}` : ''}
                  <span className="text-gray-500"> · в документе как «{orDash(p.name)}»</span>
                </div>
              ))}
              {our.counterparties && our.counterparties.length > 0 && (
                <div className="text-gray-600">
                  Вторая сторона: {our.counterparties.map((c) => `${orDash(c.name)} (${PERSON_ROLE_LABELS[c.role || ''] || orDash(c.role)})`).join(', ')}
                </div>
              )}
              <div className="text-[11px] text-gray-500">
                Наши участники не создаются клиентами и не попадают в контрагенты — они связаны со сделкой как наша сторона.
              </div>
            </div>
          )}
        </section>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <Field label="ID задачи" value={job?.job_id} mono />
        <Field label="Модель" value={a.model} mono />
        <Field label="Страниц" value={a.page_count || '—'} />
        <Field label="Символов" value={a.text_chars || '—'} />
        <Field label="Время анализа" value={a.latency_ms ? `${(a.latency_ms / 1000).toFixed(1)} с` : '—'} />
        <Field label="Время LLM" value={a.llm_ms ? `${(a.llm_ms / 1000).toFixed(1)} с` : '—'} />
        <Field
          label="Токены"
          value={
            a.total_tokens
              ? `${a.prompt_tokens} + ${a.completion_tokens} = ${a.total_tokens}`
              : '—'
          }
          mono
        />
        <Field
          label="Скорость"
          value={
            a.llm_ms > 0 && a.completion_tokens > 0
              ? `${(a.completion_tokens / (a.llm_ms / 1000)).toFixed(1)} ток/с`
              : '—'
          }
        />
      </div>

      {Array.isArray(a.routing?.steps) && a.routing.steps.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-1">Что делать дальше</h4>
          <p className="text-xs text-gray-600 mb-1">
            Решение: {REVIEW_STATE_LABELS[a.routing.review_state] || orDash(a.routing.review_state)}
          </p>
          <ul className="text-xs text-gray-700 list-disc pl-4 space-y-0.5">
            {a.routing.steps.map((s: any, i: number) => (
              <li key={i}>
                {ROUTING_ACTION_LABELS[s.action] || s.action} → {ROUTING_TARGET_LABELS[s.target] || s.target}
                {s.reason ? ` — ${s.reason}` : ''}{s.required === false ? ' (необязательно)' : ''}
              </li>
            ))}
          </ul>
        </section>
      )}

      {persons.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Стороны ({persons.length})</h4>
          <div className="overflow-x-auto">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="bg-gray-50 text-left">
                  <th className="p-2 border">Роль</th>
                  <th className="p-2 border">ФИО</th>
                  <th className="p-2 border">ИНН</th>
                  <th className="p-2 border">СНИЛС</th>
                  <th className="p-2 border">Паспорт</th>
                  <th className="p-2 border">Рождение</th>
                  <th className="p-2 border">Адрес регистрации</th>
                  <th className="p-2 border">Телефон</th>
                  <th className="p-2 border">E-mail</th>
                </tr>
              </thead>
              <tbody>
                {persons.map((p, i) => (
                  <tr key={i}>
                    <td className="p-2 border">
                      {PERSON_ROLE_LABELS[p.role] || orDash(p.role)}
                      {p.is_our && <span className="ml-1 text-[10px] bg-emerald-100 text-emerald-800 rounded px-1">наш участник</span>}
                    </td>
                    <td className="p-2 border font-medium">{orDash(p.full_name)}</td>
                    <td className="p-2 border font-mono">{orDash(p.inn)}</td>
                    <td className="p-2 border font-mono">{orDash(p.snils)}</td>
                    <td className="p-2 border font-mono">
                      {p.passport_series || p.passport_number ? `${orDash(p.passport_series)} ${orDash(p.passport_number)}` : '—'}
                      {p.passport_issued_by && <div className="text-[10px] text-gray-500">{p.passport_issued_by}</div>}
                      {(p.passport_issue_date || p.passport_department_code) && (
                        <div className="text-[10px] text-gray-500">
                          {[p.passport_issue_date && `выдан ${p.passport_issue_date}`,
                            p.passport_department_code && `код ${p.passport_department_code}`].filter(Boolean).join(' · ')}
                        </div>
                      )}
                    </td>
                    <td className="p-2 border">{orDash(p.birth_date)}</td>
                    <td className="p-2 border">{orDash(p.registration_address)}</td>
                    <td className="p-2 border font-mono">{orDash(p.phone)}</td>
                    <td className="p-2 border">{orDash(p.email)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {orgs.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Организации ({orgs.length})</h4>
          <div className="overflow-x-auto">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="bg-gray-50 text-left">
                  <th className="p-2 border">Роль</th>
                  <th className="p-2 border">Название</th>
                  <th className="p-2 border">ИНН</th>
                  <th className="p-2 border">ОГРН</th>
                  <th className="p-2 border">КПП</th>
                  <th className="p-2 border">Адрес</th>
                  <th className="p-2 border">БИК</th>
                  <th className="p-2 border">Р/с</th>
                </tr>
              </thead>
              <tbody>
                {orgs.map((o, i) => (
                  <tr key={i}>
                    <td className="p-2 border">
                      {PERSON_ROLE_LABELS[o.role] || orDash(o.role)}
                      {o.is_our && <span className="ml-1 text-[10px] bg-emerald-100 text-emerald-800 rounded px-1">наш участник</span>}
                    </td>
                    <td className="p-2 border font-medium">{orDash(o.name)}</td>
                    <td className="p-2 border font-mono">{orDash(o.inn)}</td>
                    <td className="p-2 border font-mono">{orDash(o.ogrn)}</td>
                    <td className="p-2 border font-mono">{orDash(o.kpp)}</td>
                    <td className="p-2 border">{orDash(o.address)}</td>
                    <td className="p-2 border font-mono">{orDash(o.bik)}</td>
                    <td className="p-2 border font-mono">{orDash(o.bank_account)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {props.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Объект ({props.length})</h4>
          <div className="space-y-2">
            {props.map((p, i) => (
              <div key={i} className="grid grid-cols-2 lg:grid-cols-4 gap-2">
                <Field label="Адрес" value={p.address} />
                <Field label="Кадастровый номер" value={p.cadastral_number} mono />
                <Field label="Площадь, м²" value={p.area_sqm} />
                <Field label="Назначение / тип" value={[p.purpose, p.property_type].filter(Boolean).join(' · ')} />
                {p.floor && <Field label="Этаж" value={p.floor} />}
                {p.share && <Field label="Доля" value={p.share} />}
                {Array.isArray(p.encumbrances) && p.encumbrances.length > 0 && (
                  <div className="col-span-2 lg:col-span-3">
                    <Field label="Обременения" value={p.encumbrances.join('; ')} />
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {amounts.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Суммы ({amounts.length})</h4>
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="bg-gray-50 text-left">
                <th className="p-2 border">Вид</th>
                <th className="p-2 border">Сумма</th>
                <th className="p-2 border">Валюта</th>
                <th className="p-2 border">НДС</th>
              </tr>
            </thead>
            <tbody>
              {amounts.map((m, i) => (
                <tr key={i}>
                  <td className="p-2 border">{AMOUNT_KIND_LABELS[m.kind] || orDash(m.kind)}</td>
                  <td className="p-2 border font-medium">{fmtMoney(m.amount)}</td>
                  <td className="p-2 border">{orDash(m.currency)}</td>
                  <td className="p-2 border">{m.vat_included ? 'включён' : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {obligations.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Обязанности ({obligations.length})</h4>
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="bg-gray-50 text-left">
                <th className="p-2 border">Сторона</th>
                <th className="p-2 border">Вид</th>
                <th className="p-2 border">Описание</th>
                <th className="p-2 border">Сумма</th>
                <th className="p-2 border">Срок</th>
              </tr>
            </thead>
            <tbody>
              {obligations.map((o, i) => (
                <tr key={i}>
                  <td className="p-2 border">{PERSON_ROLE_LABELS[o.party] || orDash(o.party)}</td>
                  <td className="p-2 border">{OBLIGATION_KIND_LABELS[o.kind] || orDash(o.kind)}</td>
                  <td className="p-2 border">{orDash(o.description)}</td>
                  <td className="p-2 border">{o.amount ? fmtMoney(o.amount) : '—'}</td>
                  <td className="p-2 border">
                    {o.deadline_date || (o.deadline_days != null ? `через ${o.deadline_days} дн.` : '—')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {taxNotes.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Налоговые основания ({taxNotes.length})</h4>
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="bg-gray-50 text-left">
                <th className="p-2 border">Налог</th>
                <th className="p-2 border">Платит</th>
                <th className="p-2 border">Основание</th>
                <th className="p-2 border">Сумма</th>
                <th className="p-2 border">Цитата из документа</th>
              </tr>
            </thead>
            <tbody>
              {taxNotes.map((t, i) => (
                <tr key={i}>
                  <td className="p-2 border">{TAX_KIND_LABELS[t.kind] || orDash(t.kind)}</td>
                  <td className="p-2 border">{PERSON_ROLE_LABELS[t.payer] || orDash(t.payer)}</td>
                  <td className="p-2 border">{orDash(t.legal_basis)}</td>
                  <td className="p-2 border">{t.amount ? fmtMoney(t.amount) : '—'}</td>
                  <td className="p-2 border text-gray-600">{orDash(t.quote)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {keyDates.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Ключевые даты</h4>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
            {keyDates.map(([k, v]) => <Field key={k} label={KEY_DATE_LABELS[k] || k} value={v} />)}
          </div>
        </section>
      )}

      {Array.isArray(job?.parties) && job.parties.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold mb-2">Участники сделки из документа ({job.parties.length})</h4>
          <div className="flex flex-wrap gap-1.5">
            {job.parties.map((p: any, i: number) => (
              <span key={i} className="text-xs bg-blue-50 text-blue-700 rounded px-2 py-1">
                {PERSON_ROLE_LABELS[p.role] || p.role}: {p.name || p.full_name || p.inn || '—'}
              </span>
            ))}
          </div>
          {Array.isArray(job.party_warnings) && job.party_warnings.length > 0 && (
            <p className="text-xs text-amber-700 mt-2">{job.party_warnings.join('; ')}</p>
          )}
        </section>
      )}

      {(app.status || app.deal_number || app.error) && (
        <section className="rounded-lg border p-3 bg-gray-50">
          <h4 className="text-sm font-semibold mb-1">Результат применения</h4>
          <p className="text-xs text-gray-700">
            {app.applied ? 'Применено автоматически' : 'Отправлено на проверку'} · действие: {APPLY_ACTION_LABELS[app.plan?.action] || APPLY_ACTION_LABELS[app.status] || orDash(app.plan?.action || app.status)}
            {app.deal_number ? ` · сделка ${app.deal_number}` : ''}
            {Array.isArray(app.plan?.reasons) && app.plan.reasons.length > 0
              ? ` · причины: ${app.plan.reasons.map((r: string) => APPLY_REASON_LABELS[r] || r).join(', ')}`
              : ''}
            {app.error ? ` · ошибка: ${app.error}` : ''}
          </p>
        </section>
      )}

      {warnings.length > 0 && (
        <section className="rounded-lg border border-amber-200 bg-amber-50 p-3">
          <h4 className="text-sm font-semibold text-amber-900 mb-1">Предупреждения ({warnings.length})</h4>
          <ul className="text-xs text-amber-800 list-disc pl-4 space-y-0.5">
            {warnings.map((w, i) => <li key={i}>{warningText(w)}</li>)}
          </ul>
        </section>
      )}

      {a.field_confidence && Object.keys(a.field_confidence).length > 0 && (
        <details className="text-xs text-gray-600">
          <summary className="cursor-pointer font-semibold">Уверенность по полям ({Object.keys(a.field_confidence).length})</summary>
          <ul className="mt-1 grid grid-cols-1 md:grid-cols-2 gap-x-4 list-none">
            {Object.entries(a.field_confidence as Record<string, number>).map(([field, score]) => (
              <li key={field} className="flex justify-between border-b border-dashed py-0.5">
                <span>{FIELD_NAME_LABELS[field.replace(/\[.*$/, '')] || field}</span>
                <span className={score >= 0.85 ? 'text-emerald-700' : 'text-amber-700'}>{Math.round(Number(score) * 100)}%</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      <details className="text-xs">
        <summary className="cursor-pointer text-gray-600">Сырой ответ анализа (JSON)</summary>
        <pre className="mt-2 max-h-80 overflow-auto bg-gray-50 border rounded p-2 text-[10px] leading-relaxed">
          {JSON.stringify({ analysis: a, parties: job?.parties, application: job?.application, resolution: job?.resolution }, null, 1)}
        </pre>
      </details>
    </div>
  )
}
