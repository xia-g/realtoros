// Коды API → русские подписи.
//
// Коды — контракт бэкенда (CHECK-констрейнты в схемах app/public/compliance),
// поэтому они остаются латиницей: их читает код, а не оператор. Всё, что видит
// человек, берётся отсюда.
//
// Карты типизированы объединениями кодов: новый код на бэкенде ломает сборку
// (`Record<DealStage, string>`), а не показывается латиницей молча. Если у кода
// типа ещё нет (свободная строка из API), карта пишется как
// `Record<string, string>`, и `label()` вернёт сам код — чтобы оператор мог его
// сообщить, а не увидел пустое место.

// ── Сделки ────────────────────────────────────────────────────────────────────

export type DealStage =
  | 'DRAFT'
  | 'INITIATION'
  | 'VERIFICATION'
  | 'MORTGAGE'
  | 'REGISTRATION'
  | 'CLOSING'
  | 'COMPLETED'
  | 'CANCELLED'
  | 'ARCHIVED'

export const DEAL_STAGE: Record<DealStage, string> = {
  DRAFT: 'Черновик',
  INITIATION: 'Подготовка',
  VERIFICATION: 'Проверка',
  MORTGAGE: 'Ипотека',
  REGISTRATION: 'Регистрация',
  CLOSING: 'Закрытие сделки',
  COMPLETED: 'Завершена',
  CANCELLED: 'Отменена',
  ARCHIVED: 'В архиве',
}

// ── Документы ─────────────────────────────────────────────────────────────────

export type DocumentLifecycle =
  | 'UPLOADED'
  | 'VALIDATED'
  | 'ACCEPTED'
  | 'PROCESSING'
  | 'ANALYZED'
  | 'READY'
  | 'ROUTED'
  | 'ARCHIVED'

export const DOCUMENT_LIFECYCLE: Record<DocumentLifecycle, string> = {
  UPLOADED: 'Загружен',
  VALIDATED: 'Проверен',
  ACCEPTED: 'Принят',
  PROCESSING: 'В обработке',
  ANALYZED: 'Разобран',
  READY: 'Готов',
  ROUTED: 'Разложен',
  ARCHIVED: 'В архиве',
}

/** Класс документа из схемы (app.document_class_schemas). */
export type DocumentClass =
  | 'DKP_SALE'
  | 'DDU_214FZ'
  | 'EGRN_EXTRACT'
  | 'MORTGAGE_CONTRACT'
  | 'NOTARIAL_CONSENT'
  | 'MARRIAGE_CONTRACT'
  | 'POWER_OF_ATTORNEY'
  | 'TRANSFER_ACT'
  | 'OTHER'

export const DOCUMENT_CLASS: Record<DocumentClass, string> = {
  DKP_SALE: 'Договор купли-продажи',
  DDU_214FZ: 'ДДУ (214-ФЗ)',
  EGRN_EXTRACT: 'Выписка ЕГРН',
  MORTGAGE_CONTRACT: 'Договор ипотеки',
  NOTARIAL_CONSENT: 'Согласие, заверенное нотариусом',
  MARRIAGE_CONTRACT: 'Брачный договор',
  POWER_OF_ATTORNEY: 'Доверенность',
  TRANSFER_ACT: 'Передаточный акт',
  OTHER: 'Другое',
}

/** Тип документа от распознавания (analysis.document_type). */
export const DOCUMENT_TYPE: Record<string, string> = {
  dkp: 'Договор купли-продажи',
  act: 'Акт приёма-передачи',
  egrn: 'Выписка ЕГРН',
  bank_statement: 'Выписка по счёту',
  power_of_attorney: 'Доверенность',
  lease: 'Договор аренды',
  contract: 'Договор',
  other: 'Другое',
  unknown: 'Не определён',
  // Классы семантического классификатора (services/accounting_binding):
  // их значения попадают в панель как classification документа.
  property_doc: 'Выписка ЕГРН',
  egrn_extract: 'Выписка ЕГРН',
  invoice: 'Счёт-фактура',
  payment_order: 'Платёжное поручение',
  municipal_contract: 'Муниципальный контракт',
  receipt: 'Квитанция',
  passport: 'Паспорт',
  tax_document: 'Налоговый документ',
  communication: 'Письмо',
  commercial_offer: 'Коммерческое предложение',
  bank_document: 'Банковский документ',
  unknown_doc: 'Не определён',
}

