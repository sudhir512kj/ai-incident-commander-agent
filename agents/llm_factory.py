"""LLM factory — supports OpenAI and Anthropic via LLM_PROVIDER env var."""
import os
from functools import lru_cache
from langchain_core.language_models import BaseChatModel


@lru_cache(maxsize=1)
def get_llm(temperature: float = 0) -> BaseChatModel:
    provider = os.getenv("LLM_PROVIDER", "openai").lower()
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model="claude-3-5-sonnet-20241022", temperature=temperature)
    else:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model="gpt-4o", temperature=temperature)
