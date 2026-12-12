"""Tests for new Gaia agent features: inline extraction, conflict detection, AGENT.md loading."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from conftest import _make_mock_run_result

# ── Fixtures ────────────────────────────────────────────────────────────


@pytest.fixture()
def mock_openai_chat_model() -> MagicMock:
    """Return a mock OpenAIChatModel."""
    return MagicMock()


@pytest.fixture()
def gaia_agent(mock_openai_chat_model):
    """Build a Gaia instance with mocked dependencies."""
    mock_core_agent = MagicMock()
    mock_core_agent.run_stream = MagicMock(
        return_value=_make_mock_run_result(["hello world"])
    )

    with (
        patch(
            "gaia.core.agent.base.OpenAIChatModel", return_value=mock_openai_chat_model
        ),
        patch("gaia.core.agent.base.OpenAIProvider"),
        patch("gaia.core.agent.base.Agent", return_value=mock_core_agent),
    ):
        from gaia.core.agent.base import Gaia

        agent = Gaia("You are a helpful assistant.")
        agent._Gaia__core_agent = mock_core_agent
        return agent


# ── Inline fact extraction ──────────────────────────────────────────────


class TestPostTurnExtract:
    """Tests for Gaia.post_turn_extract()."""

    @pytest.mark.asyncio
    async def test_saves_facts_to_semantic_memory(self, gaia_agent):
        """post_turn_extract saves extracted facts to semantic memory."""
        mock_memory = AsyncMock()
        # Empty list = not a duplicate AND no conflict (both use
        # semantic_similarity_search now)
        mock_memory.semantic_similarity_search = AsyncMock(return_value=[])
        gaia_agent._memory = mock_memory

        # Mock the extraction agent to return a fact
        mock_extraction_agent = MagicMock()
        mock_result = MagicMock()
        mock_result.output.facts = [
            MagicMock(text="User prefers Python", confidence=0.8),
        ]
        mock_extraction_agent.run = AsyncMock(return_value=mock_result)
        gaia_agent._Gaia__extraction_agent = mock_extraction_agent

        with (
            patch("gaia.core.agent.base.asyncio.sleep", return_value=None),
            patch(
                "gaia.core.agent.base.Gaia._classify_fact", return_value="preference"
            ),
        ):
            saved = await gaia_agent.post_turn_extract(
                "I use Python for everything",
                "Got it! Python is a great choice.",
            )

        mock_memory.semantic_insert.assert_awaited_once()
        call_kwargs = mock_memory.semantic_insert.await_args.kwargs
        assert call_kwargs["content"] == "User prefers Python"
        assert call_kwargs["category"] == "preference"
        assert saved == 1

    @pytest.mark.asyncio
    async def test_skips_duplicate_facts(self, gaia_agent):
        """post_turn_extract skips facts that already exist (Jaccard dedup)."""
        mock_memory = AsyncMock()
        mock_memory.semantic_similarity_search = AsyncMock(return_value=True)
        gaia_agent._memory = mock_memory

        mock_extraction_agent = MagicMock()
        mock_result = MagicMock()
        mock_result.output.facts = [
            MagicMock(text="User prefers Python", confidence=0.8),
        ]
        mock_extraction_agent.run = AsyncMock(return_value=mock_result)
        gaia_agent._Gaia__extraction_agent = mock_extraction_agent

        with (
            patch("gaia.core.agent.base.asyncio.sleep", return_value=None),
            patch(
                "gaia.core.agent.base.Gaia._classify_fact", return_value="preference"
            ),
        ):
            saved = await gaia_agent.post_turn_extract(
                "I use Python",
                "Python is great.",
            )

        mock_memory.semantic_insert.assert_not_called()
        assert saved == 0

    @pytest.mark.asyncio
    async def test_returns_zero_when_no_memory(self, gaia_agent):
        """post_turn_extract returns 0 when _memory is None."""
        gaia_agent._memory = None

        result = await gaia_agent.post_turn_extract(
            "test prompt",
            "test response",
        )

        assert result == 0

    @pytest.mark.asyncio
    async def test_returns_zero_when_extraction_fails(self, gaia_agent):
        """post_turn_extract returns 0 and never raises."""
        mock_memory = AsyncMock()
        gaia_agent._memory = mock_memory

        mock_extraction_agent = MagicMock()
        mock_extraction_agent.run = AsyncMock(side_effect=RuntimeError("model timeout"))
        gaia_agent._Gaia__extraction_agent = mock_extraction_agent

        with patch("gaia.core.agent.base.asyncio.sleep", return_value=None):
            result = await gaia_agent.post_turn_extract(
                "test",
                "response",
            )

        assert result == 0

    @pytest.mark.asyncio
    async def test_returns_zero_when_extraction_empty(self, gaia_agent):
        """post_turn_extract returns 0 when extraction yields no facts."""
        mock_memory = AsyncMock()
        gaia_agent._memory = mock_memory

        mock_extraction_agent = MagicMock()
        mock_result = MagicMock()
        mock_result.output.facts = []  # extraction succeeded but no facts
        mock_extraction_agent.run = AsyncMock(return_value=mock_result)
        gaia_agent._Gaia__extraction_agent = mock_extraction_agent

        with patch("gaia.core.agent.base.asyncio.sleep", return_value=None):
            result = await gaia_agent.post_turn_extract(
                "test",
                "response",
            )

        assert result == 0
        mock_memory.semantic_insert.assert_not_called()


# Conflict detection tests live in tests/test_conflict_detection.py
# (canonical home — kept in one place to avoid stale duplicates).


class TestPostTurnExtractConflict:
    """Tests for post_turn_extract with conflicting facts."""

    @pytest.mark.asyncio
    async def test_saves_conflicting_facts_with_prefix(self, gaia_agent):
        """Conflicting facts are saved with [CONFLICT] prefix and confidence 0.5."""
        mock_memory = AsyncMock()
        # First call: dedup check → empty (not a duplicate).
        # Second call: conflict detection → one overlapping fact.
        mock_memory.semantic_similarity_search = AsyncMock(
            side_effect=[
                [],
                [
                    {
                        "fact_id": "fact-1",
                        "content": "User prefers Coffee",
                        "category": "preference",
                    }
                ],
            ]
        )
        gaia_agent._memory = mock_memory

        mock_extraction_agent = MagicMock()
        mock_result = MagicMock()
        mock_result.output.facts = [
            MagicMock(text="User prefers Tea", confidence=0.8),
        ]
        mock_extraction_agent.run = AsyncMock(return_value=mock_result)
        gaia_agent._Gaia__extraction_agent = mock_extraction_agent

        with (
            patch("gaia.core.agent.base.asyncio.sleep", return_value=None),
            patch(
                "gaia.core.agent.base.Gaia._classify_fact", return_value="preference"
            ),
        ):
            await gaia_agent.post_turn_extract(
                "I switched from Coffee to Tea",
                "Got it, Tea it is.",
            )

        # The conflict call should be saved with [CONFLICT] prefix
        calls = mock_memory.semantic_insert.call_args_list
        assert len(calls) == 1
        assert "[CONFLICT]" in calls[0].kwargs["content"]
        assert calls[0].kwargs["confidence"] == 0.5
        assert calls[0].kwargs["source_id"] == "fact-1"


# ── ainteract extraction policy (batch-only, issue #5) ───────────────────


class TestAinteractNoInlineExtraction:
    """Issue #5: ainteract() must NOT extract inline — extraction is batch-only.

    Extraction now happens once per N turns via ``extract_from_history``
    (called by the periodic extractor), not on every turn.
    """

    @pytest.mark.asyncio
    async def test_does_not_inline_extract_after_turn(self, gaia_agent):
        """ainteract does not call post_turn_extract — periodic handles it."""
        mock_memory = AsyncMock()
        gaia_agent._memory = mock_memory

        mock_extraction_agent = MagicMock()
        mock_result = MagicMock()
        mock_result.output.facts = []
        mock_extraction_agent.run = AsyncMock(return_value=mock_result)
        gaia_agent._Gaia__extraction_agent = mock_extraction_agent
        gaia_agent._Gaia__message_hist = [
            {"role": "user", "content": "hello"},
        ]

        # Patch post_turn_extract on the class to verify it is NOT called.
        with (
            patch("gaia.core.agent.base.asyncio.sleep", return_value=None),
            patch.object(
                type(gaia_agent),
                "post_turn_extract",
                new=AsyncMock(return_value=0),
            ) as mock_extract,
        ):
            tokens = []
            async for token in gaia_agent.ainteract("hello there"):
                tokens.append(token)

        # No inline extraction on a completed turn (batch-only extraction).
        mock_extract.assert_not_awaited()
        assert tokens == ["hello world"]


# ── reconfigure with system_prompt ──────────────────────────────────────


class TestReconfigure:
    """Tests for Gaia.reconfigure()."""

    def test_reconfigure_accepts_system_prompt(self, gaia_agent):
        """reconfigure accepts system_prompt parameter."""
        old_prompt = gaia_agent._system_prompt

        gaia_agent.reconfigure(system_prompt="New system prompt text")

        assert gaia_agent._system_prompt == "New system prompt text"
        assert gaia_agent._system_prompt != old_prompt

    def test_reconfigure_preserves_other_fields(self, gaia_agent):
        """reconfigure with only system_prompt doesn't change model/endpoint."""
        old_model = gaia_agent._model_name
        old_endpoint = gaia_agent._endpoint

        gaia_agent.reconfigure(system_prompt="new prompt")

        assert gaia_agent._model_name == old_model
        assert gaia_agent._endpoint == old_endpoint

    def test_reconfigure_empty_values_skip(self, gaia_agent):
        """reconfigure ignores empty string values."""
        old_model = gaia_agent._model_name
        old_endpoint = gaia_agent._endpoint

        gaia_agent.reconfigure(model_name="", endpoint="")

        assert gaia_agent._model_name == old_model
        assert gaia_agent._endpoint == old_endpoint

    def test_reconfigure_clears_message_history(self, gaia_agent):
        """reconfigure() unconditionally clears message history."""
        gaia_agent._Gaia__message_hist = [{"role": "user", "content": "hello"}]
        assert len(gaia_agent._Gaia__message_hist) == 1

        gaia_agent.reconfigure(model_name="different")

        # reconfigure resets __message_hist = [] regardless of what changed
        assert gaia_agent._Gaia__message_hist == []

    def test_reconfigure_rebuilds_core_agent_via_make_core_agent(self, gaia_agent):
        """reconfigure() rebuilds the core agent through _make_core_agent."""
        old_agent = gaia_agent._Gaia__core_agent
        new_agent = MagicMock()

        with patch.object(
            gaia_agent, "_make_core_agent", return_value=new_agent
        ) as mock_make:
            gaia_agent.reconfigure(model_name="new-model")

        mock_make.assert_called_once()
        assert gaia_agent._Gaia__core_agent is new_agent
        assert gaia_agent._Gaia__core_agent is not old_agent


