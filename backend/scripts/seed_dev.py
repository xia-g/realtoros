"""Dev/test fixtures — a single demo agency with users, clients, deals and documents.

Production starts empty: the first user creates the organization and its legal
entities through the API. This script exists only for local development so the
UI has something to render.

Usage:
    PYTHONPATH=$PWD/backend:$PWD python3 backend/scripts/seed_dev.py
    # credentials: admin@realtoros.local / Realtoros2026!
"""
from __future__ import annotations

import hashlib
import os
import sys
import uuid
from datetime import date, timedelta

import psycopg2
import psycopg2.extras

psycopg2.extras.register_uuid()

DSN = os.getenv(
    "DATABASE_SYNC_URL", "postgresql://postgres:postgres@localhost:5432/realtoros"
)
PASSWORD = os.getenv("SEED_PASSWORD", "Realtoros2026!")

# Canonical convention: an organization IS a tenant — organization_id == tenant_id.
# app.organizations.tenant_id is UNIQUE, and every ActorContext binds
# organization_id as app.current_tenant_id, so the two ids must be equal.
ORG = uuid.UUID("22222222-2222-4222-8222-222222222222")
TENANT = ORG
ADMIN = uuid.UUID("33333333-3333-4333-8333-333333333333")
AGENT = uuid.UUID("33333333-3333-4333-8333-333333333334")
COMPANY = uuid.UUID("44444444-4444-4444-8444-444444444444")
COUNTERPARTY = uuid.UUID("44444444-4444-4444-8444-444444444445")

CLIENTS = [
    ("55555555-5555-4555-8555-555555555551", "Ирина", "Соколова", "+7 916 220-14-07",
     "i.sokolova@example.com", "ACTIVE"),
    ("55555555-5555-4555-8555-555555555552", "Дмитрий", "Ковалёв", "+7 903 771-88-32",
     "d.kovalev@example.com", "QUALIFIED"),
    ("55555555-5555-4555-8555-555555555553", "ООО «Гринвуд»", "", "+7 495 120-55-90",
     "office@greenwood.example", "LEAD"),
]

PROPERTIES = [
    ("66666666-6666-4666-8666-666666666661", "77:01:0004012:1234", "APARTMENT",
     "Москва, Пресненская наб., д. 12, кв. 148", 96.4, "ACTIVE"),
    ("66666666-6666-4666-8666-666666666662", "77:06:0003001:8811", "APARTMENT",
     "Москва, Ленинский пр-т, д. 74, кв. 32", 61.2, "UNDER_OFFER"),
    ("66666666-6666-4666-8666-666666666663", None, "HOUSE",
     "Московская обл., Одинцовский р-н, КП «Лесные Дали», уч. 27", 214.0, "ACTIVE"),
]

DEALS = [
    ("77777777-7777-4777-8777-777777777771", "СД-2026-0001", "VERIFICATION",
     "66666666-6666-4666-8666-666666666661", 24_500_000, 245_000, 490_000, 30),
    ("77777777-7777-4777-8777-777777777772", "СД-2026-0002", "MORTGAGE",
     "66666666-6666-4666-8666-666666666662", 12_900_000, 129_000, 258_000, 45),
    ("77777777-7777-4777-8777-777777777773", "СД-2026-0003", "CLOSING",
     "66666666-6666-4666-8666-666666666663", 31_000_000, 310_000, 620_000, 10),
]

DOCUMENTS = [
    ("88888888-8888-4888-8888-888888888881", "77777777-7777-4777-8777-777777777771",
     "PASSPORT", "Паспорт покупателя — Соколова И. А.", "ACCEPTED"),
    ("88888888-8888-4888-8888-888888888882", "77777777-7777-4777-8777-777777777771",
     "EGRN_EXTRACT", "Выписка ЕГРН на Пресненскую наб., 12", "ANALYZED"),
    ("88888888-8888-4888-8888-888888888883", "77777777-7777-4777-8777-777777777772",
     "MORTGAGE_APPROVAL", "Одобрение ипотеки — Сбербанк", "UPLOADED"),
]


