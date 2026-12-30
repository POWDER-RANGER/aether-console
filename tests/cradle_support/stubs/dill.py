"""Test stand-in: pickled skills are never read or written."""


def _never(*_):
    raise AssertionError("pickled skills must not be used")


dumps = loads = _never