# ── Core agent system prompt closure ────────────────────────────────────


class TestCoreAgentSystemPrompt:
    """Tests for the _create_system_prompt closure in _make_core_agent()."""

    @staticmethod
    def _capture_prompt(agent, summary: str) -> str:
        """Build the core agent, capture the decorated closure, call it."""
        captured = []
        mock_core = MagicMock()
        # system_prompt acts as a decorator; record the function it wraps.
        mock_core.system_prompt = lambda fn: (captured.append(fn), fn)[1]
        agent._Gaia__user_summary = summary
        with patch("gaia.core.agent.base.Agent", return_value=mock_core):
            agent._make_core_agent(MagicMock())
        return captured[0]()

    def test_omits_dosier_header_when_summary_empty(self, gaia_agent):
        """Empty summary → no dangling dosier header; non-empty → header with newline."""
        prompt = self._capture_prompt(gaia_agent, "")
        assert "### User Dosier" not in prompt

        prompt = self._capture_prompt(gaia_agent, "User likes Python.")
        assert "### User Dosier / Summary:\n" in prompt
        assert "Summary:Below" not in prompt


# ── Classification ──────────────────────────────────────────────────────


class TestClassifyFact:
    """Tests for Gaia._classify_fact()."""

    def test_classifies_preference(self):
        """Facts with preference keywords are classified as 'preference'."""
        from gaia.core.agent.base import Gaia

        # "likes" triggers preference
        assert Gaia._classify_fact("User likes Python") == "preference"
        # "dislikes" triggers preference
        assert Gaia._classify_fact("User dislikes coffee") == "preference"
        # "city" triggers preference
        assert Gaia._classify_fact("User lives in NYC") == "preference"
        # "name" triggers preference
        assert Gaia._classify_fact("User name is John") == "preference"

    def test_classifies_project(self):
        """Facts with project keywords are classified as 'project'."""
        from gaia.core.agent.base import Gaia

        assert Gaia._classify_fact("User is building a web app") == "project"
        assert Gaia._classify_fact("User fixed a Docker bug") == "project"
        assert Gaia._classify_fact("User deployed to Kubernetes") == "project"

    def test_classifies_general(self):
        """Facts with no keywords are classified as 'general'."""
        from gaia.core.agent.base import Gaia

        assert Gaia._classify_fact("User says hello") == "general"
        assert Gaia._classify_fact("User enjoys music") == "general"
