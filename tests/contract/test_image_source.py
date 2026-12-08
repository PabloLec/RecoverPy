"""Image source contract on real files (reference §25.4, R03).

No mock of the storage stack: real ordinary files under tmp_path, the real
ImageBackend, StorageService and OpenedSource. Both read paths (pread and
lseek+read under a lock, the one Windows uses) must return the same bytes.
"""

import hashlib
import os
import random
import sys
import threading

import pytest

from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.models import DiscoveryReport, HealthState, SourceKind
from recoverpy.lib.storage.service import StorageService

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX special files")


@pytest.fixture(params=["pread", "seek"])
def service(request):
    return StorageService({"image": ImageBackend(force_seek=request.param == "seek")})


def _open(service, path):
    backend = service._backends["image"]
    return service.open(backend.describe(str(path), generation=1))


def _closed(source):
    source.request_close()
    source.finish_close()
    return source


@pytest.mark.parametrize("size", [0, 1, 511, 512, 513, 4096 + 7])
def test_reads_match_file_bytes_for_odd_sizes(service, tmp_path, size):
    payload = random.Random(size).randbytes(size)
    image = tmp_path / "disk.img"
    image.write_bytes(payload)
    source = _open(service, image)
    try:
        info = source.info
        assert (info.kind, info.size, info.view.alignment, info.display_block_size) == (
            SourceKind.IMAGE, size, 1, 512,
        )
        assert info.block_count() == (size + 511) // 512
        assert source.read_at(0, size + 100) == payload
        assert source.read_at(size, 10) == b""
        if size:
            assert source.read_exact(size - 1, 1) == payload[-1:]
        with pytest.raises(StorageError):
            source.read_exact(0, size + 1)
        rng = random.Random(7)
        for _ in range(50):
            offset = rng.randint(0, size)
            length = rng.randint(0, 600)
            assert source.read_at(offset, length) == payload[offset : offset + length]
    finally:
        _closed(source)
    assert image.read_bytes() == payload


def test_source_file_is_never_modified(service, tmp_path):
    payload = b"RecoverPy" * 1000
    image = tmp_path / "disk.img"
    image.write_bytes(payload)
    before = (hashlib.sha256(image.read_bytes()).hexdigest(), os.stat(image).st_mtime_ns)
    source = _open(service, image)
    source.read_at(0, len(payload))
    _closed(source)
    after = (hashlib.sha256(image.read_bytes()).hexdigest(), os.stat(image).st_mtime_ns)
    assert before == after


def test_directory_is_refused(service, tmp_path):
    with pytest.raises(StorageError) as info:
        _open(service, tmp_path)
    assert info.value.kind is ErrorKind.UNSUPPORTED_SOURCE


def test_missing_file_is_not_found(service, tmp_path):
    with pytest.raises(StorageError) as info:
        _open(service, tmp_path / "missing.img")
    assert info.value.kind is ErrorKind.NOT_FOUND
    assert "missing" not in str(info.value)


