"""The attestation guards of the native bench reject every unsafe transcript."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts" / "qualification" / "native"))

from attest import AttachmentError, mac_attestation, win_attestation

SIZE = 64 << 20
ATTACHED = {"system-entities": [{"dev-entry": "/dev/disk27"}, {"dev-entry": "/dev/disk27s1"}]}


@pytest.fixture
def fixture(tmp_path) -> Path:
    path = tmp_path / "fixture.img"
    path.write_bytes(b"\0" * 512)
    return path.resolve()


def hdiutil_info(fixture: Path, record: dict = ATTACHED) -> dict:
    return {"images": [{"image-path": str(fixture), **record}]}


def vhd_report(fixture: Path, **changes: object) -> dict:
    report = {
        "image_path": str(fixture), "attached": True, "is_boot": False, "is_system": False,
        "is_read_only": True, "size": SIZE, "disk_number": 27, "partition_style": "GPT",
    }
    return {**report, **changes}


# ------------------------------------------------------------------- macOS
def test_the_attached_whole_disk_is_attested(fixture):
    assert mac_attestation(ATTACHED, hdiutil_info(fixture), fixture) == "/dev/disk27"


@pytest.mark.parametrize("entities", [
    [],
    [{"dev-entry": "/dev/disk27"}, {"dev-entry": "/dev/disk28"}],
    [{"dev-entry": "/dev/disk27"}, {"dev-entry": "/dev/disk28s1"}],
    [{"dev-entry": "/dev/rdisk27"}],
    [{"dev-entry": "/dev/disk27/../disk0"}],
], ids=["no disk", "two disks", "foreign slice", "raw node", "path traversal"])
def test_an_unexpected_attach_record_is_refused(fixture, entities):
    with pytest.raises(AttachmentError):
        mac_attestation({"system-entities": entities}, hdiutil_info(fixture), fixture)


@pytest.mark.parametrize("info", [
    lambda fixture: {"images": hdiutil_info(fixture)["images"] * 2},
    lambda fixture: {"images": []},
    lambda fixture: hdiutil_info(fixture, {"system-entities": [{"dev-entry": "/dev/disk28"}]}),
], ids=["fixture attached twice", "fixture not attached", "another disk"])
def test_hdiutil_info_must_confirm_the_same_disk(fixture, info):
    with pytest.raises(AttachmentError):
        mac_attestation(ATTACHED, info(fixture), fixture)


APFS = {"system-entities": [
    {"dev-entry": "/dev/disk27"}, {"dev-entry": "/dev/disk27s1"}, {"dev-entry": "/dev/disk27s2"},
    {"dev-entry": "/dev/disk28"}, {"dev-entry": "/dev/disk28s1"},
]}


def test_the_apfs_container_of_the_fixture_is_accepted(fixture):
    containers = {"/dev/disk28": ["/dev/disk27s2"], "/dev/disk3": ["/dev/disk0s2"]}
    info = hdiutil_info(fixture, APFS)
    assert mac_attestation(APFS, info, fixture, containers) == "/dev/disk27"


@pytest.mark.parametrize("containers", [
    {},  # no proof that disk28 is a container
    {"/dev/disk28": ["/dev/disk0s2"]},  # a container of another disk
    {"/dev/disk28": []},  # a container without a known store
    {"/dev/disk28": ["/dev/disk27s2", "/dev/disk0s2"]},  # also stored elsewhere
    {"/dev/disk28": ["/dev/disk27"]},  # the whole fixture is not a store
])
def test_an_unproven_apfs_container_is_refused(fixture, containers):
    with pytest.raises(AttachmentError):
        mac_attestation(APFS, hdiutil_info(fixture, APFS), fixture, containers)


def test_the_fixture_disk_itself_is_never_taken_for_a_container(fixture):
    with pytest.raises(AttachmentError):
        mac_attestation(APFS, hdiutil_info(fixture, APFS), fixture,
                        {"/dev/disk27": ["/dev/disk28s1"], "/dev/disk28": ["/dev/disk27s2"]})


# ----------------------------------------------------------------- Windows
def test_the_attached_vhd_is_attested(fixture):
    assert win_attestation(vhd_report(fixture), fixture, SIZE, "GPT") == 27


@pytest.mark.parametrize("field", [
    "image_path", "attached", "is_boot", "is_system", "is_read_only",
    "size", "disk_number", "partition_style",
])
@pytest.mark.parametrize("value", [None, [], {}, "false", "true", "27", -1, 1 << 64])
def test_a_malformed_vhd_field_is_refused(fixture, field, value):
    with pytest.raises(AttachmentError):
        win_attestation(vhd_report(fixture, **{field: value}), fixture, SIZE, "GPT")


@pytest.mark.parametrize("field", [
    "attached", "is_boot", "is_system", "is_read_only", "size", "disk_number",
])
def test_an_unsafe_vhd_state_is_refused(fixture, field):
    flipped = vhd_report(fixture)
    flipped[field] = not flipped[field]
    with pytest.raises(AttachmentError):
        win_attestation(flipped, fixture, SIZE, "GPT")


def test_a_disk_without_partition_table_is_attested_as_raw(fixture):
    assert win_attestation(vhd_report(fixture, partition_style="RAW"), fixture, SIZE, "RAW") == 27


@pytest.mark.parametrize(("reported", "expected"), [("RAW", "GPT"), ("GPT", "RAW"), ("MBR", "GPT")])
def test_an_unexpected_partition_style_is_refused(fixture, reported, expected):
    with pytest.raises(AttachmentError):
        win_attestation(vhd_report(fixture, partition_style=reported), fixture, SIZE, expected)


def test_the_reserved_disk_number_is_refused(fixture):
    assert win_attestation(vhd_report(fixture, disk_number=0xFFFFFFFE), fixture, SIZE, "GPT")
    with pytest.raises(AttachmentError):
        win_attestation(vhd_report(fixture, disk_number=0xFFFFFFFF), fixture, SIZE, "GPT")


def test_a_writable_attachment_is_accepted_only_when_asked(fixture):
    writable = vhd_report(fixture, is_read_only=False)
    assert win_attestation(writable, fixture, SIZE, "GPT", read_only=False) == 27
    with pytest.raises(AttachmentError):
        win_attestation(writable, fixture, SIZE, "GPT")
    with pytest.raises(AttachmentError):
        win_attestation(vhd_report(fixture), fixture, SIZE, "GPT", read_only=False)
