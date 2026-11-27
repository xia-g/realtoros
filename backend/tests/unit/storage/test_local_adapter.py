"""S3-02 — LocalStorageAdapter unit tests.

Hermetic: every root is a ``tempfile.TemporaryDirectory``. We NEVER touch
``/srv``, ``/tmp/realtoros-uploads``, ``/tmp/realtor_ocr``, or real uploads.

Coverage:
* Valid: read allowed legacy file; exists True/False; get_to_temp bytes +
  distinct temp; delete allowed file; put happy path (writes enabled).
* Security: provider=s3 rejected; out-of-root rejected; ``../`` traversal
  rejected; symlink escaping root rejected; directory-as-object rejected;
  delete cannot delete a directory; no access to /etc/passwd; malformed ref
  rejected.
* Integrity: put with matching checksum passes; put with mismatched checksum
  -> IntegrityError; get_to_temp with mismatched checksum -> IntegrityError.
* Error translation: missing source -> ObjectNotFound; permission denied ->
  storage error.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.reference import StorageReference
from backend.infrastructure.storage.local import (
    LocalStorageAdapter,
    _sha256_of_bytes,
)

pytestmark = pytest.mark.asyncio


# ── fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture
def root() -> Path:
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


@pytest.fixture
def adapter(root: Path) -> LocalStorageAdapter:
    return LocalStorageAdapter(allowed_roots=[root])


@pytest.fixture
def write_adapter(root: Path) -> LocalStorageAdapter:
    # Writes enabled, as would be allowed only in local-only mode (FD-05).
    return LocalStorageAdapter(allowed_roots=[root], allow_writes=True)


def _write(root: Path, name: str, content: bytes) -> Path:
    p = root / name
    p.write_bytes(content)
    return p


# ── valid behavior ────────────────────────────────────────────────────────

async def test_read_allowed_legacy_file_gets_to_temp(adapter, root):
    content = b"hello legacy world"
    f = _write(root, "doc.pdf", content)
    ref = StorageReference.from_local(str(f))
    out = await adapter.get_to_temp(ref, "org-1")
    try:
        assert out.read_bytes() == content
    finally:
        out.unlink()


async def test_get_to_temp_returns_distinct_path(adapter, root):
    content = b"distinctness check"
    f = _write(root, "a.pdf", content)
    ref = StorageReference.from_local(str(f))
    out = await adapter.get_to_temp(ref, "org-1")
    try:
        assert out != f
        assert out.resolve() != f.resolve()
        # Temp name carries none of the original filename.
        assert "doc.pdf" not in out.name
    finally:
        out.unlink()


async def test_get_to_temp_temp_perms_restrictive(adapter, root):
    content = b"perms"
    f = _write(root, "p.pdf", content)
    ref = StorageReference.from_local(str(f))
    out = await adapter.get_to_temp(ref, "org-1")
    try:
        mode = out.stat().st_mode & 0o777
        assert mode == 0o600, f"expected 0o600, got {oct(mode)}"
    finally:
        out.unlink()


async def test_exists_true_for_in_root_file(adapter, root):
    f = _write(root, "exists.pdf", b"x")
    ref = StorageReference.from_local(str(f))
    assert await adapter.exists(ref, "org-1") is True


async def test_exists_false_for_missing_in_root_file(adapter, root):
    missing = root / "does-not-exist.pdf"
    ref = StorageReference.from_local(str(missing))
    # In-root but absent -> ObjectNotFound caught -> False (not a security leak).
    assert await adapter.exists(ref, "org-1") is False


async def test_delete_allowed_file(adapter, root):
    f = _write(root, "to-delete.pdf", b"bye")
    ref = StorageReference.from_local(str(f))
    assert f.exists()
    await adapter.delete(ref, "org-1")
    assert not f.exists()


async def test_put_happy_path(write_adapter, root):
    content = b"persisted content"
    target = root / "sub" / "new.pdf"
    ref = StorageReference.from_local(str(target))
    result = await write_adapter.put(ref, content, "org-1")
    assert target.exists()
    assert target.read_bytes() == content
    assert result.provider == "local"
    assert result.checksum_sha256 is not None
    assert result.size_bytes == len(content)


async def test_put_idempotent_same_content(write_adapter, root):
    content = b"same bytes"
    target = root / "idempotent.pdf"
    ref = StorageReference.from_local(str(target))
    await write_adapter.put(ref, content, "org-1")
    # Second write of identical content must succeed (idempotent no-op).
    await write_adapter.put(ref, content, "org-1")
    assert target.read_bytes() == content


async def test_put_refuses_overwrite_different_content(write_adapter, root):
    target = root / "overwrite.pdf"
    ref = StorageReference.from_local(str(target))
    await write_adapter.put(ref, b"first", "org-1")
    with pytest.raises(UploadFailed):
        await write_adapter.put(ref, b"second different", "org-1")


async def test_put_disabled_by_default_raises(adapter, root):
    # Read adapter by default: writes refused (FD-05 — no silent local write).
    target = root / "nope.pdf"
    ref = StorageReference.from_local(str(target))
    with pytest.raises(StorageUnavailable):
        await adapter.put(ref, b"x", "org-1")
    assert not target.exists()


# ── security: path validation fail-closed ─────────────────────────────────

async def test_reject_provider_s3(adapter, root):
    ref = StorageReference.from_s3(bucket="b", key="k")
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, "org-1")
    with pytest.raises(InvalidStorageReference):
        await adapter.exists(ref, "org-1")
    with pytest.raises(InvalidStorageReference):
        await adapter.delete(ref, "org-1")


async def test_reject_path_outside_allowlisted_root(adapter, root):
    # /etc/passwd is never inside the temp root.
    ref = StorageReference.from_local("/etc/passwd")
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, "org-1")
    with pytest.raises(InvalidStorageReference):
        await adapter.delete(ref, "org-1")


async def test_reject_traversal_out_of_root(adapter, root):
    # legacy_uri that escapes the root via "../".
    escape = str(root) + "/../escaped.pdf"
    ref = StorageReference.from_local(escape)
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, "org-1")


async def test_reject_symlink_escaping_root(adapter, root):
    # Symlink inside root -> /etc/passwd (outside root).
    link = root / "link-to-passwd"
    os.symlink("/etc/passwd", link)
    ref = StorageReference.from_local(str(link))
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, "org-1")
    with pytest.raises(InvalidStorageReference):
        await adapter.delete(ref, "org-1")


async def test_reject_directory_as_object(adapter, root):
    d = root / "subdir"
    d.mkdir()
    ref = StorageReference.from_local(str(d))
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, "org-1")
    # exists() must fail-closed (never report a directory as present).
    with pytest.raises(InvalidStorageReference):
        await adapter.exists(ref, "org-1")


async def test_delete_cannot_delete_directory(adapter, root):
    d = root / "no-delete-dir"
    d.mkdir()
    ref = StorageReference.from_local(str(d))
    with pytest.raises(InvalidStorageReference):
        await adapter.delete(ref, "org-1")
    assert d.exists()  # untouched


async def test_reject_malformed_legacy_ref(adapter, root):
    # Local ref with empty legacy_uri is rejected defensively.
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(
            StorageReference(provider="local", legacy_uri=""), "org-1"
        )


async def test_no_access_to_etc_passwd_even_if_symlink_indirected(adapter, root):
    # A symlink in root -> /etc/passwd.
    inner = root / "inner"
    os.symlink("/etc/passwd", inner)
    ref = StorageReference.from_local(str(inner))
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, "org-1")


# ── integrity ──────────────────────────────────────────────────────────────

async def test_put_with_matching_checksum_passes(write_adapter, root):
    content = b"integrity ok"
    target = root / "ck.pdf"
    ref = StorageReference(
        provider="local",
        legacy_uri=str(target),
        checksum_sha256=_sha256_of_bytes(content),
    )
    res = await write_adapter.put(ref, content, "org-1")
    assert res.checksum_sha256 == _sha256_of_bytes(content)


async def test_put_with_mismatched_checksum_fails(write_adapter, root):
    target = root / "badck.pdf"
    ref = StorageReference(
        provider="local",
        legacy_uri=str(target),
        checksum_sha256="0" * 64,
    )
    with pytest.raises(IntegrityError):
        await write_adapter.put(ref, b"real bytes", "org-1")
    assert not target.exists()


async def test_get_to_temp_checksum_mismatch_raises(adapter, root):
    content = b"verify me"
    f = _write(root, "ck2.pdf", content)
    ref = StorageReference(
        provider="local",
        legacy_uri=str(f),
        checksum_sha256="0" * 64,
    )
    with pytest.raises(IntegrityError):
        await adapter.get_to_temp(ref, "org-1")


# ── error translation ──────────────────────────────────────────────────────

async def test_missing_source_raises_object_not_found(adapter, root):
    missing = root / "gone.pdf"
    ref = StorageReference.from_local(str(missing))
    with pytest.raises(ObjectNotFound):
        await adapter.get_to_temp(ref, "org-1")
    with pytest.raises(ObjectNotFound):
        await adapter.delete(ref, "org-1")


async def test_delete_missing_in_root_raises_object_not_found(adapter, root):
    missing = root / "vanished.pdf"
    ref = StorageReference.from_local(str(missing))
    # In-root but absent -> ObjectNotFound (fail-closed, not silent success).
    with pytest.raises(ObjectNotFound):
        await adapter.delete(ref, "org-1")


async def test_permission_denied_translates_to_storage_error(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    f = root / "secret.pdf"
    f.write_bytes(b"secret")

    def _denied(self):
        raise PermissionError(13, "Permission denied")

    # chmod 0o000 is not enough in every environment (capabilities bypass file
    # modes), so the read failure is injected directly.
    monkeypatch.setattr(Path, "read_bytes", _denied, raising=True)

    adapter = LocalStorageAdapter(allowed_roots=[root])
    ref = StorageReference.from_local(str(f))
    # PermissionError on read -> StorageUnavailable (availability).
    with pytest.raises(StorageUnavailable):
        await adapter.get_to_temp(ref, "org-1")


# ── multiple roots + protocol conformance ─────────────────────────────────

async def test_multiple_allowed_roots(root):
    with tempfile.TemporaryDirectory() as d2:
        root2 = Path(d2)
        adapter = LocalStorageAdapter(allowed_roots=[root, root2])
        f1 = _write(root, "r1.pdf", b"one")
        f2 = _write(root2, "r2.pdf", b"two")
        assert await adapter.exists(StorageReference.from_local(str(f1)), "o") is True
        assert await adapter.exists(StorageReference.from_local(str(f2)), "o") is True
        # A file in neither root is rejected.
        with pytest.raises(InvalidStorageReference):
            await adapter.get_to_temp(
                StorageReference.from_local("/etc/hostname"), "o"
            )


async def test_conforms_to_object_storage_port(root):
    from backend.application.storage.port import ObjectStoragePort

    adapter = LocalStorageAdapter(allowed_roots=[root])
    assert isinstance(adapter, ObjectStoragePort)
