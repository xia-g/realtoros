// P0.6-G — Zod validation schemas (clients)
// Mirrors backend /api/v1/clients contracts (ClientCreateRequest, ClientUpdateRequest).

import { z } from 'zod'

export const clientCreateSchema = z.object({
  first_name: z.string().min(1, 'Введите имя'),
  last_name: z.string().min(1, 'Введите фамилию'),
  phone: z.string().min(1, 'Введите телефон'),
  email: z.string().email('Некорректный адрес электронной почты').optional().or(z.literal('')),
})

export type ClientCreateFormValues = z.infer<typeof clientCreateSchema>

export const clientUpdateSchema = z.object({
  phone: z.string().min(1, 'Введите телефон').optional().or(z.literal('')),
  email: z.string().email('Некорректный адрес электронной почты').optional().or(z.literal('')),
  status: z.string().optional().or(z.literal('')),
  notes: z.string().optional().or(z.literal('')),
})

export type ClientUpdateFormValues = z.infer<typeof clientUpdateSchema>
