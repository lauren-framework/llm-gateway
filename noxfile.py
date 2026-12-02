"""Nox sessions for the LLM Gateway."""

import nox

nox.options.default_venv_backend = "uv"
nox.options.sessions = ["lint", "test"]

PYTHON_VERSIONS = ["3.13", "3.12", "3.11"]


@nox.session(python=PYTHON_VERSIONS[1])
def lint(session: nox.Session) -> None:
    """Static analysis with ruff."""
    session.install("-e.", "ruff>=0.5")
    session.run("ruff", "check", "src", "tests")


@nox.session(python=PYTHON_VERSIONS[1])
def test(session: nox.Session) -> None:
    """Full test suite with coverage gate."""
    session.install("-e.", "pytest", "pytest-asyncio", "pytest-cov", "uvicorn")
    session.run(
        "pytest",
        "tests",
        "-q",
        "--cov=llm_gateway",
        "--cov-report=term-missing",
        "--cov-fail-under=90",
        *session.posargs,
    )


@nox.session(python=PYTHON_VERSIONS[1])
def test_fast(session: nox.Session) -> None:
    """Unit and integration tests only (no streaming/performance tiers)."""
    session.install("-e.", "pytest", "pytest-asyncio", "pytest-cov", "uvicorn")
    session.run("pytest", "tests/unit", "tests/integration", "-q", *session.posargs)


@nox.session(python=PYTHON_VERSIONS)
def test_matrix(session: nox.Session) -> None:
    """Compatibility matrix across supported Python versions."""
    session.install("-e.", "pytest", "pytest-asyncio", "uvicorn")
    session.run("pytest", "tests/unit", "tests/integration", "-q", *session.posargs)
