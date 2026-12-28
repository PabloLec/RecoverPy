"""Destination adapters on real temporary directories (§15.7, §21.3)."""

import errno
import hashlib
import os
import stat
import sys

import pytest

from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.platforms.windows.destination import WindowsDestination
from recoverpy.lib.storage.errors import ErrorKind

NAME = "recoverpy-20260101-000000-00000000.bin"
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX dir_fd semantics")


def never():
    return False


def default_destination():
    return WindowsDestination() if os.name == "nt" else PosixDestination()


@pytest.fixture(params=["native", "windows-path"])
def destination(request):
    if request.param == "native":
        return default_destination()
    return WindowsDestination()  # the path-based adapter also runs on POSIX


def test_exclusive_create_writes_exact_bytes(destination, tmp_path):
    data = bytes(range(256)) * 9000  # > 2 chunks
    report = destination.write_new(str(tmp_path), NAME, data, never)
    assert report.created and report.written == len(data) and report.error is None
    assert report.path == os.path.join(str(tmp_path), NAME)
    assert (tmp_path / NAME).read_bytes() == data
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(tmp_path / NAME).st_mode) & 0o077 == 0


def test_existing_name_is_never_overwritten(destination, tmp_path):
    (tmp_path / NAME).write_bytes(b"KEEP")
    report = destination.write_new(str(tmp_path), NAME, b"new", never)
    assert report.collision and not report.created
    assert (tmp_path / NAME).read_bytes() == b"KEEP"


@posix_only
def test_symlink_with_the_output_name_is_not_followed(destination, tmp_path):
    victim = tmp_path / "victim"
    victim.write_bytes(b"SOURCE")
    (tmp_path / NAME).symlink_to(victim)
    report = destination.write_new(str(tmp_path), NAME, b"new", never)
    assert not report.created and victim.read_bytes() == b"SOURCE"


@posix_only
def test_a_folder_reached_through_a_link_is_used(destination, tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    report = destination.write_new(str(tmp_path / "link"), NAME, b"new", never)
    assert report.error is None and report.path is not None
    assert (tmp_path / "real" / NAME).read_bytes() == b"new"


def test_missing_directory_or_file_creates_nothing(destination, tmp_path):
    report = destination.write_new(str(tmp_path / "missing"), NAME, b"x", never)
    assert not report.created and report.error is not None
    (tmp_path / "file").write_bytes(b"")
    report = destination.write_new(str(tmp_path / "file"), NAME, b"x", never)
    assert not report.created


def test_invalid_name_is_a_programming_error(destination, tmp_path):
    with pytest.raises(ValueError):
        destination.write_new(str(tmp_path), "../escape", b"x", never)


def _enospc_after(limit):
    state = {"done": 0}

    def write(fd, view):
        if state["done"] >= limit:
            raise OSError(errno.ENOSPC, "full")
        count = os.write(fd, view[: limit - state["done"]])
        state["done"] += count
        return count

    return write


@pytest.mark.parametrize("adapter", [PosixDestination, WindowsDestination])
def test_disk_full_keeps_the_partial_file(adapter, tmp_path):
    if adapter is PosixDestination and os.name == "nt":
        pytest.skip("POSIX adapter")
    data = b"y" * 100
    report = adapter(write=_enospc_after(31)).write_new(str(tmp_path), NAME, data, never)
    assert report.created and report.written == 31
    assert report.error is not None and report.error.kind is ErrorKind.OUTPUT_ERROR
    assert (tmp_path / NAME).read_bytes() == b"y" * 31  # never deleted


@pytest.mark.parametrize("adapter", [PosixDestination, WindowsDestination])
def test_sync_and_close_failures_are_not_success(adapter, tmp_path):
    if adapter is PosixDestination and os.name == "nt":
        pytest.skip("POSIX adapter")

    def failing_sync(fd):
        raise OSError(errno.EIO, "sync")

    report = adapter(sync=failing_sync).write_new(str(tmp_path), NAME, b"abc", never)
    assert report.written == 3 and report.error is not None
    closes = []

    def failing_close(fd):
        closes.append(fd)
        os.close(fd)
        raise OSError(errno.EIO, "close")

    name2 = NAME.replace("00000000", "00000001")
    report = adapter(close=failing_close).write_new(str(tmp_path), name2, b"abc", never)
    assert report.written == 3 and report.error is not None and len(closes) == 1


@posix_only
def test_renamed_parent_receives_the_payload_not_its_replacement(tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    entered = []

    def write(fd, view):
        if not entered:
            entered.append(1)
            os.rename(target, tmp_path / "renamed")
            target.mkdir()
        return os.write(fd, view)

    report = PosixDestination(write=write).write_new(str(target), NAME, b"payload", never)
    assert report.created and report.written == 7
    assert report.path is None and report.error is not None  # location not confirmed
    assert (tmp_path / "renamed" / NAME).read_bytes() == b"payload"
    assert not (target / NAME).exists()


def test_cancel_before_create_creates_nothing(destination, tmp_path):
    report = destination.write_new(str(tmp_path), NAME, b"abc", lambda: True)
    assert not report.created and not (tmp_path / NAME).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows namespaces")
def test_device_namespace_is_refused_on_windows(tmp_path):
    report = WindowsDestination().write_new("\\\\.\\PhysicalDrive0", NAME, b"x", never)
    assert not report.created


def test_source_image_is_unchanged_when_saving_next_to_it(destination, tmp_path):
    source = tmp_path / "disk.img"
    source.write_bytes(b"SOURCE" * 100)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    report = destination.write_new(str(tmp_path), NAME, b"export", never)
    assert report.path is not None
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest


def _refusing_at(stage):
    calls = []

    def guard(parent):
        calls.append(parent)
        if len(calls) == stage:
            from recoverpy.lib.storage.errors import Stage, StorageError

            return StorageError(ErrorKind.SHARED_STORAGE, Stage.EXPORT)
        return None

    return guard, calls


def test_guard_refusal_before_create_leaves_nothing(destination, tmp_path):
    guard, calls = _refusing_at(1)
    report = destination.write_new(str(tmp_path), NAME, b"data", never, guard)
    assert not report.created and report.error.kind is ErrorKind.SHARED_STORAGE
    assert list(tmp_path.iterdir()) == [] and len(calls) == 1


def test_guard_refusal_after_create_writes_no_byte_and_deletes_nothing(destination, tmp_path):
    guard, _calls = _refusing_at(2)
    report = destination.write_new(str(tmp_path), NAME, b"data", never, guard)
    assert report.created and report.written == 0
    assert report.error.kind is ErrorKind.SHARED_STORAGE
    assert (tmp_path / NAME).read_bytes() == b""


@posix_only
def test_posix_guard_receives_the_pinned_directory(tmp_path):
    seen = []

    def guard(parent):
        seen.append(os.fstat(parent).st_ino)

    assert PosixDestination().write_new(str(tmp_path), NAME, b"x", never, guard).path
    assert seen == [os.stat(tmp_path).st_ino] * 2
