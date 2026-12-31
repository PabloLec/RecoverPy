import logging

from recoverpy.log import logger


def _own_file_handlers():
    # pytest attaches its own capture handlers (module `_pytest`); ignore them.
    return [
        handler
        for handler in logger.log.handlers
        if isinstance(handler, logging.FileHandler)
        and not type(handler).__module__.startswith("_pytest")
    ]


def test_default_configuration_has_no_file_handler():
    logger.configure(False)
    assert logger.log.name == "recoverpy"
    assert _own_file_handlers() == []
    assert logger.log.propagate is False


def test_debug_keeps_a_bounded_in_memory_ring(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ring = logger.configure(True)
    try:
        assert ring is not None
        for index in range(logger.RING_CAPACITY + 50):
            logger.log.debug("event %d", index)
        records = ring.snapshot()
        assert len(records) == logger.RING_CAPACITY
        assert records[-1].endswith(f"event {logger.RING_CAPACITY + 49}")
        assert _own_file_handlers() == []
        assert list(tmp_path.iterdir()) == []
    finally:
        logger.configure(False)


def test_error_tag_never_contains_the_exception_message():
    error = PermissionError(13, "Permission denied", "/home/user/secret-marker.img")
    tag = logger.error_tag(error)
    assert tag == "PermissionError errno=13"
    assert "secret-marker" not in tag
