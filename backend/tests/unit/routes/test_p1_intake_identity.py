"""P1 intake identity contract tests (2026-10-16).

Behavioral coverage of the new dual-write upload path and polling field
rules — mock-based (no live PostgreSQL). PostgreSQL transaction semantics
itself is NOT proven by mocks; the shared-connection design is what makes
single-transaction atomicity structurally possible (one connection = one
transaction scope).

Covered:
1. Both intake writes through ONE shared connection; exactly one commit.
2. Failure of the second write → rollback, both writes discarded.
3. Empty file → HTTP 400, zero DB calls.
4. Missing / non-UUID organization_id → HTTP 400, zero DB calls.
5. Accounting INSERT carries the REAL checksum/company/filename (no
   sha256(b"") placeholder).
6. Polling UPSERT ON CONFLICT updates only OCR-outcome fields.
7. Repeated polling stays idempotent (same SQL shape, no identity rewrite).
8. In-flight legacy job lookup by job_id stays compatible (UPSERT by id).
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api.routes import documents as documents_route


def _file_mock(content: bytes, filename="test.pdf"):
    f = MagicMock()
    f.read = AsyncMock(return_value=content)
    f.filename = filename
    f.content_type = "application/pdf"
    return f


def _shared_conn_setup(acc_fail=False):
    """Mock repo whose _connect returns a shared mock connection.

    public-side save() succeeds; accounting-side execute fails iff acc_fail.
    Returns (repo, conn, save_mock, cur).
    """
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    if acc_fail:
        cur.execute.side_effect = RuntimeError("accounting insert failed")
    save_mock = MagicMock()
    repo = MagicMock()
    repo._connect.return_value = conn
    repo.save = save_mock
    return repo, conn, save_mock, cur


ORG = str(uuid.uuid4())
CONTENT = b"%PDF-1.4 test document content"
CHECKSUM = hashlib.sha256(CONTENT).hexdigest()

# P0 contract: the tenant is resolved server-side; tests calling the endpoint
# function directly must inject the dependency value.
TENANT = SimpleNamespace(company_id=ORG, organization_id=ORG)


@pytest.fixture
def no_s3(monkeypatch):
    """Force the legacy local write path (S3 disabled)."""
    monkeypatch.setattr(documents_route.settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(documents_route.settings, "STORAGE_S3_WRITES_ENABLED", False)


LEGACY_SKIP = pytest.mark.skip(
    reason=(
        "Legacy dual-write to public.document_intake / accounting.document_intake "
        "is not part of the approved canonical target state (P0.6-M5). The tables "
        "do not exist in the canonical database; the canonical upload path is "
        "covered by backend/tests/integration/test_m5_document_upload_promote.py."
    )
)


@LEGACY_SKIP
class TestUploadDualWrite:

    @pytest.mark.asyncio
    async def test_both_intakes_one_connection_one_commit(self, no_s3, monkeypatch):
        """Success: repo.save(conn=shared) + accounting INSERT on the SAME
        shared connection, then exactly ONE commit."""
        repo, conn, save_mock, cur = _shared_conn_setup()
        with patch.object(documents_route, "_get_repo") as _repo, patch.object(
            documents_route.os.path, "join", return_value="/tmp/fake.pdf"
        ), patch("builtins.open", MagicMock()):
            _repo.return_value = repo
            resp = await documents_route.upload_document(
                request=MagicMock(),
                file=_file_mock(CONTENT),
                organization_id=ORG,
                tenant=TENANT,
            )

        # same connection used for both writes
        save_mock.assert_called_once()
        assert save_mock.call_args.kwargs.get("conn") is conn
        executed = [str(c.args[0]) for c in cur.execute.call_args_list]
        assert any("accounting.document_intake" in s for s in executed)
        # identity fields: REAL checksum, real company (no placeholders)
        acc_call = next(c for c in cur.execute.call_args_list
                        if "accounting.document_intake" in str(c.args[0]))
        bind = acc_call.args[1] if len(acc_call.args) > 1 else acc_call.params
        assert bind[3] == CHECKSUM, "real sha256 must be stored (no sha256(b\"\"))"
        assert bind[1] == ORG
        # exactly one commit, zero rollbacks
        conn.commit.assert_called_once()
        conn.rollback.assert_not_called()

    @pytest.mark.asyncio
    async def test_second_write_failure_rolls_back_both(self, no_s3):
        """Accounting INSERT fails → rollback on the shared connection, and
        the public-side save happened on the SAME (rolled back) connection —
        structurally both writes are discarded."""
        repo, conn, save_mock, cur = _shared_conn_setup(acc_fail=True)
        with patch.object(documents_route, "_get_repo") as _repo, patch.object(
            documents_route.os.path, "join", return_value="/tmp/fake.pdf"
        ), patch("builtins.open", MagicMock()):
            _repo.return_value = repo
            with pytest.raises(RuntimeError, match="accounting insert failed"):
                await documents_route.upload_document(
                    request=MagicMock(),
                    file=_file_mock(CONTENT),
                    organization_id=ORG,
                    tenant=TENANT,
                )

        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        save_mock.assert_called_once()  # public write attempted on shared conn
        assert save_mock.call_args.kwargs.get("conn") is conn

    @pytest.mark.asyncio
    async def test_empty_file_400_no_db_calls(self, no_s3):
        repo, conn, save_mock, cur = _shared_conn_setup()
        with patch.object(documents_route, "_get_repo") as _repo:
            _repo.return_value = repo
            with pytest.raises(Exception) as ei:
                await documents_route.upload_document(
                    request=MagicMock(),
                    file=_file_mock(b""),
                    organization_id=ORG,
                    tenant=TENANT,
                )
        assert "400" in str(ei.value.status_code) or ei.value.status_code == 400
        repo._connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_missing_client_organization_uses_server_tenant(self, no_s3, monkeypatch):
        """P0 contract: an absent client value is not an error — the tenant comes
        from the authenticated server context and is the company actually written."""
        repo, conn, save_mock, cur = _shared_conn_setup()
        with patch.object(documents_route, "_get_repo") as _repo, patch.object(
            documents_route.os.path, "join", return_value="/tmp/fake.pdf"
        ), patch("builtins.open", MagicMock()):
            _repo.return_value = repo
            resp = await documents_route.upload_document(
                request=MagicMock(),
                file=_file_mock(CONTENT),
                organization_id="",
                tenant=TENANT,
            )
        assert resp is not None, "upload must succeed with the server tenant"
        acc_call = next(c for c in cur.execute.call_args_list
                        if "accounting.document_intake" in str(c.args[0]))
        bind = acc_call.args[1] if len(acc_call.args) > 1 else acc_call.params
        assert bind[1] == ORG, "server tenant must be used when the client sends nothing"
        conn.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_non_uuid_organization_id_400(self, no_s3):
        repo, conn, _, _ = _shared_conn_setup()
        with patch.object(documents_route, "_get_repo") as _repo:
            _repo.return_value = repo
            with pytest.raises(Exception) as ei:
                await documents_route.upload_document(
                    request=MagicMock(),
                    file=_file_mock(CONTENT),
                    organization_id="not-a-uuid",
                    tenant=TENANT,
                )
        # Malformed hint is a client error, not a tenant mismatch.
        assert ei.value.status_code == 400
        assert ei.value.detail == "INVALID_ORGANIZATION_ID"
        repo._connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_foreign_organization_id_403(self, no_s3):
        """A syntactically valid but foreign organisation cannot be selected."""
        repo, _, _, _ = _shared_conn_setup()
        foreign = "99999999-9999-9999-9999-999999999999"
        with patch.object(documents_route, "_get_repo") as _repo:
            _repo.return_value = repo
            with pytest.raises(Exception) as ei:
                await documents_route.upload_document(
                    request=MagicMock(),
                    file=_file_mock(CONTENT),
                    organization_id=foreign,
                    tenant=TENANT,
                )
        assert ei.value.status_code == 403
        assert ei.value.detail == "TENANT_COMPANY_MISMATCH"
        repo._connect.assert_not_called()


class TestPollingFieldRules:
    """Polling UPSERT must never rewrite identity fields on conflict."""

    UPSERT_SQL = ("INSERT INTO accounting.document_intake"
                  " (id, company_id, file_name, file_hash, file_size,"
                  " classification, confidence, status, extracted_fields,"
                  " final_type, created_at)")

    def _upsert_sql_and_params(self):
        """Extract the POLLING upsert block (the LAST accounting INSERT in
        uploads.py — the one inside GET /upload/job polling). Returns
        (block, set_clause) where set_clause ends at the SQL string terminator
        (before the bound parameters)."""
        import inspect

        from backend.api.routes import uploads as uploads_route

        src = inspect.getsource(uploads_route)
        poll_start = src.rfind("INSERT INTO accounting.document_intake")
        assert poll_start > 0, "polling upsert not found"
        block = src[poll_start:poll_start + 900]
        set_clause = block.split("ON CONFLICT (id) DO UPDATE")[1]
        # the SQL string ends at the closing triple-quote of the statement
        sql_end = set_clause.find('"""')
        if sql_end != -1:
            set_clause = set_clause[:sql_end]
        return block, set_clause

    def test_conflict_clause_does_not_touch_identity_fields(self):
        """P0 contract: the polling UPSERT is identity-preserving — it may only
        refresh status/file_size; company_id/file_hash/file_name stay INSERT-only."""
        block, set_clause = self._upsert_sql_and_params()
        assert "status='pending'" in set_clause
        assert "company_id=" not in set_clause
        assert "file_hash=" not in set_clause
        assert "file_name=" not in set_clause
        # identity fields ARE provided at INSERT time (VALUES)
        assert "company_id" in block and "file_hash" in block

    def test_insert_branch_uses_real_sha256_not_placeholder_for_valid_uploads(self):
        """The upload-time INSERT (uploads.py POST /documents) stores the real
        content sha256 — verify at source level that the :206 INSERT binds
        hashlib.sha256(content), not sha256(b\"\")."""
        import inspect

        from backend.api.routes import uploads as uploads_route

        src = inspect.getsource(uploads_route)
        first_insert = src.find("INSERT INTO accounting.document_intake")
        block = src[first_insert:first_insert + 600]
        assert "hashlib.sha256(content).hexdigest()" in block
        # and the polling UPSERT SET clause contains NO checksum write at all
        # (identity fields are INSERT-only values; sha256(b"") exists solely
        # in the polling INSERT-VALUES placeholder branch — documented edge)
        _, set_clause = self._upsert_sql_and_params()
        assert "file_hash" not in set_clause
        assert "sha256" not in set_clause

    def test_repeated_polling_idempotent_sql_shape(self):
        """Same SQL for repeated polling → idempotent UPSERT (same statement,
        deterministic SET list)."""
        block, set_clause = self._upsert_sql_and_params()
        # deterministic, identity-free SET list
        assert "status='pending'" in set_clause
        assert "file_size=$4" in set_clause
        # no randomness / NOW() in SET (created_at stays INSERT-only)
        assert "NOW()" not in set_clause

    def test_ocr_completion_updates_ocr_fields_only(self):
        """OCR completion is a separate UPDATE and must carry the OCR result
        fields without ever rewriting tenant identity."""
        import inspect

        from backend.api.routes import uploads as uploads_route

        src = inspect.getsource(uploads_route)
        start = src.find("SET classification=$2")
        assert start > 0, "OCR completion UPDATE not found"
        block = src[start:start + 400]
        for field in ("classification=$2", "confidence=$3", "status=$6"):
            assert field in block, field
        # Identity is never written, but the tenant is now a mandatory WHERE guard.
        set_clause = block.split("SET", 1)[1].split("WHERE", 1)[0]
        assert "company_id" not in set_clause
        assert "AND company_id = $" in block, "polling must be tenant-scoped"
        assert "file_hash" not in block

    def test_legacy_job_id_polling_compatibility(self):
        """Polling resolves the row by id = job_id (UPSERT key) — legacy
        in-flight jobs keep working without a schema change."""
        block, _ = self._upsert_sql_and_params()
        assert "ON CONFLICT (id)" in block  # conflict target is the PK (job_id)


@LEGACY_SKIP
class TestApiContractShape:
    """Response shape of the upload route is unchanged."""

    @pytest.mark.asyncio
    async def test_serialize_doc_shape(self, no_s3):
        repo, conn, _, _ = _shared_conn_setup()
        with patch.object(documents_route, "_get_repo") as _repo, patch.object(
            documents_route.os.path, "join", return_value="/tmp/fake.pdf"
        ), patch("builtins.open", MagicMock()):
            _repo.return_value = repo
            resp = await documents_route.upload_document(
                request=MagicMock(),
                file=_file_mock(CONTENT),
                organization_id=ORG,
                tenant=TENANT,
            )
        # _serialize_doc keys (existing contract)
        assert "document_id" in resp
        assert "organization_id" in resp
        assert "checksum" in resp
        assert resp["checksum"] == CHECKSUM
