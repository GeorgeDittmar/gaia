"""Tests for conflict detection fix and last_summary_time property.

Covers two bug fixes:
1. ``_detect_facts_conflict`` calls ``semantic_similarity_search``
   (which accepts ``distance_threshold``) instead of ``semantic_search``
   (which raised TypeError on that kwarg, silently disabling conflict
   detection).
2. ``Gaia.last_summary_time`` is exposed as a timezone-aware property.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture()
def gaia_agent():
    """Build a Gaia instance with mocked LLM dependencies."""
    mock_core_agent = MagicMock()
    with (
        patch("gaia.core.agent.base.OpenAIChatModel"),
        patch("gaia.core.agent.base.OpenAIProvider"),
        patch("gaia.core.agent.base.Agent", return_value=mock_core_agent),
    ):
        from gaia.core.agent.base import Gaia

        return Gaia("You are a helpful assistant.")


# ── Conflict detection ──────────────────────────────────────────────────


class TestDetectFactsConflict:
    """Tests for Gaia._detect_facts_conflict()."""

    @pytest.mark.asyncio
    async def test_calls_similarity_search_not_semantic_search(self, gaia_agent):
        """The fix: semantic_similarity_search is used, never semantic_search."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(return_value=[])
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict(
            "User prefers Python over JavaScript"
        )

        mock_memory.semantic_similarity_search.assert_awaited_once()
        kwargs = mock_memory.semantic_similarity_search.await_args.kwargs
        assert kwargs["distance_threshold"] == 0.75
        assert kwargs["limit"] == 5
        mock_memory.semantic_search.assert_not_called()
        assert result is None

    @pytest.mark.asyncio
    async def test_detects_conflict_on_moderate_overlap(self, gaia_agent):
        """A fact with 0.3 < jaccard < 0.75 token overlap is a conflict."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(
            return_value=[
                {"fact_id": "abc", "content": "User prefers Python over Java"},
            ]
        )
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict(
            "User prefers Python over JavaScript"
        )

        # {user, prefers, python, over, javascript} vs
        # {user, prefers, python, over, java} → jaccard 4/6 ≈ 0.67
        assert result is not None
        assert result["fact_id"] == "abc"
        assert 0.3 < result["jaccard"] < 0.75

    @pytest.mark.asyncio
    async def test_no_conflict_when_no_similarity_matches(self, gaia_agent):
        """Empty similarity results → no conflict."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(return_value=[])
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict(
            "User prefers Python over JavaScript"
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_no_conflict_when_no_overlap(self, gaia_agent):
        """Similarity matches with no shared tokens are not conflicts."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(
            return_value=[
                {"fact_id": "xyz", "content": "User lives in Berlin"},
            ]
        )
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict(
            "User prefers Python over JavaScript"
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_no_conflict_when_no_memory(self, gaia_agent):
        """No memory store → no conflict, no search."""
        gaia_agent._memory = None

        result = await gaia_agent._detect_facts_conflict("User likes dogs")

        assert result is None

    @pytest.mark.asyncio
    async def test_identical_content_is_not_a_conflict(self, gaia_agent):
        """Jaccard >= 0.75 (near-identical) is dedup territory, not conflict."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(
            return_value=[
                {"fact_id": "f1", "content": "User prefers Coffee"},
            ]
        )
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict("User prefers Coffee")

        # Identical tokens → jaccard 1.0 → above the conflict band
        assert result is None

    @pytest.mark.asyncio
    async def test_short_fact_skips_search(self, gaia_agent):
        """Facts with fewer than 3 tokens are too short to check."""
        mock_memory = AsyncMock()
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict("likes cats")

        mock_memory.semantic_similarity_search.assert_not_called()
        assert result is None

    @pytest.mark.asyncio
    async def test_search_error_returns_none(self, gaia_agent):
        """A failing similarity search degrades to no conflict, not a crash."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(
            side_effect=RuntimeError("store down")
        )
        gaia_agent._memory = mock_memory

        result = await gaia_agent._detect_facts_conflict(
            "User prefers Python over JavaScript"
        )

        assert result is None


# ── last_summary_time property ──────────────────────────────────────────


class TestLastSummaryTime:
    """Tests for the Gaia.last_summary_time property."""

    def test_none_initially(self, gaia_agent):
        """A fresh agent has never generated a summary."""
        assert gaia_agent.last_summary_time is None

    @pytest.mark.asyncio
    async def test_generate_user_summary_sets_aware_timestamp(self, gaia_agent):
        """generate_user_summary stores a timezone-aware timestamp.

        Pins the naive→aware fix at the write site: the TUI compares this
        value against ``datetime.now(timezone.utc)``, and a naive datetime
        there raises TypeError (silently swallowed → summaries stop
        refreshing).
        """
        mock_memory = AsyncMock()
        mock_memory.episodic_search = AsyncMock(return_value=[])
        mock_memory.semantic_search = AsyncMock(
            return_value=[{"content": "User likes Python"}]
        )
        gaia_agent._memory = mock_memory

        mock_summary_agent = MagicMock()
        mock_result = MagicMock()
        mock_result.output.strip.return_value = "# User Summary"
        mock_summary_agent.run = AsyncMock(return_value=mock_result)

        with (
            patch("gaia.core.agent.base.asyncio.sleep", new=AsyncMock()),
            patch.object(
                type(gaia_agent),
                "_make_summary_agent",
                return_value=mock_summary_agent,
            ),
            patch.object(type(gaia_agent), "_save_user_summary"),
        ):
            result = await gaia_agent.generate_user_summary()

        assert result == "# User Summary"
        ts = gaia_agent.last_summary_time
        assert ts is not None, "timestamp was not set"
        assert ts.tzinfo is not None, "timestamp must be timezone-aware"
        # The TUI comparison must not raise
        assert (datetime.now(timezone.utc) - ts).total_seconds() >= 0

    def test_property_exists_on_class(self, gaia_agent):
        """The TUI accesses ``core_agent.last_summary_time`` — guard against
        the name-mangling AttributeError regression."""
        assert isinstance(
            type(gaia_agent).__dict__.get("last_summary_time"), property
        )


# ── TUI summary check (consumer of last_summary_time) ───────────────────


class TestBackgroundSummaryCheck:
    """The TUI compares last_summary_time against an aware now().

    A naive timestamp there raises TypeError, which the broad
    ``except Exception`` swallows — summaries silently stop refreshing.
    """

    @pytest.mark.asyncio
    async def test_aware_timestamp_refreshes_summary(self):
        with (
            patch("gaia.gaia_tui_app.load_config") as mock_load_config,
            patch("gaia.gaia_tui_app.Gaia"),
            patch("gaia.gaia_tui_app.MemoryFactory") as mock_factory,
        ):
            from gaia.config import Settings

            mock_load_config.return_value = Settings(model="test")
            mock_factory.create.return_value = None
            from gaia.gaia_tui_app import GaiaTUIApp

            app = GaiaTUIApp()

        mock_agent = MagicMock()
        mock_agent.last_summary_time = datetime.now(timezone.utc) - timedelta(minutes=60)
        mock_agent.generate_user_summary = AsyncMock(return_value="new summary")
        app._GaiaTUIApp__core_agent = mock_agent
        app._memory = MagicMock()

        # @work wraps the method in a Worker factory; __wrapped__ is the
        # raw coroutine, callable without a running app.
        await GaiaTUIApp._run_background_summary_check.__wrapped__(app)

        mock_agent.generate_user_summary.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_fresh_timestamp_skips_refresh(self):
        with (
            patch("gaia.gaia_tui_app.load_config") as mock_load_config,
            patch("gaia.gaia_tui_app.Gaia"),
            patch("gaia.gaia_tui_app.MemoryFactory") as mock_factory,
        ):
            from gaia.config import Settings

            mock_load_config.return_value = Settings(model="test")
            mock_factory.create.return_value = None
            from gaia.gaia_tui_app import GaiaTUIApp

            app = GaiaTUIApp()

        mock_agent = MagicMock()
        mock_agent.last_summary_time = datetime.now(timezone.utc)
        mock_agent.generate_user_summary = AsyncMock(return_value="new summary")
        app._GaiaTUIApp__core_agent = mock_agent
        app._memory = MagicMock()

        await GaiaTUIApp._run_background_summary_check.__wrapped__(app)

        mock_agent.generate_user_summary.assert_not_awaited()