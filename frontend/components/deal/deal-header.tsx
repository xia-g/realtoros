import { HealthGauge } from '@/components/ui/health-gauge'
import { RU, label } from '@/lib/i18n'
import { DEAL_STAGE, PROPERTY_TYPE } from '@/lib/i18n/codes'

interface DealHeaderProps {
  deal: {
    id: string
    title: string
    type: string
    stage: string
    status: string
    health_score?: number
    compliance_score?: number
    risk_score?: number
  }
}

// Тон плашки по стадии сделки. Коды — из app.deals.deal_stage.
const STAGE_TONE: Record<string, string> = {
  DRAFT: 'bg-gray-100 text-gray-800',
  INITIATION: 'bg-amber-100 text-amber-900',
  VERIFICATION: 'bg-amber-100 text-amber-900',
  MORTGAGE: 'bg-sky-100 text-sky-900',
  REGISTRATION: 'bg-sky-100 text-sky-900',
  CLOSING: 'bg-emerald-100 text-emerald-900',
  COMPLETED: 'bg-blue-100 text-blue-800',
  CANCELLED: 'bg-red-100 text-red-800',
  ARCHIVED: 'bg-gray-100 text-gray-800',
}

export function DealHeader({ deal }: DealHeaderProps) {
  // Сырой код остаётся в подсказке: по нему оператор сверяется с документом
  // и называет значение поддержке, а на экране — русская подпись.
  const stageLabel = label(DEAL_STAGE, deal.stage)
  const propertyType = label(PROPERTY_TYPE, deal.type)

  return (
    <div className="flex items-center justify-between p-4 border-b bg-card rounded-lg">
      <div className="space-y-1">
        <div className="flex items-center gap-2">
          <h1 className="text-xl font-bold">{deal.title}</h1>
          <span
            className="px-2 py-0.5 text-xs rounded-full bg-brand-100 text-brand-800"
            title={deal.type}
          >
            {propertyType}
          </span>
          <span
            className={`px-2 py-0.5 text-xs rounded-full ${STAGE_TONE[deal.stage] ?? 'bg-gray-100 text-gray-800'}`}
            title={deal.stage}
          >
            {stageLabel}
          </span>
        </div>
        <p className="text-sm text-muted-foreground">#{deal.id.slice(0, 8)}</p>
      </div>
      <div className="flex items-center gap-4">
        {deal.health_score !== undefined && (
          <HealthGauge score={deal.health_score} size="md" label={RU.deals.health} />
        )}
        {deal.compliance_score !== undefined && (
          <HealthGauge score={deal.compliance_score} size="sm" label={RU.deals.compliance} />
        )}
        {deal.risk_score !== undefined && (
          <HealthGauge score={100 - deal.risk_score} size="sm" label={RU.deals.safety} />
        )}
      </div>
    </div>
  )
}
