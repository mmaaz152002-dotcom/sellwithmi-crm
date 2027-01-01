"""Suite ordering: test_foundation bootstraps the shared owner + database
that the phase suites log in as, so it must run first regardless of
filename ordering (e.g. test_finance_ledger sorts before it). Stable sort:
every other file keeps its existing relative order."""


def pytest_collection_modifyitems(items):
    items.sort(key=lambda item: 0 if "test_foundation" in item.nodeid else 1)
