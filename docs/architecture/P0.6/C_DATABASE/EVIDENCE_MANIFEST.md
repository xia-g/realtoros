# EVIDENCE MANIFEST — P0.6-C DATABASE ARCHITECTURE

**Package:** P0.6-C — Database Architecture  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Baseline Git Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** PROPOSED — R2-R2 REMEDIATED (P0.6-C-R2-R2), PENDING RE-REVIEW  
**Remediation Date:** 2026-11-22 — regenerated: hashes AND sizes recomputed together  

---

## 1. Specification artifacts (C00–C18 + package report + remediation reports)

| Artifact | Size (bytes) | SHA-256 |
|---|---|---|
| `C00_PACKAGE_C_MANDATED_REQUIREMENTS.md` | 3641 | `87f3ca5c1f6c7c7daca076d5161ccb743ffb8c5f6b16c021dbac1f206aecd5fb` |
| `C01_DATABASE_ARCHITECTURE_OVERVIEW.md` | 12603 | `b3c6435be0b5012161fbfeccf962a0dc2bffdee353feee8402701479b9b3d446` |
| `C02_SCHEMA_AND_NAMESPACE_STRATEGY.md` | 10581 | `4ea19d5e41357b75098dbecf46b8c38d1a6c9e2f3cb24a505acabe080d6c22c8` |
| `C03_AGGREGATE_PERSISTENCE_MAPPING.md` | 150312 | `08015ed867c00ee01d944c0e991a462d3922664ccc42434073687da67d6362fe` |
| `C04_TENANCY_AND_RLS_ARCHITECTURE.md` | 83275 | `75c4bd4872e29b7f5e370715a932355fde213fa3bc46dbe5a26502884d5ce082` |
| `C05_RELATIONSHIPS_AND_INTEGRITY.md` | 71076 | `693196a9dd49d37f4eb6c936acda1848ddc3a4d594a27c0c82234ebdba58d427` |
| `C06_INDEX_AND_CONSTRAINT_STRATEGY.md` | 41968 | `89d6c1b96170a9fbcd8278db612a10427c6302dcc00b0e2211606cadf071b976` |
| `C07_EXTRACTED_DATA_HYBRID_STORAGE.md` | 15679 | `57dd68c481a3befc79a5ad3b74d588a50adaf38dc313c7c82676ad481a87b89b` |
| `C08_TRANSACTIONAL_OUTBOX_ARCHITECTURE.md` | 75502 | `3a19e5768551f268feb79d7125786ba51733cfd281d88a1e9e4a321d3b884466` |
| `C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md` | 69354 | `84ef96fa94ff20b8f4cebe56441a18ef949e95adebd5d924a6ff43a55c3d5e11` |
| `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md` | 170498 | `2ce0934fb7461f2aca4452f5dece3035bd12dbf6cd472c4245834643feac0502` |
| `C11_DATABASE_SECURITY_MODEL.md` | 26244 | `7107453ec5427dbd2401e2e191045c963b239186d702d38a96e3ef829e0f2b4b` |
| `C12_VERIFICATION_AND_TEST_STRATEGY.md` | 15009 | `8e54dad31e8b3ff4ef24af2a160db442c235c98fbcf5ef8ccb95231802da07d0` |
| `C13_DATABASE_DECISIONS.md` | 104079 | `9e2397210636c185b0fb3575c6cc8afafe85795e1f87d59ac29360eb97a5da8a` |
| `C14_OPEN_QUESTIONS_AND_RISKS.md` | 9537 | `25f7389b7cfe01667c97c9406f310edff714f9c6ac6c44b46a20ddaa3baf8555` |
| `C15_PACKAGE_D_HANDOFF.md` | 33634 | `1b4c33128a13424d77f6c9dd0fdbf7821191c2b9ba5927d220d477dc58cc8d6e` |
| `C16_RP_TRACEABILITY_MATRIX.md` | 38785 | `4aef66b81493feca60ab99b8ad2d418ad63f5468b8dc248441c082f8d1216c27` |
| `C17_DATABASE_ARCHITECTURE_DIAGRAMS.md` | 30945 | `57af13e4a924808e3564097b527e4935027deb0a8f51783985efa319cee22bee` |
| `C18_INVARIANT_ENFORCEMENT_MATRIX.md` | 22564 | `9ee6e2e662af12555ef9eca6c91d47be16243add99dd8e16de793a0d030afd43` |
| `P0_6_C_DATABASE_ARCHITECTURE_REPORT.md` | 8927 | `8a58badb2bedffde1bc4310062f025108631828f00534c2e33394b845d4c0ef7` |
| `R1_REMEDIATION_REPORT.md` | 25394 | `fcfbfec9c27f8196c0c206e598b544ff8dca811866ba94c4cc39a7da624ed816` |
| `R2_R_REMEDIATION_REPORT.md` | 13413 | `6a87354e297b6045f0ed6868a86f6f499f96e5f463dc98517d4dab13debb6d5b` |
| `R2_R2_REMEDIATION_REPORT.md` | 5225 | `8d576d95838d640972d6c5892e56d5732c2e4d2cb584d08b214e33cf5b421601` |
| `R2_R2_RLS_POLICY_ANALYSIS.md` | 8054 | `7a94b0095a263daf80108be6e43b6bcb70d84e3cd410a742b5772d4e5d4ba9a0` |
| `R2_R2_FINDINGS_REGISTER_RECONCILIATION.md` | 6684 | `972bb3c30d94d736c95dc8c19e00b903edee2da5af83b66138d795c3e80e2cc5` |
| `R2_R2_BIND_SESSION_CONTRACT_RECONCILIATION.md` | 6228 | `6883603b46604e5c24cf44f17e6281f7584ae6e2879becab782105a3b91c90fc` |
| `R2_R2_AGGREGATE_PERSISTENCE_TRACEABILITY.md` | 12641 | `326c7ab7b47091841d3ec6c4007afd77a4182048cb0b67e80a6b6dde084c0d2e` |

