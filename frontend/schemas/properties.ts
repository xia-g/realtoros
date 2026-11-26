// P0.6-G — Zod validation schemas (properties)
// Mirrors backend /api/v1/properties contracts (PropertyCreateRequest, PropertyUpdateRequest).

import { z } from 'zod'

export const propertyCreateSchema = z.object({
  property_type: z.string().min(1, 'Выберите тип объекта'),
  status: z.string().min(1, 'Выберите статус'),
  cadastral_number: z.string().optional().or(z.literal('')),
  address_raw: z.string().optional().or(z.literal('')),
  total_area: z.preprocess(
    (val) => (val === '' || val === null ? undefined : Number(val)),
    z.number().positive('Площадь должна быть больше 0').optional()
  ),
  area_living: z.preprocess(
    (val) => (val === undefined || val === '' || val === null ? undefined : Number(val)),
    z.number().positive('Площадь должна быть больше 0').optional()
  ),
  floor: z.preprocess(
    (val) => (val === undefined || val === '' || val === null ? undefined : Number(val)),
    z.number().int().nonnegative('Этаж не может быть отрицательным').optional()
  ),
  floors_total: z.preprocess(
    (val) => (val === undefined || val === '' || val === null ? undefined : Number(val)),
    z.number().int().nonnegative('Количество этажей не может быть отрицательным').optional()
  ),
})

export type PropertyCreateFormValues = z.infer<typeof propertyCreateSchema>

export const propertyUpdateSchema = z.object({
  status: z.string().optional().or(z.literal('')),
  address_raw: z.string().optional().or(z.literal('')),
  total_area: z.preprocess(
    (val) => (val === '' || val === null ? undefined : Number(val)),
    z.number().positive('Площадь должна быть больше 0').optional()
  ),
})

export type PropertyUpdateFormValues = z.infer<typeof propertyUpdateSchema>