/** Состояние элемента пакета документов по сделке. */
export const PACKAGE_STATUS: Record<string, string> = {
  missing: 'Не хватает',
  pending: 'Ожидает',
  attached: 'Приложен',
  requested: 'Запрошен',
  uploaded: 'Загружен',
  verified: 'Проверен',
  rejected: 'Отклонён',
  waived: 'Не требуется',
}

/** Результат проверки извлечённых данных. */
export const EXTRACTED_RECORD_STATUS: Record<string, string> = {
  PENDING: 'На проверке',
  APPROVED: 'Принято',
  REJECTED: 'Отклонено',
}

// ── Объекты недвижимости ──────────────────────────────────────────────────────

export type PropertyStatus = 'DRAFT' | 'ACTIVE' | 'UNDER_OFFER' | 'SOLD' | 'WITHDRAWN' | 'ARCHIVED'

export const PROPERTY_STATUS: Record<PropertyStatus, string> = {
  DRAFT: 'Черновик',
  ACTIVE: 'В продаже',
  UNDER_OFFER: 'Есть предложение',
  SOLD: 'Продан',
  WITHDRAWN: 'Снят с продажи',
  ARCHIVED: 'В архиве',
}

export type PropertyType =
  | 'APARTMENT'
  | 'ROOM'
  | 'HOUSE'
  | 'LAND'
  | 'COMMERCIAL'
  | 'PARKING'
  | 'VEHICLE'
  | 'EQUIPMENT'
  | 'UNKNOWN'

export const PROPERTY_TYPE: Record<PropertyType, string> = {
  APARTMENT: 'Квартира',
  ROOM: 'Комната',
  HOUSE: 'Жилой дом',
  LAND: 'Земельный участок',
  COMMERCIAL: 'Коммерческое помещение',
  PARKING: 'Машиноместо',
  VEHICLE: 'Транспортное средство',
  EQUIPMENT: 'Оборудование',
  UNKNOWN: 'Не определён',
}

// ── Клиенты, контрагенты, роли сторон ─────────────────────────────────────────

export type ClientType = 'INDIVIDUAL' | 'LEGAL_ENTITY' | 'SELF_EMPLOYED'

export const CLIENT_TYPE: Record<ClientType, string> = {
  INDIVIDUAL: 'Физлицо',
  LEGAL_ENTITY: 'Юрлицо',
  SELF_EMPLOYED: 'Самозанятый',
}

export type QualificationStatus = 'LEAD' | 'QUALIFIED' | 'ACTIVE' | 'DISQUALIFIED' | 'ARCHIVED'

export const QUALIFICATION_STATUS: Record<QualificationStatus, string> = {
  LEAD: 'Лид',
  QUALIFIED: 'Квалифицирован',
  ACTIVE: 'Активный клиент',
  DISQUALIFIED: 'Отклонён',
  ARCHIVED: 'В архиве',
}

/** Роли в сделке (app.deal_parties) и роли лиц из анализа — оба написания. */
export type PartyRole =
  | 'BUYER'
  | 'SELLER'
  | 'BUYER_AGENT'
  | 'SELLER_AGENT'
  | 'LENDER'
  | 'NOTARY'
  | 'buyer'
  | 'seller'
  | 'representative'
  | 'agent'
  | 'owner'
  | 'tenant'
  | 'landlord'
  | 'witness'
  | 'other'

export const PARTY_ROLE: Record<PartyRole, string> = {
  BUYER: 'Покупатель',
  SELLER: 'Продавец',
  BUYER_AGENT: 'Агент покупателя',
  SELLER_AGENT: 'Агент продавца',
  LENDER: 'Банк',
  NOTARY: 'Нотариус',
  buyer: 'Покупатель',
  seller: 'Продавец',
  representative: 'Представитель',
  agent: 'Агент',
  owner: 'Собственник',
  tenant: 'Арендатор',
  landlord: 'Арендодатель',
  witness: 'Свидетель',
  other: 'Другое',
}

