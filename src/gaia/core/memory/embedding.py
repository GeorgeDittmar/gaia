"""Local embedding via sentence-transformers.

Uses ``all-MiniLM-L6-v2`` — 23 MB, 384-dim, runs fast on CPU.
Downloads on first import if not cached.

All stores call ``generate_embedding(text)`` → list[float].
"""

from __future__ import annotations

import logging
import os
import sys

# ── Prevent multiprocessing resource tracker from crashing ─────
#
# Inside an asyncio event loop on macOS, Python's multiprocessing
# resource tracker calls ``spawnv_passfds`` with file descriptors
# that have been closed/reused by the event loop →
# ``ValueError: bad value(s) in fds_to_keep``.
#
# sentence-transformers / tqdm trigger this when they create a
# multiprocessing RLock.  We neutralise the problem by:
#   1. Setting start method to "spawn" before anything else imports
#      multiprocessing (avoids mixed start-method state).
#   2. Disabling tqdm entirely (it uses multiprocessing for locks).
#   3. Replacing any lingering multiprocessing lock with a threading
#      lock, so tqdm never calls back into the resource tracker.
#
# Order matters: env vars first, then start method, then patch.
# ─────────────────────────────────────────────────────────────────

os.environ.setdefault("TQDM_DISABLE", "1")
os.environ.setdefault("TQDM_NO_LOCK", "1")

if sys.platform == "darwin":
    import multiprocessing
    multiprocessing.set_start_method("spawn", force=True)

# Patch tqdm *before* sentence_transformers loads it.
#
# tqdm's ``tqdm`` class has a classmethod ``get_lock()`` that creates a
# ``TqdmDefaultWriteLock()`` instance.  That instance's ``__init__`` calls
# ``create_mp_lock()`` → ``RLock()`` → multiprocessing resource tracker →
# ``ValueError: bad value(s) in fds_to_keep`` inside an asyncio event loop
# on macOS.
#
# We patch both the ``tqdm`` class method AND set the class-level ``_lock``
# so tqdm's ``__init__`` can do ``with self._lock``.  tqdm_asyncio subclasses
# tqdm and also needs ``_lock``.
try:
    import threading

    _tqdm_lock = threading.Lock()

    def _tqdm_no_op_lock():
        return _tqdm_lock

    import tqdm.std  # may not be installed yet — tolerate ImportError

    # Set the lock on the tqdm class so ``__init__``'s ``with self._lock`` works
    tqdm.std.tqdm._lock = _tqdm_lock  # type: ignore[attr-defined]

    # Patch tqdm.std.tqdm.get_lock (classmethod on the main tqdm class)
    tqdm.std.tqdm.get_lock = _tqdm_no_op_lock  # type: ignore[assignment]

    # Also patch TqdmDefaultWriteLock.create_mp_lock as a defensive measure
    tqdm.std.TqdmDefaultWriteLock.create_mp_lock = lambda self: None  # type: ignore[assignment]

except ImportError:
    pass  # tqdm / sentence_transformers not installed yet — safe to ignore


from functools import lru_cache
from typing import List

logger = logging.getLogger("gaia.embedding")

_MODEL_NAME = "all-MiniLM-L6-v2"
_model = None


def _load_model():
    """Load (or reuse) the sentence-transformers model."""
    global _model
    if _model is None:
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
