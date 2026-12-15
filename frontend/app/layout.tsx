import type { Metadata } from 'next'
import { QueryProvider } from '@/providers/query-provider'
import { AuthProvider } from '@/providers/auth-provider'
import { ActivityTracker } from '@/components/activity-tracker'
import { RU } from '@/lib/i18n'
import './globals.css'

export const metadata: Metadata = {
  title: RU.brand.name,
  description: RU.brand.tagline,
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ru" suppressHydrationWarning>
      <body>
        <QueryProvider>
          <AuthProvider>
            <ActivityTracker />
            {children}
          </AuthProvider>
        </QueryProvider>
      </body>
    </html>
  )
}