/** Роль сотрудника в организации (app.memberships). */
export type MembershipRole = 'OWNER' | 'ADMIN' | 'BROKER' | 'AGENT' | 'COMPLIANCE'

export const MEMBERSHIP_ROLE: Record<MembershipRole, string> = {
  OWNER: 'Владелец',
  ADMIN: 'Администратор',
  BROKER: 'Брокер',
  AGENT: 'Агент',
  COMPLIANCE: 'Комплаенс',
}

/** Организационно-правовая форма (setup + app.organizations). */
export const LEGAL_FORM: Record<string, string> = {
  IP: 'ИП',
  LLC: 'ООО',
  AGENCY: 'Агентство',
  SELF_EMPLOYED: 'Самозанятый',
}

// ── Обязательства, налоги ─────────────────────────────────────────────────────

export const OBLIGATION_TYPE: Record<string, string> = {
  payment: 'Оплата по договору',
  deposit: 'Задаток',
  registration: 'Регистрация права',
  transfer: 'Передача по акту',
  handover: 'Передача по акту',
  deal_event: 'Событие календаря',
  tax: 'Налог',
  tax_usn: 'УСН',
  vat_payable: 'НДС к уплате',
  other: 'Прочее',
}

/** Сроки: где считается дата исполнения обязанности. */
export const DEADLINE_BASIS: Record<string, string> = {
  signing: 'от даты подписания',
  payment: 'от даты оплаты',
  transfer: 'от даты передачи',
  registration: 'от даты регистрации',
  fixed: 'фиксированная дата',
  contract: 'от даты договора',
}

export const TAX_KIND: Record<string, string> = {
  vat_agent: 'НДС (налоговый агент)',
  vat_seller: 'НДС продавца',
  vat_exempt: 'НДС не облагается',
  vat_zero: 'НДС 0%',
  usn: 'УСН',
  ndfl: 'НДФЛ',
  profit_tax: 'Налог на прибыль',
  property_tax: 'Налог на имущество',
  land_tax: 'Земельный налог',
  transport_tax: 'Транспортный налог',
  duty: 'Госпошлина',
  other: 'Прочее',
}

export const TAX_PAYER: Record<string, string> = {
  buyer: 'покупатель',
  seller: 'продавец',
  tenant: 'арендатор',
  agent: 'агент',
}

/** Налоговый режим: канонические коды БД и строчные варианты из расчётов. */
export const TAX_REGIME: Record<string, string> = {
  USN_INCOME: 'УСН «Доходы»',
  USN_INCOME_EXPENSE: 'УСН «Доходы минус расходы»',
  OSNO: 'ОСНО',
  NPD_SELF_EMPLOYED: 'НПД (самозанятый)',
  PATENT: 'Патент (ПСН)',
  usn_income: 'УСН «Доходы»',
  usn_income_expense: 'УСН «Доходы минус расходы»',
  osno: 'ОСНО',
  psn: 'Патент (ПСН)',
  npd_self_employed: 'НПД (самозанятый)',
  // Второй словарь режимов: так их пишут карточка компании и визард установки
  // (`legal_form`/`tax_regime` в public.companies и setup-запросе).
  USN_INCOME_MINUS_EXPENSES: 'УСН «Доходы минус расходы»',
  OSN: 'ОСНО',
  NPD: 'НПД (самозанятый)',
  SELF_EMPLOYED: 'Самозанятый',
  'usn_income+psn': 'УСН «Доходы» + Патент',
  'usn_income_expense+psn': 'УСН «Доходы минус расходы» + Патент',
}

// ── Учёт ──────────────────────────────────────────────────────────────────────

export type AccountType = 'ASSET' | 'LIABILITY' | 'EQUITY' | 'REVENUE' | 'EXPENSE'

export const ACCOUNT_TYPE: Record<AccountType, string> = {
  ASSET: 'Актив',
  LIABILITY: 'Обязательство',
  EQUITY: 'Капитал',
  REVENUE: 'Доход',
  EXPENSE: 'Расход',
}

