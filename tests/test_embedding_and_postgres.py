"""Regression guards for the embedding module and the Postgres memory store."""

import subprocess
import sys


def test_postgres_store_implements_memory_store():
    """Instantiation fails if any MemoryStore abstract method is dropped or renamed."""
    from gaia.core.memory.base import MemoryStore
    from gaia.core.memory.postgres_store import PostgresMemoryStore
    assert isinstance(PostgresMemoryStore(), MemoryStore)


def test_embedding_import_has_no_side_effects():
    """Importing gaia.core.memory.embedding must not touch multiprocessing/tqdm.

    Runs in a subprocess because in-process other tests may already have
    triggered the patch, making the assertion order-dependent.
    """
    code = (
        "import multiprocessing, os, sys;"
        "import gaia.core.memory.embedding;"
        "assert multiprocessing.get_start_method(allow_none=True) is None, 'start method was set at import';"
        "assert 'TQDM_DISABLE' not in os.environ, 'TQDM env var set at import';"
        "assert 'tqdm' not in sys.modules, 'tqdm imported at import'"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr