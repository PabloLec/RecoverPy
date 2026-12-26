"""Shortcut folders of the file and folder picker (places.py)."""

import sys

from recoverpy.lib.platforms import places


def test_candidates_offer_the_root_and_mount_folders_beyond_home():
    assert places.candidates("linux", "/home/me", "me") == [
        "/home/me", "/", "/run/media/me", "/media/me", "/media", "/mnt",
    ]
    assert places.candidates("linux", "/root", None) == ["/root", "/", "/media", "/mnt"]
    assert places.candidates("darwin", "/Users/me", "me") == ["/Users/me", "/", "/Volumes"]
    assert places.candidates("win32", "C:\\Users\\me", None)[0] == "C:\\Users\\me"


def test_only_existing_folders_are_offered_once(tmp_path, monkeypatch):
    found = [str(tmp_path), str(tmp_path / "missing"), str(tmp_path)]
    monkeypatch.setattr(places, "candidates", lambda *_: found)
    assert places.existing("linux") == [str(tmp_path)]


def test_the_running_system_offers_at_least_the_home_folder():
    assert places.existing(sys.platform)