export const POSTING_SIDE: Record<string, string> = {
  DEBIT: 'Дебет',
  CREDIT: 'Кредит',
}

export const POSTING_STATUS: Record<string, string> = {
  IN_PROGRESS: 'Выполняется',
  COMPLETED: 'Выполнено',
}

export const FINANCIAL_INTENT_KIND: Record<string, string> = {
  COMMISSION_RECEIVABLE: 'Комиссия к получению',
  COMMISSION_SPLIT: 'Разделение комиссии',
  DEPOSIT: 'Задаток',
  EXPENSE: 'Расход',
  TAX_WITHHOLDING: 'Удержание налога',
}

export const INTENT_STATUS: Record<string, string> = {
  SUBMITTED: 'Отправлено',
  APPROVED: 'Согласовано',
  REJECTED: 'Отклонено',
  POSTED: 'Проведено',
}

// ── Риски, комплаенс, задачи, согласования ────────────────────────────────────

export type RiskLevel = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'

export const RISK_LEVEL: Record<RiskLevel, string> = {
  LOW: 'Низкий',
  MEDIUM: 'Средний',
  HIGH: 'Высокий',
  CRITICAL: 'Критический',
}

export type ComplianceResult = 'PASSED' | 'WARNING' | 'BLOCKED' | 'MANUAL_REVIEW_REQUIRED'

export const COMPLIANCE_RESULT: Record<ComplianceResult, string> = {
  PASSED: 'Пройдено',
  WARNING: 'Предупреждение',
  BLOCKED: 'Заблокировано',
  MANUAL_REVIEW_REQUIRED: 'Нужна ручная проверка',
}

export type TaskStatus = 'OPEN' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED'

export const TASK_STATUS: Record<TaskStatus, string> = {
  OPEN: 'Открыта',
  IN_PROGRESS: 'В работе',
  COMPLETED: 'Завершена',
  CANCELLED: 'Отменена',
}

export type TaskPriority = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT'

export const TASK_PRIORITY: Record<TaskPriority, string> = {
  LOW: 'Низкий',
  MEDIUM: 'Средний',
  HIGH: 'Высокий',
  URGENT: 'Срочный',
}

export const APPROVAL_STATUS: Record<string, string> = {
  PENDING: 'На согласовании',
  APPROVED: 'Согласовано',
  REJECTED: 'Отклонено',
}

export const AI_ACTION_STATUS: Record<string, string> = {
  PROPOSED: 'Предложено',
  APPROVED: 'Согласовано',
  REJECTED: 'Отклонено',
  EXECUTED: 'Выполнено',
}

export const AUTOMATION_RESULT: Record<string, string> = {
  SUCCESS: 'Успешно',
  FAILED: 'Ошибка',
  SKIPPED: 'Пропущено',
}

export const SLA_STATUS: Record<string, string> = {
  pending: 'Ожидает',
  active: 'Идёт',
  warning: 'Срок близко',
  breached: 'Срок нарушен',
  completed: 'Выполнено',
}

// ── CRM, уведомления ──────────────────────────────────────────────────────────

export const INTERACTION_KIND: Record<string, string> = {
  CALL: 'Звонок',
  MEETING: 'Встреча',
  EMAIL: 'Письмо',
  MESSENGER: 'Мессенджер',
  SITE_VISIT: 'Показ объекта',
}

export const RELATIONSHIP_STATUS: Record<string, string> = {
  ESTABLISHED: 'Установлен',
  ACTIVE: 'Активен',
  DORMANT: 'Затих',
  ENDED: 'Завершён',
}

export const LISTING_STATUS: Record<string, string> = {
  DRAFT: 'Черновик',
  PUBLISHED: 'Опубликовано',
  UNPUBLISHED: 'Снято с публикации',
  ARCHIVED: 'В архиве',
}

export const LISTING_KIND: Record<string, string> = {
  SALE: 'Продажа',
  RENT_LONG: 'Аренда (долгосрочная)',
  RENT_SHORT: 'Аренда (краткосрочная)',
}

