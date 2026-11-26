-- Organization / company mapping — READ ONLY report
--
-- Run against the target database with a read-only role. No writes, no
-- auto-provisioning, no data fixes. Contracts it verifies (Gate C / Gate D):
--   * one organization ↔ one company, via
--       compliance.organization_profiles.organization_id  ==  public.companies.id
--   * an organization without a profile cannot promote documents
--     (fail-closed ACCOUNTING_TENANT_UNMAPPED),
--   * deals.organization_id is nullable; NULL means "no tenant linkage".
--
-- psql -v ON_ERROR_STOP=1 -f org-company-mapping-report.sql

\echo '== 1. totals =='
SELECT
    (SELECT count(*) FROM public.companies)                              AS companies_total,
    (SELECT count(*) FROM compliance.organization_profiles)              AS profiles_total,
    (SELECT count(*) FROM public.deals)                                  AS deals_total,
    (SELECT count(*) FROM public.deals WHERE organization_id IS NULL)    AS deals_without_org;

\echo '== 2. organisations without a compliance profile (would fail Gate D) =='
SELECT c.id AS company_id, c.name
FROM public.companies c
LEFT JOIN compliance.organization_profiles p ON p.organization_id = c.id
WHERE p.organization_id IS NULL
ORDER BY c.id;

\echo '== 3. duplicate profile rows per organisation (expected: none) =='
SELECT organization_id, count(*) AS profiles
FROM compliance.organization_profiles
GROUP BY organization_id
HAVING count(*) > 1
ORDER BY profiles DESC;

\echo '== 4. profiles pointing at a non-existent company (dangling mapping) =='
SELECT p.organization_id
FROM compliance.organization_profiles p
LEFT JOIN public.companies c ON c.id = p.organization_id
WHERE c.id IS NULL
ORDER BY p.organization_id;

\echo '== 5. deal tenant distribution (NULL = no organisation linkage) =='
SELECT
    CASE WHEN organization_id IS NULL THEN '<null>' ELSE 'mapped' END AS state,
    count(*) AS deals
FROM public.deals
GROUP BY 1
ORDER BY 1;

\echo '== 6. per-tenant document intake spread (sanity: one company per org) =='
SELECT company_id, count(*) AS intake_rows
FROM accounting.document_intake
GROUP BY company_id
ORDER BY intake_rows DESC
LIMIT 20;
