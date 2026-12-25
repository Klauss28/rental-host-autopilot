"""The Claude responder: one Messages API call, structured output, no text on any failure."""

import json

import anthropic

from .. import config
from .models import LANGUAGES, Reply, ReplyContext, failure
from .prompt import SCHEMA, chat_messages, system_prompt

DEFAULT_MODEL = "claude-opus-5-6"
# Thinking tokens count against max_tokens; the reply itself is a few hundred at most.
MAX_TOKENS = 2048
TIMEOUT_SECONDS = 25.0
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = ("claude-opus-5", "claude-sonnet-5", "claude-fable-5")
MAX_REPLY_CHARS = 1500


def model_name() -> str:
    return config.get("HOSTPILOT_MODEL") or DEFAULT_MODEL


def has_credentials() -> bool:
    """Ask the SDK, which looks at the key, the token, a named profile, federation and the
    sign-in of `ant auth login`. Nothing is printed or kept."""
    try:
        client = anthropic.Anthropic()
    except (anthropic.AnthropicError, OSError, ValueError):
        return False
    return bool(client.api_key or client.auth_token or client.credentials)


class ClaudeResponder:
    author = "claude"

    def __init__(self, client=None, model: str | None = None):
        self._client = client
        self.model = model or model_name()

    def _get_client(self):
        if self._client is None:
            if not has_credentials():
                return None
            self._client = anthropic.Anthropic(timeout=TIMEOUT_SECONDS, max_retries=1)
        return self._client

    def respond(self, context: ReplyContext) -> Reply:
        messages = chat_messages(context.history)
        if not messages:
            return failure(self.author, "There is no guest message to answer.")
        client = self._get_client()
        if client is None:
            return failure(self.author, "No Claude credentials were found.")
        request: dict = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": system_prompt(context),
            "messages": messages,
            "output_config": {
                "effort": "low",
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            "timeout": TIMEOUT_SECONDS,
        }
        if self.model.startswith(FALLBACK_MODELS):
            request["betas"] = [FALLBACK_BETA]
            request["fallbacks"] = "default"
        try:
            response = client.beta.messages.create(**request)
        except anthropic.AuthenticationError:
            return self._failed("Claude refused the credentials.")
        except anthropic.PermissionDeniedError:
            return self._failed("The Claude credentials are not allowed to do this.")
        except anthropic.NotFoundError:
            return self._failed("Claude does not know this model name. Check HOSTPILOT_MODEL.")
        except anthropic.RateLimitError:
            return self._failed("Claude is rate limited right now.")
        except anthropic.BadRequestError:
            return self._failed("Claude rejected the request.")
        except anthropic.APITimeoutError:
            return self._failed("Claude took too long to answer.")
        except anthropic.APIConnectionError:
            return self._failed("Claude could not be reached.")
        except anthropic.InternalServerError:
            return self._failed("Claude had a server problem (includes overloaded).")
        except anthropic.APIStatusError:
            return self._failed("Claude returned an error.")
        except anthropic.AnthropicError:
            return self._failed("The Claude client failed.")
        return self._read(response)

    def _failed(self, reason: str) -> Reply:
        return failure(self.author, reason)

    def _read(self, response) -> Reply:
        stop = response.stop_reason
        if stop == "refusal":
            return self._failed("Claude declined to answer this message.")
        if stop == "max_tokens":
            return self._failed("Claude's answer was cut off.")
        if stop == "schema_enforcement_failed":
            return self._failed("Claude's answer did not fit the expected format.")
        if stop != "end_turn":
            return self._failed("Claude stopped without a usable answer.")
        texts = [block.text for block in response.content if block.type == "text"]
        if not texts:
            return self._failed("Claude gave no answer.")
        try:
            data = json.loads(texts[-1])
        except ValueError:
            return self._failed("Claude's answer was not readable.")
        reply = self._validate(data)
        if reply is None:
            return self._failed("Claude's answer did not fit the expected format.")
        return reply

    def _validate(self, data) -> Reply | None:
        if not isinstance(data, dict):
            return None
        language, text = data.get("language"), data.get("reply")
        needs_host, reason = data.get("needs_host"), data.get("reason")
        if language not in LANGUAGES or not isinstance(text, str):
            return None
        if not isinstance(needs_host, bool) or not isinstance(reason, str):
            return None
        text = text.strip()
        if not text or len(text) > MAX_REPLY_CHARS:
            return None
        reason = " ".join(reason.split())[:300]
        if needs_host and not reason:
            reason = "Claude asks you to answer this one."
        return Reply(language, text, needs_host, reason if needs_host else "", self.author)
