"""Local embedding via sentence-transformers.

Uses ``all-MiniLM-L6-v2`` — 23 MB, 384-dim, runs fast on CPU.
Downloads on first import if not cached.

All stores call ``generate_embedding(text)`` → list[float].
"""

from __future__ import annotations

import logging
import os
import sys
from functools import lru_cache
from typing import List

logger = logging.getLogger("gaia.embedding")

_MODEL_NAME = "all-MiniLM-L6-v2"
_model = None
_patched = False


def _patch_for_macos_asyncio() -> None:
    """Neutralise the multiprocessing/tqdm crash inside asyncio on macOS.

    Inside an asyncio event loop on macOS, Python's multiprocessing
    resource tracker calls ``spawnv_passfds`` with file descriptors that
    have been closed/reused by the event loop →
    ``ValueError: bad value(s) in fds_to_keep``.  sentence-transformers /
    tqdm trigger this when they create a multiprocessing RLock, so we:

      1. Disable tqdm (it uses multiprocessing for locks).
      2. Set the start method to "spawn" on macOS.
      3. Patch tqdm's class-level lock with a threading lock so it never
         calls back into the resource tracker.

    Idempotent; called once from ``_load_model()`` before the model is
    imported, so importing this module has no process-wide side effects.
    """
    global _patched
    if _patched:
        return

    os.environ.setdefault("TQDM_DISABLE", "1")
    os.environ.setdefault("TQDM_NO_LOCK", "1")

    if sys.platform == "darwin":
        import multiprocessing
        multiprocessing.set_start_method("spawn", force=True)

    # tqdm's ``get_lock()`` creates a ``TqdmDefaultWriteLock`` whose
    # ``create_mp_lock()`` → ``RLock()`` hits the resource tracker.  Patch
    # the class method and set the class-level ``_lock`` (tqdm_asyncio
    # subclasses tqdm and also needs ``_lock``).
    try:
        import threading

        _tqdm_lock = threading.Lock()

        def _tqdm_no_op_lock():
            return _tqdm_lock

        import tqdm.std  # may not be installed yet — tolerate ImportError

        tqdm.std.tqdm._lock = _tqdm_lock  # type: ignore[attr-defined]
        tqdm.std.tqdm.get_lock = _tqdm_no_op_lock  # type: ignore[assignment]
        tqdm.std.TqdmDefaultWriteLock.create_mp_lock = lambda self: None  # type: ignore[assignment]

    except ImportError:
        pass  # tqdm not installed — safe to ignore

    # Set only after the patch body runs, so a concurrent second caller
    # can't skip patching while the first is still mid-patch (all ops above
    # are idempotent, so re-running is safe).
    _patched = True


def _load_model():
    """Load (or reuse) the sentence-transformers model."""
    global _model
    if _model is None:
        _patch_for_macos_asyncio()
        try:
            from sentence_transformers import SentenceTransformer
            logger.info("loading embedding model '%s' …", _MODEL_NAME)
            _model = SentenceTransformer(_MODEL_NAME)
        except ImportError:
            raise RuntimeError(
                "sentence_transformers is not installed. "
                "Install it with: uv add sentence-transformers"
            )
    return _model


@lru_cache(maxsize=4096)
def generate_embedding(text: str) -> List[float]:
    """Return a 384-dim embedding for *text*.

    Results are cached (lru_cache) so repeated queries are free.
    """
    text = text.strip()
    if not text:
        return [0.0] * 384

    model = _load_model()
    vec = model.encode(text, normalize_embeddings=True)
    return vec.tolist()


def embedding_dim() -> int:
    """Return the dimensionality of embeddings."""
    return 384
