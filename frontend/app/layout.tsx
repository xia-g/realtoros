import type { Metadata } from 'next'
import { QueryProvider } from '@/providers/query-provider'
import { AuthProvider } from '@/providers/auth-provider'
import { ActivityTracker } from '@/components/activity-tracker'
import './globals.css'

export const metadata: Metadata = {
  title: 'RealtorOS',
  description: 'Real Estate Operations System',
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