@posix_only
def test_fifo_is_refused_without_blocking(service, tmp_path):
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    outcome = []
    worker = threading.Thread(target=lambda: outcome.append(_try_open(service, fifo)), daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive(), "opening a FIFO blocked"
    assert outcome == [ErrorKind.UNSUPPORTED_SOURCE]


def _try_open(service, path):
    try:
        _closed(_open(service, path))
    except StorageError as error:
        return error.kind
    return None


@posix_only
def test_symlink_to_regular_file_reads_the_target(service, tmp_path):
    target = tmp_path / "target.img"
    target.write_bytes(b"target bytes")
    link = tmp_path / "link.img"
    link.symlink_to(target)
    source = _open(service, link)
    assert source.read_at(0, 100) == b"target bytes"
    _closed(source)


@posix_only
def test_symlink_to_special_file_is_refused(service, tmp_path):
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    link = tmp_path / "link.img"
    link.symlink_to(fifo)
    assert _try_open(service, link) is ErrorKind.UNSUPPORTED_SOURCE


@posix_only
def test_replaced_path_keeps_reading_the_opened_file(service, tmp_path):
    image = tmp_path / "disk.img"
    image.write_bytes(b"ORIGINAL")
    source = _open(service, image)
    os.rename(image, tmp_path / "old.img")
    image.write_bytes(b"REPLACED")
    assert source.read_at(0, 8) == b"ORIGINAL"  # same handle, never reopened
    assert source.check_health() is HealthState.VALID
    _closed(source)


def test_appended_source_is_detected_and_reads_stop(service, tmp_path):
    image = tmp_path / "disk.img"
    image.write_bytes(b"A" * 1024)
    source = _open(service, image)
    with open(image, "ab") as handle:
        handle.write(b"B")
    assert source.check_health() is HealthState.SOURCE_CHANGED
    with pytest.raises(StorageError) as info:
        source.read_at(0, 1)
    assert info.value.kind is ErrorKind.SOURCE_CHANGED
    _closed(source)


@pytest.mark.skipif(sys.platform == "win32", reason="sparse files need explicit NTFS flags")
def test_sparse_image_beyond_4_gib(service, tmp_path):
    image = tmp_path / "large.img"
    marker_offset = (4 << 30) + 12345
    with open(image, "wb") as handle:
        handle.seek(marker_offset)
        handle.write(b"MARKER")
        handle.truncate((5 << 30) + 1)
    source = _open(service, image)
    try:
        assert source.info.size == (5 << 30) + 1
        assert source.read_exact(marker_offset, 6) == b"MARKER"
        assert source.read_at(source.info.size - 1, 10) == b"\0"
    finally:
        _closed(source)


def test_failed_handoff_closes_the_transport(tmp_path):
    image = tmp_path / "disk.img"
    image.write_bytes(b"x")
    closed = []
    backend = ImageBackend(block_size=0)  # invalid display block size
    original_open = backend.open

    def tracking_open(descriptor):
        opened = original_open(descriptor)
        real_close = opened.transport.close
        opened.transport.close = lambda: (closed.append(1), real_close())  # type: ignore[method-assign]
        return opened

    backend.open = tracking_open  # type: ignore[method-assign]
    service = StorageService({"image": backend})
    with pytest.raises(StorageError):
        service.open(backend.describe(str(image), 1))
    assert closed == [1]


def test_unknown_backend_is_unsupported(tmp_path):
    backend = ImageBackend()
    descriptor = backend.describe(str(tmp_path / "x.img"), 1)
    with pytest.raises(StorageError) as info:
        StorageService({}).open(descriptor)
    assert info.value.kind is ErrorKind.UNSUPPORTED_SOURCE


def test_descriptors_get_unique_opaque_ids(tmp_path):
    backend = ImageBackend()
    first = backend.describe(str(tmp_path / "same.img"), 3)
    second = backend.describe(str(tmp_path / "same.img"), 3)
    assert first.source_id != second.source_id
    assert first.label == "same.img" and os.path.isabs(first.locator)


def test_same_size_rewrite_is_detected_through_modification_time(service, tmp_path):
    image = tmp_path / "disk.img"
    image.write_bytes(b"ORIGINAL")
    source = _open(service, image)
    stat_before = os.stat(image)
    image.write_bytes(b"MODIFIED")
    # Do not rely on the clock resolution: force a distinct mtime.
    os.utime(image, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns + 2_000_000_000))
    assert source.check_health() is HealthState.SOURCE_CHANGED
    _closed(source)


class _Backend:
    def __init__(self, report=None, error=None):
        self._report, self._error = report, error

    def discover(self, generation):
        if self._error is not None:
            raise self._error
        return self._report


def test_a_failing_backend_is_reported_without_hiding_the_others(tmp_path):
    listed = ImageBackend().describe(str(tmp_path / "listed.img"), 4)
    partial = StorageError(ErrorKind.ACCESS_DENIED, Stage.DISCOVER, detail="one source")
    denied = StorageError(ErrorKind.ACCESS_DENIED, Stage.DISCOVER)
    report = StorageService({
        "denied": _Backend(error=denied),
        "partial": _Backend(DiscoveryReport(4, (listed,), (partial,), complete=False)),
    }).discover(4)
    assert report.sources == (listed,)
    assert report.errors == (denied, partial)
    assert report.complete is False  # an empty or short list is never "nothing found"
