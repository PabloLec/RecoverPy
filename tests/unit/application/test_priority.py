"""The search waits while the interface draws, but never for long."""

import threading
import time

import pytest

from recoverpy.lib.application.priority import InterfacePriority


def test_nothing_waits_when_nothing_is_drawn():
    priority = InterfacePriority()
    started = time.monotonic()
    for _ in range(1000):
        priority.give_way()
    assert time.monotonic() - started < 0.5


def test_the_search_goes_on_as_soon_as_the_image_is_drawn():
    priority = InterfacePriority()
    passed = threading.Event()
    with priority.drawing():
        thread = threading.Thread(target=lambda: (priority.give_way(), passed.set()))
        thread.start()
        assert not passed.wait(0.01)
    assert passed.wait(5)
    thread.join()


def test_an_interface_that_never_ends_does_not_stop_the_search():
    priority = InterfacePriority()
    with priority.drawing():
        priority.give_way()  # returns


def test_a_failed_drawing_does_not_hold_the_search():
    priority = InterfacePriority()
    with pytest.raises(ZeroDivisionError), priority.drawing():
        raise ZeroDivisionError
    assert priority._free.is_set()
