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
    # Filed in the workspace but not yet attached to any deal — exercises POST
    # /deals/{id}/documents/attach.
    ("88888888-8888-4888-8888-888888888884", None,
     "DKP", "Проект ДКП — Пресненская наб., 12", "UPLOADED"),
]

#: Requirement catalog (app.document_requirements). ``document_type`` uses the
#: same vocabulary as app.documents.document_type so attachment matches by type.
REQUIREMENTS = [
    ("d6f36b77-6bdc-4345-a5c5-84e618086716", "PURCHASE", "DKP",
     "Договор купли-продажи", True, 10),
    ("d58e9604-3342-4535-afde-079ce5a1918c", "PURCHASE", "EGRN_EXTRACT",
     "Выписка ЕГРН", True, 20),
    ("e35ae1d9-f26e-40b8-9016-51f42901e983", "PURCHASE", "PASSPORT",
     "Паспорт покупателя", True, 30),
    ("f8a1c3d5-27b9-4e0a-8c3d-5f7b9a1c3e50", "MORTGAGE", "MORTGAGE_APPROVAL",
     "Одобрение ипотеки банком", True, 10),
]

#: First stored version of each demo document (app.document_versions).
DOCUMENT_VERSIONS = [
    ("88888888-8888-4888-8888-888888888881", 1,
     "storage/dev/passport-sokolova.pdf", "passport-sokolova.pdf",
     482_113, "application/pdf",
     "c92c7d176cec49bebb74b9077178c9bd827ccac1636e7361f79466f701e9c1e7"),
    ("88888888-8888-4888-8888-888888888882", 1,
     "storage/dev/egrn-presnya.pdf", "egrn-presnya.pdf",
     1_204_887, "application/pdf",
     "3bfb247fec11d63019d4bbefd82f65c821ed4404177f4778ffd2e5252f888f38"),
    ("88888888-8888-4888-8888-888888888883", 1,
     "storage/dev/mortgage-sberbank.pdf", "mortgage-sberbank.pdf",
     311_402, "application/pdf",
     "b649ca35007a65d532f9fd729c0157d7224911dd1a6f7fcd642c48ccac94af51"),
]

#: Completeness tracker for the mortgage deal (app.deal_document_packages).
DEAL_PACKAGES = [
    ("77777777-7777-4777-8777-777777777772", "d6f36b77-6bdc-4345-a5c5-84e618086716",
     None, "missing"),
    ("77777777-7777-4777-8777-777777777772", "f8a1c3d5-27b9-4e0a-8c3d-5f7b9a1c3e50",
     "88888888-8888-4888-8888-888888888883", "uploaded"),
    ("77777777-7777-4777-8777-777777777772", "d58e9604-3342-4535-afde-079ce5a1918c",
     None, "missing"),
]

#: Demo deal timeline (app.deal_timeline_events).
TIMELINE_EVENTS = [
    ("77777777-7777-4777-8777-777777777772", "deal_created", "Сделка создана",
     "Сделка создана из заявки на ипотеку", 3),
    ("77777777-7777-4777-8777-777777777772", "document_attached", "Загружен ДКП",
     "Документ привязан к карточке сделки", 2),
    ("77777777-7777-4777-8777-777777777771", "document_attached",
     "Загружена выписка ЕГРН", "Выписка ЕГРН загружена и распознана", 1),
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

        for doc_id, deal_id, dtype, title, state in DOCUMENTS:
            cur.execute(
                """INSERT INTO app.documents (document_id, tenant_id, deal_id, document_type,
                       title, lifecycle_state, is_confidential, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, false, %s)
                   ON CONFLICT (document_id) DO NOTHING""",
                (doc_id, TENANT, deal_id, dtype, title, state, ADMIN),
            )

        for req_id, deal_type, doc_type, label, required, order in REQUIREMENTS:
            cur.execute(
                """INSERT INTO app.document_requirements
                       (id, deal_type, document_type, label, is_required, sort_order)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO NOTHING""",
                (req_id, deal_type, doc_type, label, required, order),
            )

        for doc_id, version, path, name, size, mime, sha in DOCUMENT_VERSIONS:
            cur.execute(
                """INSERT INTO app.document_versions
                       (document_id, tenant_id, version_number, storage_path, file_name,
                        file_size_bytes, mime_type, sha256_hash, uploaded_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (document_id, version_number) DO NOTHING""",
                (doc_id, TENANT, version, path, name, size, mime, sha, ADMIN),
            )

        for deal_id, req_id, doc_id, status in DEAL_PACKAGES:
            cur.execute(
                """INSERT INTO app.deal_document_packages
                       (tenant_id, deal_id, requirement_id, document_id, status,
                        attached_by, attached_at)
                   VALUES (%s, %s, %s, %s, %s, %s,
                           CASE WHEN %s IS NULL THEN NULL ELSE clock_timestamp() END)
                   ON CONFLICT (deal_id, requirement_id) DO NOTHING""",
                (TENANT, deal_id, req_id, doc_id, status, ADMIN, doc_id),
            )

        for deal_id, event_type, title, description, days_ago in TIMELINE_EVENTS:
            cur.execute(
                """INSERT INTO app.deal_timeline_events
                       (tenant_id, deal_id, event_type, source_component, actor_id,
                        title, description, created_at, updated_at)
                   SELECT %s, %s, %s, 'seed', %s, %s, %s,
                          clock_timestamp() - %s * interval '1 day',
                          clock_timestamp() - %s * interval '1 day'
                    WHERE NOT EXISTS (
                        SELECT 1 FROM app.deal_timeline_events e
                         WHERE e.deal_id = %s AND e.event_type = %s
                           AND e.deleted_at IS NULL
                    )""",
                (TENANT, deal_id, event_type, ADMIN, title, description,
                 days_ago, days_ago, deal_id, event_type),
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
