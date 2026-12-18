
import os
from openai import OpenAI


class LLM:
    def __init__(self):
        api_key = os.getenv("LLM_API_KEY")
        if not api_key:
            raise RuntimeError(
                "LLM_API_KEY is missing. Add your DeepSeek API key to .env."
            )

        self.model = os.getenv("LLM_MODEL", "deepseek-chat")
        self.client = OpenAI(
            api_key=api_key,
            base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com"),
            timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "45")),
            max_retries=2,
        )

    def complete(self, messages, tools=None, max_tokens=900):
        kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        return self.client.chat.completions.create(**kwargs)

    def stream(self, messages, max_tokens=700):
        return self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0,
            max_tokens=max_tokens,
            stream=True,
            stream_options={"include_usage": True},
        )
