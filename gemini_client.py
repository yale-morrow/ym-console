"""Shared stdlib REST client and pricing helper for Gemini Flash-Lite."""

import json
import os
import re
from urllib.request import Request, urlopen


class GeminiRestClient:
    """Shared stdlib REST client for Gemini JSON generation (text + optional image)."""

    DEFAULT_MODEL = "gemini-3.5-flash-lite"

    @classmethod
    def model_id(cls, override=None):
        if override:
            return str(override).strip()
        return os.environ.get("TRADING_GEMINI_MODEL", cls.DEFAULT_MODEL).strip() or cls.DEFAULT_MODEL

    @classmethod
    def is_configured(cls):
        return bool(os.environ.get("GEMINI_API_KEY", "").strip())

    @staticmethod
    def compute_microcents(in_tok, out_tok):
        """Estimate in millionths of a dollar, despite the legacy field name.

        Assumes $0.25/1M input and $1.50/1M output. This is not a billing receipt.
        """
        return (max(0, int(in_tok)) * 25 + 99) // 100 + (max(0, int(out_tok)) * 150 + 99) // 100

    @classmethod
    def generate_json(
        cls,
        prompt,
        *,
        image_b64=None,
        image_mime="image/jpeg",
        temperature=0.15,
        timeout=10.0,
        model=None,
        opener=None,
    ):
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise ValueError("GEMINI_API_KEY is not set")
        model_id = cls.model_id(model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"
        parts = [{"text": prompt}]
        if image_b64:
            clean_b64 = re.sub(r"^data:[^;]+;base64,", "", str(image_b64).strip())
            parts.append({"inlineData": {"mimeType": image_mime or "image/jpeg", "data": clean_b64}})
        body = {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
        }
        req = Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        fn = opener or urlopen
        with fn(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        usage = data.get("usageMetadata", {})
        in_tok = int(usage.get("promptTokenCount", 0))
        out_tok = int(usage.get("candidatesTokenCount", 0))
        return parsed, model_id, in_tok, out_tok, cls.compute_microcents(in_tok, out_tok)
