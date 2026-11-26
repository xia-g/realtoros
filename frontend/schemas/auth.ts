// P0.6-G — Zod validation schemas (auth)
// Mirrors backend /api/v1/auth/login contract (LoginRequest).

import { z } from 'zod'

export const loginSchema = z.object({
  email: z.string().email('Некорректный адрес электронной почты'),
  password: z.string().min(1, 'Введите пароль'),
})

export type LoginFormValues = z.infer<typeof loginSchema>
