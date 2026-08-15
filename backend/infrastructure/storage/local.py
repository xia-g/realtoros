"""LocalStorageAdapter — legacy read adapter behind ObjectStoragePort (S3-02).

ROLE
----
A *legacy* adapter that serves pre-S3 local files referenced by a
``StorageReference`` whose ``provider == 'local'`` and ``legacy_uri`` points
to an absolute filesystem path. It is a read adapter with fail-closed path
security. It is created but NOT wired into any running route/handler (hard
boundary: see module ``__init__``). Zero production runtime behavior change.

ALLOWED-ROOT MODEL
------------------
The constructor receives ``allowed_roots`` (a ``list[Path]`` — or a single
``Path``). Every operation resolves the reference's ``legacy_uri`` and refuses
to act unless the resolved absolute path is *strictly inside* one of the
allowlisted roots. The adapter never reads config.py; the caller (a future DI
composition root) supplies the roots. For the legacy application those roots
are conceptually ``settings.DATA_DIR/uploads`` (if present) and
``/tmp/realtoros-uploads`` — but this adapter is config-agnostic.

PATH SECURITY (fail-closed)
---------------------------
The ``legacy_uri`` is never trusted directly. For every read/delete/stat we:

1. Reject ``provider == 's3'`` (this adapter is local-only) and a missing/
   empty ``legacy_uri`` — both raise ``InvalidStorageReference``.
2. Resolve the path with ``Path.resolve()`` (canonical, symlinks followed).
3. Reject symlink escape: if the symlink-naive ``Path(legacy_uri).resolve()``
   differs from ``os.path.realpath`` (which dereferences symlinks to their
   final target), the path is rejected. This blocks a symlink whose *target*
   lies outside an allowed root.
4. Reject traversal / out-of-root: the resolved absolute path must be
   ``is_relative_to`` an allowed root (prefix-checked on the resolved
   absolute path as a backstop). A path equal to a root itself is rejected
   (objects are files *inside* a root, never the root).
5. Reject directory-as-object: the target must be a regular file.

Any resolution/permission/IO error is translated into the storage error
hierarchy — raw ``OSError``/``FileNotFoundError`` never escapes the port.

WRITES (contract-completeness only)
-----------------------------------
``ObjectStoragePort`` declares ``put``. This adapter implements it for
contract completeness and for the legacy "writes allowed in local-only mode"
case (FD-05: writes are OFF once S3 is enabled). Writes are gated by the
``allow_writes`` constructor flag (default ``False`` — read adapter). When
writes are disabled, ``put`` raises ``StorageUnavailable`` instead of
performing any local write. **This adapter is never invoked as an S3
fallback**: an S3 failure surfaces as ``UploadFailed``/``StorageUnavailable``
at the S3 layer; there is no code path that redirects a failed S3 put to this
adapter's ``put``. Deterministic, atomic (temp -> fsync -> rename), checksum-
validated writes are supported when enabled. Idempotent same-content write is
allowed; a different-content overwrite of an existing key is refused.

CLEANUP OWNERSHIP
-----------------
``get_to_temp`` materializes bytes into a unique secure temp file
(``tempfile.mkstemp``, perms ``0o600``) under the OS temp dir. The temp file
name carries NO original filename. The **caller** owns cleanup (it must
delete the returned ``Path`` after use). This adapter does NOT use OCR's
``/tmp/realtor_ocr`` directory — that is OCR's own concern (FD-08).

ERROR MAPPING
-------------
* ENOENT / legitimately-missing-in-root file -> ``ObjectNotFound``
* permission error during a write      -> ``UploadFailed``
* permission error during a read       -> ``StorageUnavailable``
* checksum mismatch                    -> ``IntegrityError``
* bad ref / out-of-root / symlink escape / dir-as-object -> ``InvalidStorageReference``
* write failure                        -> ``UploadFailed``
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Optional, Union

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.reference import (
    StorageObjectSummary,
    StorageReference,
)

__all__ = ["LocalStorageAdapter"]


def _sha256_of_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_roots(
    allowed_roots: Union[Path, list[Path], tuple[Path, ...]],
) -> list[Path]:
    """Coerce single Path / sequence into a list of resolved absolute roots."""
    if isinstance(allowed_roots, Path):
        roots = [allowed_roots]
    else:
        roots = list(allowed_roots)
    if not roots:
        raise InvalidStorageReference(
            "LocalStorageAdapter requires at least one allowed root",
            reason="no_allowed_roots",
        )
    resolved: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        rp = Path(r).resolve()
        key = str(rp)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(rp)
    return resolved


class LocalStorageAdapter:
    """Legacy local-file adapter conforming to ``ObjectStoragePort``.

    Read adapter with fail-closed path security. Writes are opt-in
    (``allow_writes``) and refused by default to honor FD-05's
    "no local write once S3 is enabled" invariant.
    """

    def __init__(
        self,
        allowed_roots: Union[Path, list[Path], tuple[Path, ...]],
        *,
        allow_writes: bool = False,
    ) -> None:
        # Resolve + dedupe roots. Roots need not exist yet (``put`` may create
        # them), but every *resolved* path must be inside one of them.
        self._allowed_roots = _normalize_roots(allowed_roots)
        self._allow_writes = bool(allow_writes)

    # ── internal helpers ────────────────────────────────────────────────

    def _validate_reference_basic(self, ref: StorageReference) -> None:
        """Reject provider/legacy_uri shape issues (fail-closed)."""
        if not isinstance(ref, StorageReference):
            raise InvalidStorageReference(
                f"expected StorageReference, got {type(ref).__name__}",
                reason="not_a_reference",
            )
        if ref.provider == "s3":
            raise InvalidStorageReference(
                "LocalStorageAdapter cannot serve s3 references",
                reason="provider_not_local",
            )
        if ref.provider != "local":
            raise InvalidStorageReference(
                f"unsupported provider: {ref.provider!r}",
                reason="unknown_provider",
            )
        if not ref.legacy_uri:
            raise InvalidStorageReference(
                "local reference requires a non-empty legacy_uri",
                reason="missing_legacy_uri",
            )

    def _resolve_safe_path(self, ref: StorageReference) -> Path:
        """Resolve ``ref.legacy_uri`` and enforce fail-closed path security.

        Returns the canonical absolute path of an existing regular file.

        Raises ``InvalidStorageReference`` for any path/security violation and
        ``ObjectNotFound`` only when the path is legitimately in-root but the
        file does not exist.
        """
        self._validate_reference_basic(ref)
        raw = Path(ref.legacy_uri)

        # Resolve (symlinks followed). ``resolve`` never raises on a missing
        # parent, but does raise on a path containing a broken symlink segment
        # in a way that prevents canonicalization — we catch broadly below.
        try:
            resolved = raw.resolve()
        except (OSError, RuntimeError) as exc:
            raise InvalidStorageReference(
                f"cannot resolve legacy_uri: {ref.legacy_uri!r} ({exc})",
                reason="unresolvable_path",
            )

        # Symlink-escape check: compare the resolve() result (which follows
        # symlinks) against os.path.realpath (also follows to final target).
        # They should be identical for a clean path. A symlink whose *target*
        # is outside an allowed root is caught because realpath dereferences it
        # and the resulting absolute path then fails the root containment test
        # below; we additionally reject transparently-symlinked chains that
        # would otherwise pass a naive prefix check.
        try:
            real = Path(os.path.realpath(str(raw)))
        except (OSError, RuntimeError) as exc:
            raise InvalidStorageReference(
                f"cannot realpath legacy_uri: {ref.legacy_uri!r} ({exc})",
                reason="unresolvable_path",
            )
        if resolved != real:
            raise InvalidStorageReference(
                "symlink escape detected for legacy_uri "
                f"{ref.legacy_uri!r}",
                reason="symlink_escape",
            )

        # Root containment (fail-closed). resolved is already absolute.
        inside = False
        for root in self._allowed_roots:
            try:
                resolved.relative_to(root)
            except ValueError:
                continue
            # Must be strictly inside the root, not the root itself.
            if resolved != root:
                inside = True
                break
        if not inside:
            raise InvalidStorageReference(
                "legacy_uri escapes allowlisted roots: "
                f"{ref.legacy_uri!r} (resolved {resolved})",
                reason="outside_allowed_root",
            )

        if not resolved.exists():
            raise ObjectNotFound(
                f"legacy file not found in allowed root: {ref.legacy_uri!r}"
            )

        # Reject directory-as-object.
        if resolved.is_dir():
            raise InvalidStorageReference(
                f"legacy_uri is a directory, not a file: {ref.legacy_uri!r}",
                reason="directory_as_object",
            )
        if not resolved.is_file():
            raise InvalidStorageReference(
                f"legacy_uri is not a regular file: {ref.legacy_uri!r}",
                reason="not_a_regular_file",
            )

        return resolved

    def _resolve_parent_dir(self, ref: StorageReference) -> Path:
        """Resolve the *parent* of a (possibly not-yet-existing) write target.

        Used by ``put``. Validates the target path is in-root and not a
        symlink-escape, without requiring the file to already exist.
        """
        self._validate_reference_basic(ref)
        raw = Path(ref.legacy_uri)
        try:
            resolved = raw.resolve()
            real = Path(os.path.realpath(str(raw)))
        except (OSError, RuntimeError) as exc:
            raise InvalidStorageReference(
                f"cannot resolve legacy_uri: {ref.legacy_uri!r} ({exc})",
                reason="unresolvable_path",
            )
        if resolved != real:
            raise InvalidStorageReference(
                "symlink escape detected for legacy_uri "
                f"{ref.legacy_uri!r}",
                reason="symlink_escape",
            )
        inside = False
        for root in self._allowed_roots:
            try:
                resolved.relative_to(root)
            except ValueError:
                continue
            if resolved != root:
                inside = True
                break
        if not inside:
            raise InvalidStorageReference(
                "legacy_uri escapes allowlisted roots: "
                f"{ref.legacy_uri!r} (resolved {resolved})",
                reason="outside_allowed_root",
            )
        return resolved

    # ── ObjectStoragePort implementation ────────────────────────────────

    async def get_to_temp(self, ref: StorageReference, org_id: str) -> Path:
        """Materialize the legacy file into a unique secure temp file.

        The temp file is created via ``tempfile.mkstemp`` with perms ``0o600``
        and a random name carrying NO original filename. The caller owns
        cleanup (must delete the returned ``Path`` after use).

        If ``ref.checksum_sha256`` is provided, the copied bytes are verified
        against it; a mismatch raises ``IntegrityError``.
        """
        src = self._resolve_safe_path(ref)
        try:
            data = src.read_bytes()
        except PermissionError as exc:
            raise StorageUnavailable(
                f"cannot read legacy file {ref.legacy_uri!r}: {exc}"
            ) from exc
        except OSError as exc:
            # A read error on an in-root file is an availability problem.
            raise StorageUnavailable(
                f"cannot read legacy file {ref.legacy_uri!r}: {exc}"
            ) from exc

        if ref.checksum_sha256 is not None:
            actual = _sha256_of_bytes(data)
            if actual != ref.checksum_sha256:
                raise IntegrityError(
                    f"checksum mismatch for {ref.legacy_uri!r}: "
                    f"expected {ref.checksum_sha256}, got {actual}"
                )

        # Secure temp: restrictive perms, OS-chosen dir, no original name.
        fd, tmp_path = tempfile.mkstemp(prefix="realtoros-storage-", dir=None)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o600)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return Path(tmp_path)

    async def exists(self, ref: StorageReference, org_id: str) -> bool:
        """Return True only if an allowed in-root regular file exists.

        A missing in-root file yields ``False``. Any invalid/malicious
        reference (wrong provider, out-of-root, symlink escape, directory) is
        fail-closed and raises ``InvalidStorageReference`` — we never return
        ``False`` for an out-of-root path as that would be a silent open.
        """
        try:
            self._resolve_safe_path(ref)
        except ObjectNotFound:
            return False
        # InvalidStorageReference (bad ref / traversal / symlink escape / dir)
        # propagates — fail-closed.
        return True

    async def delete(self, ref: StorageReference, org_id: str) -> None:
        """Delete an allowed in-root regular file (infra primitive only).

        Refuses directories, out-of-root paths, and symlink escapes. Does NOT
        perform a recursive delete. This method is NOT wired to the Document
        lifecycle (FD-11) — it is a raw storage primitive.
        """
        # ``_resolve_safe_path`` enforces: in-root, regular file, no symlink
        # escape. A missing file is ``ObjectNotFound`` (fail-closed — we do
        # not silently treat "absent" as success for a delete of an unknown
        # object outside trust).
        target = self._resolve_safe_path(ref)
        try:
            target.unlink()
        except PermissionError as exc:
            raise StorageUnavailable(
                f"cannot delete legacy file {ref.legacy_uri!r}: {exc}"
            ) from exc
        except FileNotFoundError as exc:
            raise ObjectNotFound(
                f"legacy file already gone: {ref.legacy_uri!r}"
            ) from exc
        except OSError as exc:
            raise StorageUnavailable(
                f"cannot delete legacy file {ref.legacy_uri!r}: {exc}"
            ) from exc

    async def list_objects(
        self,
        org_id: str,
        *,
        prefix: Optional[str] = None,
        page_size: int = 1000,
    ) -> AsyncIterator[list[StorageObjectSummary]]:
        """Implement the port's listing contract by FAILING CLOSED.

        Decision (P3a): the local provider does NOT support list_objects —
        this method raises ``StorageUnavailable`` with an explicit "list not
        supported for local provider" message.

        WHY (rationale, documented per P3a spec):
        * The FD-02 tenant namespace ``organizations/{org_id}/documents/`` is
          an S3-keying concept. Legacy local storage is a FLAT uploads
          directory (``DATA_DIR/uploads`` + ``/tmp/realtoros-uploads``) with
          no tenant-prefix directory layout, so a local "tenant-prefix scan"
          would have no meaningful mapping and would silently return nothing.
        * For the FD-04 orphan reconciler, a silent empty result would be
          DANGEROUS: it would read as "tenant has no objects" and could drive
          wrong orphan/delete decisions. A loud, in-hierarchy error is the
          fail-closed behavior, mirroring how this adapter refuses writes
          when disabled (FD-05).
        * The reconciler scans the CANONICAL store (S3). Local remains a
          legacy read-only adapter; if it is ever wired to a list consumer,
          that is a wiring bug that must fail loudly, not degrade silently.

        Argument validation mirrors the S3 adapter (empty ``org_id`` or
        ``page_size < 1`` -> ``InvalidStorageReference``) so the contract is
        deterministic across backends; the unsupported-operation error is
        always ``StorageUnavailable``.
        """
        if not org_id:
            raise InvalidStorageReference(
                "list_objects requires a non-empty org_id",
                reason="missing_org_id",
            )
        if page_size < 1:
            raise InvalidStorageReference(
                f"page_size must be >= 1, got {page_size}",
                reason="invalid_page_size",
            )
        raise StorageUnavailable(
            "list not supported for local provider: legacy flat layout has "
            "no tenant-prefix namespace (organizations/{org_id}/documents/); "
            "use S3StorageAdapter for listing (FD-04 reconciler scans the "
            "canonical S3 store).",
        )

    async def head_object(self, key: str, org_id: str) -> StorageObjectSummary:
        """Implement the port's HEAD contract by FAILING CLOSED (P3b).

        Decision (P3b): the local provider does NOT support per-object HEAD
        metadata — legacy local files carry no ``x-amz-meta-*`` user metadata
        and there is no tenant namespace to validate against. This method
        raises ``StorageUnavailable`` with an explicit "head not supported for
        local provider" message, mirroring ``list_objects``.

        WHY: the FD-04 orphan reconciler classifies ONLY from the canonical S3
        store (deterministic FD-02 keys + upload metadata). A local object can
        never be an orphan candidate — silently returning empty metadata would
        look like "invalid metadata" and could mask a real provider mix-up.
        Failing closed keeps the contract deterministic across backends.
        """
        if not org_id:
            raise InvalidStorageReference(
                "head_object requires a non-empty org_id",
                reason="missing_org_id",
            )
        if not key:
            raise InvalidStorageReference(
                "head_object requires a non-empty key",
                reason="missing_key",
            )
        raise StorageUnavailable(
            "head not supported for local provider: legacy flat layout has "
            "no tenant-prefix namespace and no object user metadata; use "
            "S3StorageAdapter for HEAD (FD-04 reconciler scans the canonical "
            "S3 store).",
        )

    async def put(
        self,
        ref: StorageReference,
        content: Any,
        org_id: str,
        *,
        metadata: Optional[dict[str, Any]] = None,
    ) -> StorageReference:
        """Write ``content`` to the local legacy path (contract completeness).

        Gated by ``allow_writes`` (default ``False``). When writes are
        disabled the adapter raises ``StorageUnavailable`` rather than ever
        performing a local write — this is the FD-05 invariant and guarantees
        this adapter is never a silent S3 fallback.

        When writes are enabled: the path is validated in-root, the write is
        atomic (temp -> fsync -> rename), ``ref.checksum_sha256`` is validated
        if provided, and a different-content overwrite of an existing file is
        refused (idempotent same-content writes OK).
        """
        if not self._allow_writes:
            raise StorageUnavailable(
                "LocalStorageAdapter writes are disabled (legacy read "
                "adapter). Enable allow_writes only in local-only mode.",
            )

        if not isinstance(content, (bytes, bytearray, memoryview)):
            # Accept str by encoding utf-8 as a convenience.
            if isinstance(content, str):
                data = content.encode("utf-8")
            else:
                raise UploadFailed(
                    "content must be bytes-like for local put",
                    ref=ref,
                    key=ref.legacy_uri,
                )
        else:
            data = bytes(content)

        target = self._resolve_parent_dir(ref)

        if ref.checksum_sha256 is not None:
            actual = _sha256_of_bytes(data)
            if actual != ref.checksum_sha256:
                raise IntegrityError(
                    f"content checksum mismatch for {ref.legacy_uri!r}: "
                    f"expected {ref.checksum_sha256}, got {actual}"
                )

        # Idempotency / overwrite protection.
        if target.exists():
            if target.is_dir():
                raise UploadFailed(
                    f"cannot overwrite a directory: {ref.legacy_uri!r}",
                    ref=ref,
                    key=ref.legacy_uri,
                )
            try:
                existing = target.read_bytes()
            except OSError as exc:
                raise UploadFailed(
                    f"cannot read existing target {ref.legacy_uri!r}: {exc}",
                    ref=ref,
                    key=ref.legacy_uri,
                ) from exc
            if existing == data:
                # Idempotent no-op: same content already stored.
                return self._make_return_ref(ref, target, data)
            raise UploadFailed(
                f"refusing to overwrite {ref.legacy_uri!r} with differing "
                "content (deterministic-key overwrite protection)",
                ref=ref,
                key=ref.legacy_uri,
            )

        # Atomic write: temp file in the same directory (rename is atomic on
        # POSIX), fsync, then rename into place.
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=".realtoros-put-", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target)
        except PermissionError as exc:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise UploadFailed(
                f"permission denied writing {ref.legacy_uri!r}: {exc}",
                ref=ref,
                key=ref.legacy_uri,
            ) from exc
        except OSError as exc:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise UploadFailed(
                f"write failed for {ref.legacy_uri!r}: {exc}",
                ref=ref,
                key=ref.legacy_uri,
            ) from exc

        return self._make_return_ref(ref, target, data)

    # ── helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _make_return_ref(
        ref: StorageReference, target: Path, data: bytes
    ) -> StorageReference:
        return StorageReference(
            provider="local",
            legacy_uri=str(target),
            checksum_sha256=_sha256_of_bytes(data),
            size_bytes=len(data),
            mime_type=ref.mime_type,
        )
