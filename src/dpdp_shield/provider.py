"""Fixed-destination, text-only transport for the OpenAI Responses API."""

import json
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .gateway import SanitizedRequest


RESPONSES_URL = "https://api.openai.com/v1/responses"
MAX_PROVIDER_BYTES = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OpenAIResponses:
    def __init__(self, api_key: str, model: str, *, open_request=None):
        if not re.fullmatch(r"[!-~]{1,512}", api_key) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", model):
            raise ValueError("INVALID_PROVIDER_CONFIGURATION")
        self._key = api_key
        self._model = model
        # Pin the destination and avoid forwarding the credential through redirects or environment proxies.
        self._open = open_request or build_opener(ProxyHandler({}), NoRedirect()).open

    def __call__(self, request: SanitizedRequest) -> str:
        payload = {
            "model": self._model,
            "input": [
                # Tool text is supplied as context. This endpoint never makes tool calls.
                {"role": "user" if item.role == "tool" else item.role, "content": item.content}
                for item in request.messages
            ],
            "store": False,
            "stream": False,
            "max_output_tokens": 512,
        }
        outbound = Request(
            RESPONSES_URL, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
        )
        try:
            with self._open(outbound, timeout=20) as response:
                if response.status != 200:
                    raise ValueError("PROVIDER_RESPONSE")
                data = response.read(MAX_PROVIDER_BYTES + 1)
        except HTTPError as error:
            error.close()
            raise
        if len(data) > MAX_PROVIDER_BYTES:
            raise ValueError("PROVIDER_RESPONSE")

        document = json.loads(data)
        if document.get("status") != "completed":
            raise ValueError("PROVIDER_RESPONSE")
        messages = []
        for item in document["output"]:
            if item.get("type") == "message" and item.get("role") == "assistant":
                for part in item["content"]:
                    if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                        messages.append(part["text"])
                    elif part.get("type") == "refusal":
                        messages.append("The model declined this request.")
        if not messages:
            raise ValueError("PROVIDER_RESPONSE")
        return "\n".join(messages)