## 2. Diagram sources (editable Mermaid — PC-TH-10)

| Diagram | Size (bytes) | SHA-256 |
|---|---|---|
| `diagram-01-cluster-namespace-topology.mmd` | 1899 | `d97ae3baae7fbdfd809dab65fd678285dc16d4915b5a9675078394e1a638649c` |
| `diagram-02-rls-isolation-flow.mmd` | 1832 | `7004cf2de0cf1810d6298a5b8123e293abf9847e23198a75a42960770a19c2b9` |
| `diagram-03-core-entity-relationship.mmd` | 2240 | `a19e5c7d0aa2313b5d290759e9578d0ae3cd8e4ee208472a498a4849a6ef987e` |
| `diagram-04-transactional-outbox.mmd` | 2072 | `76c33143de80ddca799f4e1d3a61e1f861958b5f716fb9145e4c0f4b88278ec4` |
| `diagram-05-hybrid-extracted-storage.mmd` | 1430 | `7bcb9c0f226482165ef1a63ad6e6b53334ece23e22bb76fb9d2c33130d74f384` |
| `diagram-06-ledger-immutability.mmd` | 1601 | `170097de1178e1eb4760e592b22337e54efebe65f0899fb80cefe85627698754` |
| `diagram-07-rls-policy-pair.mmd` | 2344 | `5b6ac0e98f476dc72067e80a6f93d26d019c8c75f1400dcbb192b39f8b47b884` |
| `diagram-08-outbox-lease-dedup-sequence.mmd` | 3047 | `ecf1ff25ee2bfce4827e30412c90daddb46feb366a621d963a58d1b989e18e33` |

## 3. Historical review artifacts (read-only, not re-issued)

| Artifact | Size (bytes) | SHA-256 |
|---|---|---|
| `independent_review/P0_6_C_INDEPENDENT_ARCHITECTURE_REVIEW.md` | 20476 | `0532e73738fdc25ad2196db446c716f03bbf4834c78a7b8edeb6049e5c82b747` |
| `independent_review/P0_6_C_OUTBOX_AND_STORAGE_REVIEW.md` | 18107 | `0fde002711d879277f5ba22bbe14f3e3d9002ad367daa96503f0628497686911` |
| `independent_review/P0_6_C_PERSISTENCE_AND_INVARIANT_REVIEW.md` | 15216 | `590d211d202f9fa47ec0a3fff9df3615d7fc0a60dfa59b927b77c86fded334d1` |
| `independent_review/P0_6_C_REVIEW_EVIDENCE.md` | 8034 | `15555088753d2ce46cb6e268b8896336e959a12e3737e4b7d8aa2a0d502b8b86` |
| `independent_review/P0_6_C_TENANCY_AND_SECURITY_REVIEW.md` | 16400 | `21bae5a1fc3285cd54a1d2caf8050a08c450234f40f8f04e39980a81eb403808` |
| `independent_review/P0_6_C_TRACEABILITY_AND_HANDOFF_REVIEW.md` | 16138 | `42460667deabcce914d5142fba03e0d51aea24585c208a8038f9f5e9ffc10948` |

---

## 4. Verification command

```bash
cd docs/architecture/P0.6/C_DATABASE
grep -E '^\| `(C[0-9]{2}_|P0_6_C_|R[0-9]_|diagram-|independent_review/)' EVIDENCE_MANIFEST.md \
  | tr -d '` ' | awk -F'|' '{print $4 "  " $2}' | sha256sum -c
```

## 5. Scope statement

Integrity of these files proves only that the documents are the ones that were reviewed.
It proves **nothing** about database behaviour: no instance was created, no DDL executed,
no policy, trigger or partition was ever exercised. See C12 §2 for the status vocabulary
and C12 §10 for the honest summary of what remains unverified.
