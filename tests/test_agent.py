"""Tests for the Gaia core agent (src/gaia/core/agent/base.py)."""

from unittest.mock import MagicMock, patch

import pytest
from conftest import _make_mock_run_result


@pytest.fixture()
def mock_openai_chat_model() -> MagicMock:
    """Return a mock OpenAIChatModel."""
    return MagicMock()


@pytest.fixture()
def gaia_agent(mock_openai_chat_model):
    """Build a Gaia instance with mocked dependencies.

    Patch pydantic-ai classes before importing Gaia so the agent
    constructor uses our mocks instead of real model providers.
    """
    mock_agent = MagicMock()
    mock_cm = _make_mock_run_result(["hello", " ", "world"])
    mock_agent.run_stream = MagicMock(return_value=mock_cm)

    with (
        patch(
            "gaia.core.agent.base.OpenAIChatModel", return_value=mock_openai_chat_model
        ),
        patch("gaia.core.agent.base.OpenAIProvider"),
        patch("gaia.core.agent.base.Agent", return_value=mock_agent),
    ):
        from gaia.core.agent.base import Gaia

        agent = Gaia("You are a helpful assistant.")
        agent._Gaia__core_agent = mock_agent  # inject our mock
        return agent


class TestGaiaInit:
    """Tests for Gaia.__init__."""

    def test_creates_agent_with_model(self, mock_openai_chat_model):
        """Gaia.__init__ creates an Agent instance."""
        with (
            patch(
                "gaia.core.agent.base.OpenAIChatModel",
                return_value=mock_openai_chat_model,
            ),
            patch("gaia.core.agent.base.OpenAIProvider"),
            patch("gaia.core.agent.base.Agent") as mock_agent_cls,
        ):
            from gaia.core.agent.base import Gaia

            Gaia("You are a helpful assistant.")

        # Core agent + extraction agent = 2 calls (at least 1 required)
        assert mock_agent_cls.call_count >= 1


class TestGaiaAinteract:
    """Tests for Gaia.ainteract()."""

    @pytest.mark.asyncio
    async def test_streams_tokens(self, gaia_agent):
        """ainteract yields tokens from the agent stream."""
        tokens = []
        async for token in gaia_agent.ainteract(prompt="hello"):
            tokens.append(token)

        assert tokens == ["hello", " ", "world"]

    @pytest.mark.asyncio
    async def test_yields_empty_when_agent_returns_nothing(self):
        """ainteract yields nothing if the agent produces no output."""
        mock_agent = MagicMock()
        mock_cm = _make_mock_run_result([])
        mock_agent.run_stream = MagicMock(return_value=mock_cm)

        from gaia.core.agent.base import Gaia

        with (
            patch("gaia.core.agent.base.OpenAIChatModel"),
            patch("gaia.core.agent.base.OpenAIProvider"),
            patch("gaia.core.agent.base.Agent", return_value=mock_agent),
        ):
            agent = Gaia("You are a helpful assistant.")
            agent._Gaia__core_agent = mock_agent

        tokens = [t async for t in agent.ainteract(prompt="")]
        assert tokens == []

    @pytest.mark.asyncio
    async def test_calls_run_stream_with_prompt(self, gaia_agent):
        """ainteract passes the prompt to run_stream."""
        tokens = []
        async for token in gaia_agent.ainteract(prompt="test prompt"):
            tokens.append(token)

        gaia_agent._Gaia__core_agent.run_stream.assert_called_once_with(
            "test prompt", message_history=[]
        )

    @pytest.mark.asyncio
    async def test_is_async_generator(self):
        """ainteract returns an async generator (not a list)."""
        from gaia.core.agent.base import Gaia

        with (
            patch("gaia.core.agent.base.OpenAIChatModel"),
            patch("gaia.core.agent.base.OpenAIProvider"),
            patch("gaia.core.agent.base.Agent") as mock_agent_cls,
        ):
            mock_cm = _make_mock_run_result(["x"])
            mock_agent = MagicMock()
            mock_agent.run_stream = MagicMock(return_value=mock_cm)
            mock_agent_cls.return_value = mock_agent
            agent = Gaia("You are a helpful assistant.")
            agent._Gaia__core_agent = mock_agent

        result = agent.ainteract(prompt="x")
        assert hasattr(result, "__aiter__")
