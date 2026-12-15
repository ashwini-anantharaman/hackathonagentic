"""Anthropic API with the same converse() interface as the Bedrock runtime client.

MODEL_PROVIDER=anthropic swaps this in as aws_clients.bedrock, so every caller (scribe, matcher,
finished/substep checks, procedure ingestion, coach, breakdown) keeps its prompts and JSON parsing.
It accepts Bedrock-style messages (text + image blocks) and returns a Bedrock-shaped response.
Errors are raised as botocore ClientError, so the existing AWS error handling applies unchanged.
The key comes from .env (LLM_API_KEY), never from code.

Thinking is turned off: these are short, latency-sensitive JSON replies (30-6000 max tokens), and on
Claude Haiku 5.5 thinking is on by default and can use the whole max_tokens before any answer appears.
`disabled` is accepted on Haiku 5.5 at effort high or below (its default is medium). No temperature:
current models reject sampling parameters.
"""
import base64

import anthropic
from botocore.exceptions import ClientError

import config

TIMEOUT_SECONDS = 60
MAX_RETRIES = 2  # the SDK retries 429 / 5xx / connection errors itself

# HTTP status -> the Bedrock error code the rest of the app already understands
_CODES = {400: "ValidationException", 401: "UnrecognizedClientException", 403: "AccessDeniedException",
          404: "ResourceNotFoundException", 413: "ValidationException", 429: "ThrottlingException",
          529: "ServiceUnavailableException"}

_client = None


def _error(code, message):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Converse")


def _get_client():
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise _error("UnrecognizedClientException", "LLM_API_KEY is not set in .env")
        _client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=TIMEOUT_SECONDS,
                                      max_retries=MAX_RETRIES)
    return _client


def _block(b):
    """One Bedrock content block -> one Anthropic content block."""
    if "text" in b:
        return {"type": "text", "text": b["text"]}
    if "image" in b:
        img = b["image"]
        fmt = img.get("format", "jpeg").lower()
        return {"type": "image", "source": {"type": "base64", "media_type": f"image/{'jpeg' if fmt == 'jpg' else fmt}",
                                            "data": base64.standard_b64encode(img["source"]["bytes"]).decode()}}
    raise _error("ValidationException", f"unsupported content block: {sorted(b)}")


class AnthropicConverse:
    """Drop-in for boto3's bedrock-runtime client (only converse() is used)."""

    def converse(self, modelId=None, system=None, messages=None, inferenceConfig=None, **_):
        kwargs = {
            "model": config.ANTHROPIC_MODEL,  # always the Anthropic model, whatever Bedrock id the caller passes
            "max_tokens": int((inferenceConfig or {}).get("maxTokens", 1024)),
            "messages": [{"role": m["role"], "content": [_block(b) for b in m["content"]]} for m in messages or []],
            "thinking": {"type": "disabled"},
        }
        sys_text = "\n\n".join(s["text"] for s in system or [] if s.get("text"))
        if sys_text:
            kwargs["system"] = sys_text
        try:
            resp = _get_client().messages.create(**kwargs)
        except anthropic.APIStatusError as e:
            raise _error(_CODES.get(e.status_code, "InternalServerException"),
                         f"Anthropic HTTP {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:  # includes timeouts, after the SDK's retries
            raise _error("ServiceUnavailableException", f"Anthropic API unreachable: {e}") from e
        if resp.stop_reason == "refusal":
            raise _error("ValidationException", "Anthropic declined this request (refusal)")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}},
                "stopReason": resp.stop_reason,
                "usage": {"inputTokens": resp.usage.input_tokens, "outputTokens": resp.usage.output_tokens}}
