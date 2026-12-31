import errno

import pytest

from recoverpy.lib.storage.errors import (
    Domain,
    ErrorKind,
    Stage,
    StorageError,
    classify,
    from_os_error,
)


@pytest.mark.parametrize(
    ("domain", "code", "stage", "expected"),
    [
        (Domain.ERRNO, errno.EACCES, Stage.OPEN, ErrorKind.ACCESS_DENIED),
        (Domain.ERRNO, errno.EIO, Stage.READ, ErrorKind.READ_ERROR),
        (Domain.ERRNO, errno.EIO, Stage.OPEN, ErrorKind.NATIVE_ERROR),
        (Domain.ERRNO, errno.ENOENT, Stage.OPEN, ErrorKind.NOT_FOUND),
        (Domain.ERRNO, errno.ENOTTY, Stage.OPTIONAL, ErrorKind.UNSUPPORTED_CAPABILITY),
        (Domain.ERRNO, errno.ENOTTY, Stage.OPEN, ErrorKind.UNSUPPORTED_SOURCE),
        (Domain.ERRNO, errno.ENXIO, Stage.READ, ErrorKind.NO_MEDIA),
        (Domain.ERRNO, errno.EIO, Stage.EXPORT, ErrorKind.OUTPUT_ERROR),
        # Same number, different domain: Win32 5 is access denied, not EIO.
        (Domain.WIN32, 5, Stage.READ, ErrorKind.ACCESS_DENIED),
        (Domain.WIN32, 23, Stage.READ, ErrorKind.READ_ERROR),
        (Domain.WIN32, 1110, Stage.READ, ErrorKind.DEVICE_CHANGED),
        (Domain.WIN32, 38, Stage.READ, ErrorKind.SHORT_READ),
        (Domain.WIN32, 9999, Stage.READ, ErrorKind.NATIVE_ERROR),
        (Domain.WIN32, 5, Stage.CLOSE, ErrorKind.CLOSE_ERROR),
    ],
)
def test_classification(domain, code, stage, expected):
    assert classify(domain, code, stage) is expected


def test_operation_aborted_is_cancellation_only_after_stop():
    assert classify(Domain.WIN32, 995, Stage.READ, stop_requested=True) is ErrorKind.CANCELLED
    assert classify(Domain.WIN32, 995, Stage.READ) is ErrorKind.UNEXPECTED_ABORT


def test_os_error_conversion_drops_the_path_and_message():
    error = from_os_error(
        PermissionError(errno.EACCES, "Permission denied", "/secret/marker.img"), Stage.OPEN
    )
    assert error.kind is ErrorKind.ACCESS_DENIED
    assert (error.domain, error.code) == (Domain.ERRNO, errno.EACCES)
    assert "marker" not in str(error) and "secret" not in str(error)


def test_windows_code_wins_over_errno():
    error = OSError(errno.EINVAL, "x")
    error.winerror = 1110  # type: ignore[attr-defined]
    converted = from_os_error(error, Stage.READ)
    assert (converted.domain, converted.code, converted.kind) == (
        Domain.WIN32, 1110, ErrorKind.DEVICE_CHANGED,
    )


def test_invalidating_kinds():
    assert StorageError(ErrorKind.DEVICE_CHANGED, Stage.READ).invalidates_session
    assert not StorageError(ErrorKind.READ_ERROR, Stage.READ).invalidates_session


@pytest.mark.parametrize(
    ("domain", "code", "reason"),
    [
        (Domain.ERRNO, errno.ENOSPC, "full"),
        (Domain.ERRNO, errno.EACCES, "not allowed"),
        (Domain.ERRNO, errno.ENOENT, "does not exist"),
        (Domain.ERRNO, errno.EROFS, "read-only"),
        (Domain.WIN32, 112, "full"),
        (Domain.WIN32, 5, "not allowed"),
    ],
)
def test_a_failed_save_says_what_to_do_about_it(domain, code, reason):
    error = StorageError(ErrorKind.OUTPUT_ERROR, Stage.EXPORT, domain=domain, code=code)
    assert reason in error.user_message
    # errno 5 is an input/output error, not the access denied of Windows.
    unknown = StorageError(ErrorKind.OUTPUT_ERROR, Stage.EXPORT, domain=Domain.ERRNO, code=errno.EIO)
    assert unknown.user_message == "The output file could not be written."
