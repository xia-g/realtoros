'use client'

import { useEffect } from 'react'
import { usePathname } from 'next/navigation'
import { flushActivity, trackActivity } from '@/lib/activity'

// Reports panel navigation to the activity API. Mounted once in the root layout;
// the pathname is the screen key, so the trail reads as "who opened which screen
// when", alongside the API calls the backend logs for every request.
export function ActivityTracker() {
  const pathname = usePathname()

  useEffect(() => {
    if (!pathname || pathname === '/login') return
    trackActivity({ event_type: 'ui.navigation', path: pathname })
  }, [pathname])

  useEffect(() => {
    const onHidden = () => {
      if (document.visibilityState === 'hidden') void flushActivity()
    }
    document.addEventListener('visibilitychange', onHidden)
    window.addEventListener('pagehide', onHidden)
    return () => {
      document.removeEventListener('visibilitychange', onHidden)
      window.removeEventListener('pagehide', onHidden)
    }
  }, [])

  return null
}
