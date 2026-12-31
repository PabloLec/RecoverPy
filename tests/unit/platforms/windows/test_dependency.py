"""STORAGE_DEPENDENCY_INFO decoding: no address is followed out of the reply."""

import random
from struct import pack_into

import pytest

from recoverpy.lib.platforms.windows import dependency as module
from recoverpy.lib.platforms.windows.api import NativeError
from recoverpy.lib.platforms.windows.dependency import host_volumes, parse
from recoverpy.lib.platforms.windows.wire import Malformed

from .fakes import dependency

BASE = 0x1000000000
A, B = "11111111-2222-3333-4444-555555555555", "AAAAAAAA-bbbb-cccc-dddd-eeeeeeeeeeee"
DRIVE = "\\\\.\\PhysicalDrive42"


def _root(guid):
    return f"\\\\?\\Volume{{{guid}}}\\"


ROWS = [(DRIVE, _root(B)), (DRIVE.upper(), _root(A)), (None, _root(A)), (DRIVE, None)]
REPLY = dependency(ROWS, BASE)
FIRST_STRING = 8 + 64 * len(ROWS)


class _Api:
    def __init__(self, reply, needed=0, error=122):
        self.reply, self.needed, self.error, self.capacities = reply, needed, error, []

    def storage_dependency(self, handle, capacity):
        assert handle == 7
        self.capacities.append(capacity)
        if capacity < self.needed:
            raise NativeError(self.error, "GetStorageDependencyInformation")
        return self.reply, BASE


def test_rows_and_hosts_of_the_requested_disk_only():
    assert parse(REPLY, BASE) == tuple(ROWS)
    assert host_volumes(_Api(REPLY), 7, 42) == (A, B.lower())
    assert host_volumes(_Api(REPLY), 7, 4) == ()
    assert host_volumes(_Api(dependency([], BASE)), 7, 42) == ()


@pytest.mark.parametrize("error", [122, 234])
def test_reply_buffer_grows(error):
    api = _Api(REPLY, needed=10000, error=error)
    assert host_volumes(api, 7, 42) == (A, B.lower())
    assert api.capacities == [4096, 8192, 16384]


def test_other_failures_are_not_retried():
    api = _Api(REPLY, needed=10000, error=5)
    with pytest.raises(NativeError):
        host_volumes(api, 7, 42)
    assert api.capacities == [4096]


def test_host_as_windows_server_2025_writes_it():
    """Device in capitals, volume without the documented final backslash."""
    guid = "b794166b-0000-0000-0000-100000000000"
    reply = dependency([("\\\\.\\PHYSICALDRIVE2", f"\\\\?\\Volume{{{guid}}}")], BASE)
    assert host_volumes(_Api(reply), 7, 2) == (guid,)


def test_a_host_that_is_not_a_volume_is_rejected():
    for host in ("", "C:", "C:\\", _root(A) + "\\", _root(A) + "file.vhd", _root("nope")):
        with pytest.raises(Malformed):
            host_volumes(_Api(dependency([(DRIVE, host)], BASE)), 7, 42)


@pytest.mark.parametrize(
    "address",
    [
        1, BASE, BASE + 8, BASE + FIRST_STRING - 2, BASE + FIRST_STRING + 1,
        BASE + len(REPLY), BASE - 2, 2**64 - 2,
    ],
)
def test_address_outside_the_strings_is_rejected(address):
    data = bytearray(REPLY)
    pack_into("<Q", data, 8 + 40, address)
    with pytest.raises(Malformed):
        parse(bytes(data), BASE)


def _patched(offset, value):
    return REPLY[:offset] + value + REPLY[offset + len(value) :]


@pytest.mark.parametrize(
    ("reply", "base"),
    [
        (b"", BASE), (REPLY[:7], BASE), (REPLY, 0), (REPLY, BASE + 4), (REPLY, -8),
        (_patched(0, b"\1"), BASE),  # version 1
        (_patched(4, b"\xff\xff\xff\xff"), BASE),  # count
        (_patched(FIRST_STRING, b"\x00\xd8"), BASE),  # lone surrogate
        (dependency([(DRIVE, _root(A))], BASE)[: 8 + 64 + 20], BASE),  # unterminated
    ],
)
def test_inconsistent_replies_are_rejected(reply, base):
    with pytest.raises(Malformed):
        parse(reply, base)


def test_string_budgets(monkeypatch):
    longest = "x" * 32767
    assert parse(dependency([(longest, None)], BASE), BASE) == ((longest, None),)
    with pytest.raises(Malformed):
        parse(dependency([(longest + "x", None)], BASE), BASE)
    monkeypatch.setattr(module, "_MAX_EXAMINED", 10)
    assert parse(dependency([("12345", "67890")], BASE), BASE) == (("12345", "67890"),)
    with pytest.raises(Malformed):
        parse(dependency([("12345", "678901")], BASE), BASE)


def test_damaged_replies_never_fail_otherwise():
    rng = random.Random(741126)
    for _ in range(5000):
        data = bytearray(REPLY)
        for _ in range(rng.randrange(1, 9)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        try:
            parse(bytes(data[: rng.randrange(len(data) + 1)]), BASE)
        except Malformed:
            pass