export const NOTIFICATION_CHANNEL: Record<string, string> = {
  IN_APP: 'В панели',
  EMAIL: 'Почта',
  TELEGRAM: 'Telegram',
  SMS: 'SMS',
}

export const NOTIFICATION_STATUS: Record<string, string> = {
  PENDING: 'Ожидает отправки',
  SENT: 'Отправлено',
  DELIVERED: 'Доставлено',
  READ: 'Прочитано',
  FAILED: 'Ошибка отправки',
}

// ── Интеграции и справочники ──────────────────────────────────────────────────

export const INTEGRATION_ADAPTER: Record<string, string> = {
  ROSREESTR: 'Росреестр',
  CIAN: 'Циан',
  AVITO: 'Авито',
  DOMCLICK: 'ДомКлик',
  SBER_API: 'Сбер API',
  FEDERAL_NOTARY: 'Федеральная нотариальная палата',
}

export const DOCUMENT_ACCESS_LEVEL: Record<string, string> = {
  READ: 'Чтение',
  WRITE: 'Изменение',
  APPROVE: 'Согласование',
}

export const PROCESS_KIND: Record<string, string> = {
  DEAL_LIFECYCLE: 'Жизненный цикл сделки',
  CLIENT_ONBOARDING: 'Приём клиента',
  DOCUMENT_VERIFICATION: 'Проверка документов',
}

// ── Налоговые регистры, сверка, периоды ──────────────────────────────────────

/** Тип налогового регистра (ck_tax_register_type). */
export type TaxRegisterType =
  | 'KUDIR_INCOME'
  | 'KUDIR_EXPENSE'
  | 'VAT_SALES'
  | 'VAT_PURCHASE'
  | 'GENERAL_INCOME'
  | 'GENERAL_EXPENSE'
  | 'EXCLUDED'

export const TAX_REGISTER_TYPE: Record<TaxRegisterType, string> = {
  KUDIR_INCOME: 'КУДиР, доходы',
  KUDIR_EXPENSE: 'КУДиР, расходы',
  VAT_SALES: 'НДС, реализация',
  VAT_PURCHASE: 'НДС, покупки',
  GENERAL_INCOME: 'Общая система, доходы',
  GENERAL_EXPENSE: 'Общая система, расходы',
  EXCLUDED: 'Не учитывается',
}

/** Состояние налогового назначения: текущее или заменённое новой версией. */
export const TAX_ASSIGNMENT_STATE = {
  current: 'Текущее',
  superseded: 'Заменено',
} as const

/** Итог запуска сверки (значения, по которым панель раскрашивает строку). */
export const RECONCILIATION_STATUS: Record<string, string> = {
  matched_full: 'Совпало полностью',
  matched_partial: 'Совпало частично',
  partial: 'Совпало частично',
  mismatch: 'Расхождение',
  mismatched_keys: 'Не совпали ключи',
  unmatched: 'Нет пары',
  error: 'Ошибка',
}

/** Важность (расхождения сверки, замечания аудита). */
export const SEVERITY: Record<string, string> = {
  critical: 'Критическая',
  high: 'Высокая',
  medium: 'Средняя',
  low: 'Низкая',
  warning: 'Предупреждение',
  info: 'Информация',
}

/** Статус учётного периода. */
export const PERIOD_STATUS: Record<string, string> = {
  open: 'Открыт',
  closed: 'Закрыт',
}

/** Тип периода. */
export const PERIOD_TYPE: Record<string, string> = {
  month: 'Месяц',
  quarter: 'Квартал',
  year: 'Год',
}

// ── Отчёты и состояние системы ───────────────────────────────────────────────

/** Статус сформированного отчёта. */
export const REPORT_STATUS: Record<string, string> = {
  draft: 'Черновик',
  ready: 'Готов',
  generated: 'Сформирован',
  sent: 'Отправлен',
  approved: 'Согласован',
  published: 'Опубликован',
  archived: 'В архиве',
  failed: 'Ошибка',
}

/** Статус шаблона отчёта. */
export const REPORT_TEMPLATE_STATUS: Record<string, string> = {
  active: 'Действующий',
  draft: 'Черновик',
  deprecated: 'Устаревший',
  archived: 'В архиве',
}

