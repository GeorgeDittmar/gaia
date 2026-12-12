"""Regression guards for the embedding module and the Postgres memory store."""

import subprocess
import sys
from unittest.mock import MagicMock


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
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_patch_for_macos_asyncio_is_idempotent(monkeypatch):
    """Second call short-circuits on the _patched flag; nothing real is touched."""
    import multiprocessing

    from gaia.core.memory import embedding as embedding_module

    # Reset the flag so the patch body actually runs, and restore it after.
    monkeypatch.setattr(embedding_module, "_patched", False)
    monkeypatch.setattr(sys, "platform", "darwin")
    # Pre-set the env vars so the function's setdefault() can't pollute os.environ.
    monkeypatch.setenv("TQDM_DISABLE", "1")
    monkeypatch.setenv("TQDM_NO_LOCK", "1")
    # Never touch the real start method or the real tqdm library.
    mock_set_method = MagicMock()
    monkeypatch.setattr(multiprocessing, "set_start_method", mock_set_method)
    fake_tqdm = MagicMock()
    monkeypatch.setitem(sys.modules, "tqdm", fake_tqdm)
    monkeypatch.setitem(sys.modules, "tqdm.std", fake_tqdm.std)

    embedding_module._patch_for_macos_asyncio()
    embedding_module._patch_for_macos_asyncio()

    # The _patched guard must prevent a second full run.
    mock_set_method.assert_called_once_with("spawn", force=True)
    assert embedding_module._patched is True
