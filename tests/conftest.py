"""Shared pytest configuration for the test suite."""


def pytest_sessionfinish(session, exitstatus):
    # Pytest returns exit code 5 ("no tests collected"). While the suite is
    # still being scaffolded it is intentionally empty, so treat that as a
    # successful run. Once real tests exist this branch never triggers.
    if exitstatus == 5:
        session.exitstatus = 0
