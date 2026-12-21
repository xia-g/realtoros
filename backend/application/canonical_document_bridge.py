"""Bridge from the OCR intake pipeline to the canonical document model.

``accounting.document_intake`` is created by the upload endpoint and carries
the OCR result; ``app.documents`` + ``app.document_versions`` are the canonical
rows every deal-level operation (attach, timeline, accounting) works with.

The file itself is not copied: the intake already stored it (``storage_uri`` in
``public.document_intake``), so the canonical version row points at the same
path. The link is kept in ``accounting.document_intake.canonical_document_id``
(migration 113) so a second poll returns the same document id.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_SELECT_INTAKE = text(
    """
    SELECT i.canonical_document_id::text AS canonical_document_id,
           i.file_name, i.file_hash, i.mime_type, i.file_size, i.final_type,
           i.classification,
           p.storage_uri, p.original_filename, p.size_bytes, p.checksum
      FROM accounting.document_intake i
      LEFT JOIN public.document_intake p ON p.document_id = i.id::text
     WHERE i.id = CAST(:document_id AS uuid)
    """
)

_INSERT_DOCUMENT = text(
    """
    INSERT INTO app.documents (
        document_id, tenant_id, document_type, title, lifecycle_state,
        version, created_by, updated_by
    ) VALUES (
        CAST(:document_id AS uuid), CAST(:tenant_id AS uuid), :document_type, :title,
        'ANALYZED', 1, CAST(:user_id AS uuid), CAST(:user_id AS uuid)
    )
    ON CONFLICT (document_id) DO NOTHING
    """
)

_INSERT_VERSION = text(
    """
    INSERT INTO app.document_versions (
        version_id, document_id, tenant_id, version_number, storage_path,
        file_name, file_size_bytes, mime_type, sha256_hash, uploaded_by
    ) VALUES (
        CAST(:version_id AS uuid), CAST(:document_id AS uuid), CAST(:tenant_id AS uuid),
        1, :storage_path, :file_name, :file_size, :mime_type, :sha256, CAST(:user_id AS uuid)
    )
    ON CONFLICT (version_id) DO NOTHING
    """
)

_SELECT_EXISTING_BY_FILE = text(
    """
    SELECT CAST(d.document_id AS text) AS document_id
      FROM app.documents d
      JOIN app.document_versions v ON v.document_id = d.document_id
     WHERE d.tenant_id = CAST(:tenant_id AS uuid)
       AND d.deleted_at IS NULL
       AND (
            (v.sha256_hash <> '' AND v.sha256_hash = :sha)
            OR v.storage_path = :path
       )
     ORDER BY d.created_at
     LIMIT 1
    """
)

_UPDATE_LINK = text(
    """
    UPDATE accounting.document_intake
       SET canonical_document_id = CAST(:canonical_document_id AS uuid)
     WHERE id = CAST(:document_id AS uuid)
    """
)

_DOCUMENT_ALIVE = text(
    """
    SELECT 1 FROM app.documents
     WHERE document_id = CAST(:canonical_document_id AS uuid)
       AND deleted_at IS NULL
    """
)


#: The import wizard creates the card at upload time, when the type is still
#: unknown ("other") and the title is the file name ("check (4)"). The analysis
#: knows the real type/title later, so the placeholder type is replaced with what
#: the document actually is, and a filename title is replaced with the analysed
#: one — otherwise an ЕГРН extract stays «Другое» and a payment order stays
#: «check (4)» in the deal.
_SELECT_IDENTITY = text(
    """
    SELECT d.document_type, d.title, v.file_name
      FROM app.documents d
      LEFT JOIN app.document_versions v ON v.document_id = d.document_id
     WHERE d.document_id = CAST(:canonical_document_id AS uuid)
     ORDER BY v.version_number
     LIMIT 1
    """
)

_REFRESH_IDENTITY = text(
    """
    UPDATE app.documents
       SET document_type = COALESCE(CAST(:document_type AS text), document_type),
           title = COALESCE(CAST(:title AS text), title),
           updated_at = now(),
           updated_by = CAST(:user_id AS uuid)
     WHERE document_id = CAST(:canonical_document_id AS uuid)
    """
)


async def _refresh_identity(
    session: AsyncSession,
    *,
    canonical_id: str,
    document_type: str | None,
    title: str | None,
    user_id: str | UUID,
) -> None:
    """Best-effort: заменить placeholder-тип и название из имени файла на разобранные.

    Тип меняем, пока он placeholder («other»/«unknown»). Название — пока оно
    пустое или совпадает с именем файла (значит, его никто не задавал вручную).
    """
    title = (title or "").strip()
    type_is_real = bool(document_type) and document_type not in ("other", "unknown")
    if not type_is_real and not title:
        return
    try:
        row = (
            await session.execute(
                _SELECT_IDENTITY, {"canonical_document_id": canonical_id}
            )
        ).mappings().first()
        if row is None:
            return
        current_type = (row["document_type"] or "").strip()
        current_title = (row["title"] or "").strip()
        file_stem = Path(str(row["file_name"] or "")).stem.strip()

        new_type = None
        if type_is_real and (not current_type or current_type in ("other", "unknown")):
            new_type = str(document_type)[:64]
        new_title = None
        title_is_fallback = (not current_title) or (
            bool(file_stem) and current_title == file_stem
        )
        if title and title_is_fallback:
            new_title = title[:500]
        if new_type is None and new_title is None:
            return
        await session.execute(
            _REFRESH_IDENTITY,
            {
                "canonical_document_id": canonical_id,
                "document_type": new_type,
                "title": new_title,
                "user_id": str(user_id),
            },
        )
    except Exception as exc:  # noqa: BLE001 — never fail the apply over a label
        logger.warning("canonical identity refresh failed for %s: %s", canonical_id, exc)


async def ensure_canonical_document(
    session: AsyncSession,
    *,
    tenant_id: str | UUID,
    user_id: str | UUID | None,
    document_id: str,
    document_type: str | None = None,
    title: str | None = None,
) -> str | None:
    """Return the canonical ``app.documents`` id for an intake row.

    Creates the canonical document and its first version when the intake has
    not been linked yet. Returns ``None`` when the intake has no stored file
    (nothing to attach) or the caller has no user identity to attribute it to.
    """
    if not user_id:
        logger.warning("canonical document bridge needs a user id for %s", document_id)
        return None

    row: Any = (
        await session.execute(_SELECT_INTAKE, {"document_id": str(document_id)})
    ).mappings().first()
    if row is None:
        return None
    linked_id = row["canonical_document_id"]
    if linked_id:
        alive = (
            await session.execute(
                _DOCUMENT_ALIVE, {"canonical_document_id": str(linked_id)}
            )
        ).scalar()
        if alive:
            await _refresh_identity(
                session,
                canonical_id=str(linked_id),
                document_type=document_type or row["final_type"],
                title=title,
                user_id=user_id,
            )
            return str(linked_id)
        # Ссылка ведёт на удалённую карточку: документ могли удалить из
        # списка (soft delete), а intake остался. Ищем живую карточку того же
        # файла или создаём новую — иначе прикрепление к сделке падает
        # «Document ... not found».
        logger.info(
            "intake %s canonical link %s is deleted; re-linking", document_id, linked_id
        )

    storage_path = row["storage_uri"]
    if not storage_path:
        logger.info("intake %s has no stored file; canonical link skipped", document_id)
        return None

    # The import wizard uploads the file to /documents/upload before OCR, which
    # already creates a canonical document; the bridge used to add a second one for
    # the same bytes, so every import produced two cards and detaching one looked
    # like «документ пропал из сделки». Reuse the existing row when the file is the
    # same (checksum, or the same object key).
    existing = (
        await session.execute(
            _SELECT_EXISTING_BY_FILE,
            {
                "tenant_id": str(tenant_id),
                "sha": row["checksum"] or row["file_hash"] or "",
                "path": str(storage_path),
            },
        )
    ).mappings().first()
    if existing:
        await session.execute(
            _UPDATE_LINK,
            {"canonical_document_id": existing["document_id"], "document_id": str(document_id)},
        )
        await _refresh_identity(
            session,
            canonical_id=str(existing["document_id"]),
            document_type=document_type or row["final_type"],
            title=title,
            user_id=user_id,
        )
        logger.info(
            "intake %s reuses canonical document %s (same file)", document_id, existing["document_id"]
        )
        return str(existing["document_id"])

    canonical_id = str(uuid4())
    await session.execute(
        _INSERT_DOCUMENT,
        {
            "document_id": canonical_id,
            "tenant_id": str(tenant_id),
            "document_type": (document_type or row["final_type"] or "unknown")[:64],
            "title": (title or row["original_filename"] or row["file_name"] or "")[:500],
            "user_id": str(user_id),
        },
    )
    await session.execute(
        _INSERT_VERSION,
        {
            "version_id": str(uuid4()),
            "document_id": canonical_id,
            "tenant_id": str(tenant_id),
            "storage_path": storage_path,
            "file_name": (row["original_filename"] or row["file_name"] or "")[:255],
            "file_size": int(row["size_bytes"] or row["file_size"] or 0),
            "mime_type": row["mime_type"] or "application/octet-stream",
            "sha256": row["checksum"] or row["file_hash"] or "",
            "user_id": str(user_id),
        },
    )
    await session.execute(
        _UPDATE_LINK,
        {"canonical_document_id": canonical_id, "document_id": str(document_id)},
    )
    return canonical_id
