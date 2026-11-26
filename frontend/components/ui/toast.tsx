// P0.6-G — Toast UI
// Re-exports sonner (already a dependency) as a toast hook.
// Avoids adding @radix-ui/react-toast which is not in package.json.

import { toast } from 'sonner'

export { toast }