/** Состояние подсистемы (control/state). */
export const CONTROL_STATE: Record<string, string> = {
  healthy: 'Работает',
  degraded: 'Деградация',
  replaying: 'Пересчёт',
  locked: 'Заблокировано',
  error: 'Ошибка',
}

/** Итог выполнения действия (control/actions). */
export const ACTION_RUN_STATUS: Record<string, string> = {
  pending: 'Ожидает',
  running: 'Выполняется',
  completed: 'Выполнено',
  failed: 'Ошибка',
}

// ── Доступы агентов (API-ключи) ──────────────────────────────────────────────

/** Область доступа ключа агента: код → «что можно делать». */
export const AGENT_SCOPE: Record<string, string> = {
  'deals:read': 'Сделки: чтение',
  'deals:write': 'Сделки: изменение',
  'documents:read': 'Документы: чтение',
  'documents:write': 'Документы: изменение',
  'projects:read': 'Проекты: чтение',
  admin: 'Администратор',
}

// ── Характеристики объекта (app.properties.attributes) ───────────────────────
// Зеркало реестра backend/core/property_attributes.py: панель не может брать
// подписи из бэкенда, поэтому список продублирован. Новый атрибут = строка здесь
// и строка в реестре.

export type AttributeKind = 'money' | 'number' | 'text' | 'date' | 'list' | 'code'

export const PROPERTY_ATTRIBUTES: Record<string, { label: string; kind: AttributeKind }> = {
  living_area: { label: 'Жилая площадь, м²', kind: 'number' },
  kitchen_area: { label: 'Площадь кухни, м²', kind: 'number' },
  floors_total: { label: 'Этажей в доме', kind: 'number' },
  build_year: { label: 'Год постройки', kind: 'number' },
  ceiling_height: { label: 'Высота потолков, м', kind: 'number' },
  purpose: { label: 'Назначение', kind: 'text' },
  land_category: { label: 'Категория земель', kind: 'text' },
  permitted_use: { label: 'Вид разрешённого использования', kind: 'text' },
  cadastral_value: { label: 'Кадастровая стоимость', kind: 'money' },
  cadastral_value_date: { label: 'Дата оценки кадастровой стоимости', kind: 'date' },
  share: { label: 'Доля в праве', kind: 'text' },
  right_registration_number: { label: 'Номер регистрации права', kind: 'text' },
  right_registration_date: { label: 'Дата регистрации права', kind: 'date' },
  right_kind: { label: 'Вид права', kind: 'text' },
  right_type: { label: 'Вид права', kind: 'text' },
  encumbrances: { label: 'Обременения', kind: 'list' },
  cadastral_quarter: { label: 'Кадастровый квартал', kind: 'code' },
  previous_cadastral_numbers: { label: 'Ранее присвоенные номера', kind: 'list' },
  base_document: { label: 'Документ-основание', kind: 'text' },
  cadastre_district: { label: 'Кадастровый округ', kind: 'code' },
  cadastre_number_assigned_date: { label: 'Дата присвоения кадастрового номера', kind: 'date' },
  name: { label: 'Наименование объекта', kind: 'text' },
  status: { label: 'Статус объекта', kind: 'text' },
  vin: { label: 'VIN', kind: 'code' },
  vehicle_make_model: { label: 'Марка и модель', kind: 'text' },
  year_of_manufacture: { label: 'Год выпуска', kind: 'number' },
  engine_number: { label: 'Номер двигателя', kind: 'code' },
  body_number: { label: 'Номер кузова', kind: 'code' },
  chassis_number: { label: 'Номер шасси', kind: 'code' },
  pts_series_number: { label: 'ПТС (серия и номер)', kind: 'text' },
  mileage_km: { label: 'Пробег, км', kind: 'number' },
  color: { label: 'Цвет', kind: 'text' },
  serial_number: { label: 'Серийный номер', kind: 'code' },
  manufacturer: { label: 'Производитель', kind: 'text' },
  model: { label: 'Модель', kind: 'text' },
  commissioning_year: { label: 'Год ввода в эксплуатацию', kind: 'number' },
}
