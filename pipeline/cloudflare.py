"""Embeddings through Cloudflare Workers AI.

The account id and API token come from CF_ACCOUNT_ID and CF_API_TOKEN, in the
environment or in `.env`. The token needs the "Workers AI: Read" permission.
"""

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

API = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
ENV_FILE = Path(__file__).parent.parent / ".env"
# Workers AI versions of the indexed models; bge-m3's match OpenRouter's vectors.
MODELS = {"baai/bge-m3": "@cf/baai/bge-m3"}


def _env(name):
    if os.environ.get(name):
        return os.environ[name]
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip().strip("\"'")
    raise RuntimeError(f"{name} not set")


def api_key():
    """The (account id, token) pair `embed` takes."""
    return _env("CF_ACCOUNT_ID"), _env("CF_API_TOKEN")


class ContextTooLong(Exception):
    pass


def _run(url, token, texts, tries):
    req = urllib.request.Request(
        url, data=json.dumps({"text": texts}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "hiwar-search/0.1"},
    )
    for attempt in range(tries):
        try:
            r = json.load(urllib.request.urlopen(req, timeout=120))
            break
        except urllib.error.HTTPError as err:
            body = err.read()
            if b"Max context reached" in body:
                raise ContextTooLong from err
            if err.code not in (408, 429, 500, 502, 503, 504) or attempt == tries - 1:
                raise RuntimeError(f"{err.code}: {body[:300]!r}") from err
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(min(2 ** attempt, 60))  # up to ~5 min in total, for rate limits
    data = (r.get("result") or {}).get("data")
    if not r.get("success") or not data or len(data) != len(texts):
        raise RuntimeError(f"no embeddings in reply: {json.dumps(r)[:300]}")
    return data


def _run_split(url, token, texts, tries):
    """Halves the batch until each request fits the model's context."""
    try:
        return _run(url, token, texts, tries)
    except ContextTooLong:
        if len(texts) == 1:
            raise RuntimeError("a single text is longer than the model's context") from None
        mid = len(texts) // 2
        return _run_split(url, token, texts[:mid], tries) + _run_split(url, token, texts[mid:], tries)


def embed(model, texts, key, tries=10):
    """Unit-length float32 vectors for `texts`, in order.

    A request may hold at most 60,000 tokens, counting every text as long as
    the longest, so texts are sent sorted by length and batches that don't fit
    are split.
    """
    if model not in MODELS:
        raise RuntimeError(f"no Workers AI version of {model}")
    account, token = key
    url = API.format(account=account, model=MODELS[model])
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    data = _run_split(url, token, [texts[i] for i in order], tries)
    vectors = np.empty((len(texts), len(data[0])), dtype=np.float32)
    vectors[order] = data
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