def seed() -> None:
    pw_hash = hashlib.sha256(PASSWORD.encode()).hexdigest()
    today = date.today()
    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (str(TENANT),))
        cur.execute("SELECT app.bind_session(%s::uuid, %s::uuid, 'USER')", (TENANT, ADMIN))
        cur.execute(
            """INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
               VALUES (%s, 'Агентство «Северный Дом»', 'AGENCY', 'ACTIVE')
               ON CONFLICT (tenant_id) DO NOTHING""",
            (TENANT,),
        )
        cur.execute(
            """INSERT INTO compliance.organization_profiles
                 (organization_id, name, entity_type, inn, tax_regime, has_employees,
                  has_vat, region_code, source)
               VALUES (%s, 'ООО «Северный Дом»', 'legal', '7701234567', 'usn_income',
                       true, false, '45', 'seed')
               ON CONFLICT (organization_id) DO NOTHING""",
            (ORG,),
        )

        users = [
            (ADMIN, "admin@realtoros.local", "Анна", "Морозова", "admin"),
            (AGENT, "agent@realtoros.local", "Павел", "Ершов", "agent"),
        ]
        for uid, email, first, last, role in users:
            cur.execute(
                """INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified)
                   VALUES (%s, %s, %s, %s, true, true) ON CONFLICT (user_id) DO NOTHING""",
                (uid, email, first, last),
            )
            cur.execute(
                """INSERT INTO public.user_credentials (user_id, password_hash, password_salt)
                   VALUES (%s, %s, 'devseed') ON CONFLICT DO NOTHING""",
                (uid, pw_hash),
            )

        cur.execute(
            """INSERT INTO app.organizations
                 (organization_id, tenant_id, name, legal_name, inn, kpp, ogrn,
                  legal_form, tax_regime_type, legal_address)
               VALUES (%s, %s, 'Северный Дом', 'ООО «Северный Дом»', '7701234567',
                       '770101001', '1157746123456', 'LLC', 'USN_INCOME',
                       %s::jsonb)
               ON CONFLICT (organization_id) DO NOTHING""",
            (ORG, TENANT, '{"country": "RU", "city": "Москва", "line": "ул. Большая Дмитровка, д. 9, оф. 412", "postal_code": "125009"}'),
        )

        for uid, email, first, last, role in users:
            cur.execute(
                """INSERT INTO public.organization_members
                     (organization_id, user_id, role_code, status, source)
                   VALUES (%s, %s, %s, 'active', 'seed')
                   ON CONFLICT (organization_id, user_id) DO NOTHING""",
                (ORG, uid, role),
            )
            cur.execute(
                """INSERT INTO app.memberships (organization_id, user_id, tenant_id, role)
                   SELECT %s, %s, %s, %s
                   WHERE NOT EXISTS (SELECT 1 FROM app.memberships
                                     WHERE organization_id = %s AND user_id = %s)""",
                (ORG, uid, TENANT, role.upper(), ORG, uid),
            )

        cur.execute(
            """INSERT INTO public.companies (id, name, inn, kpp, ogrn, legal_address,
                   actual_address, okved, bank_name, bank_bik, bank_account, phone, email,
                   ceo_name, ceo_position, tax_regime)
               VALUES (%s, 'ООО «Северный Дом»', '7701234567', '770101001', '1157746123456',
                       '125009, Москва, ул. Большая Дмитровка, д. 9, оф. 412',
                       '125009, Москва, ул. Большая Дмитровка, д. 9, оф. 412', '68.31',
                       'ПАО Сбербанк', '044525225', '40702810138000012345',
                       '+7 495 120-45-00', 'hello@severnydom.example',
                       'Морозова Анна Сергеевна', 'Генеральный директор', 'USN')
               ON CONFLICT (id) DO NOTHING""",
            (COMPANY,),
        )
        cur.execute(
            """INSERT INTO public.companies (id, name, inn, kpp, ogrn, legal_address,
                   actual_address, okved, phone, email, ceo_name, ceo_position, tax_regime)
               VALUES (%s, 'ООО «Гринвуд Девелопмент»', '7709988776', '770901001',
                       '1187746998877', '115088, Москва, ул. Шарикоподшипниковская, д. 4',
                       '115088, Москва, ул. Шарикоподшипниковская, д. 4', '41.20',
                       '+7 495 120-55-90', 'office@greenwood.example',
                       'Ковалёв Дмитрий Игоревич', 'Коммерческий директор', 'OSNO')
               ON CONFLICT (id) DO NOTHING""",
            (COUNTERPARTY,),
        )

        for cid, first, last, phone, email, status in CLIENTS:
            cur.execute(
                """INSERT INTO app.clients (client_id, tenant_id, first_name, last_name,
                       phone, email, client_type, qualification_status, assigned_agent_id)
                   VALUES (%s, %s, %s, %s, %s, %s,
                           CASE WHEN %s = '' THEN 'LEGAL_ENTITY' ELSE 'INDIVIDUAL' END,
                           %s, %s)
                   ON CONFLICT (client_id) DO NOTHING""",
                (cid, TENANT, first, last, phone, email, last, status, AGENT),
            )

        for pid, cadastral, ptype, address, area, status in PROPERTIES:
            cur.execute(
                """INSERT INTO app.properties (property_id, tenant_id, cadastral_number,
                       property_type, status, address_raw, address_parsed, total_area,
                       living_area, floor, floors_total, build_year, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (property_id) DO NOTHING""",
                (pid, TENANT, cadastral, ptype, status, address,
                 '{"city": "Москва"}', area, round(area * 0.62, 1), 12, 24, 2019, ADMIN),
            )

        for did, number, stage, pid, price, deposit, commission, days in DEALS:
            cur.execute(
                """INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage,
                       property_id, lead_agent_id, transaction_price, deposit_amount,
                       commission_expected, target_closing_date, created_by, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           clock_timestamp() - %s * interval '1 day')
                   ON CONFLICT (deal_id) DO NOTHING""",
                (did, TENANT, number, stage, pid, AGENT, price, deposit, commission,
                 today + timedelta(days=days), ADMIN, 20 - days // 5),
            )

        cur.execute(
            """INSERT INTO compliance.company_organization_mapping
                 (organization_id, company_id, is_default, status, created_by)
               VALUES (%s, %s, true, 'active', 'seed')
               ON CONFLICT (organization_id, company_id) DO NOTHING""",
            (ORG, COMPANY),
        )

        parties = {
            DEALS[0][0]: CLIENTS[0][0],
            DEALS[1][0]: CLIENTS[1][0],
            DEALS[2][0]: CLIENTS[2][0],
        }
        for deal_id, client_id in parties.items():
            cur.execute(
                """INSERT INTO app.deal_parties (deal_id, tenant_id, role, client_id)
                   VALUES (%s, %s, 'BUYER', %s)
                   ON CONFLICT DO NOTHING""",
                (deal_id, TENANT, client_id),
            )

        for doc_id, deal_id, dtype, title, state in DOCUMENTS:            cur.execute(
                """INSERT INTO app.documents (document_id, tenant_id, deal_id, document_type,
                       title, lifecycle_state, is_confidential, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, false, %s)
                   ON CONFLICT (document_id) DO NOTHING""",
                (doc_id, TENANT, deal_id, dtype, title, state, ADMIN),
            )

        conn.commit()

    print("seeded: tenant", TENANT, "org", ORG)
    print("login:", "admin@realtoros.local", "/", PASSWORD)


if __name__ == "__main__":
    try:
        seed()
    except Exception as exc:  # noqa: BLE001 - seed script reports the failure verbatim
        print(f"seed failed: {exc}", file=sys.stderr)
        raise
