from __future__ import annotations

import hashlib
from http.client import RemoteDisconnected
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class HttpClient:
    """Small cached JSON HTTP client for API-style GET requests."""

    def __init__(
        self,
        cache_dir: Path,
        min_interval: float = 0.25,
        timeout: float = 30.0,
        retries: int = 3,
        user_agent: str = "bio-spider/0.1 (+https://github.com/local/bio_spider)",
    ) -> None:
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.user_agent = user_agent
        self._last_request_at = 0.0
        self._rate_limit_lock = threading.Lock()
        self._cache_locks: dict[str, threading.Lock] = {}
        self._cache_locks_lock = threading.Lock()

    def get_json(self, url: str, params: Mapping[str, Any]) -> Any:
        full_url = self._build_url(url, params)
        cache_path = self._cache_path("json", full_url, ".json")
        with self._cache_lock(cache_path):
            if cache_path.exists():
                with cache_path.open("r", encoding="utf-8") as handle:
                    return json.load(handle)

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            data = self._request_json(full_url)
            temp_path = cache_path.with_suffix(cache_path.suffix + f".tmp-{threading.get_ident()}")
            with temp_path.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, sort_keys=True)
            os.replace(temp_path, cache_path)
            return data

    def get_text(self, url: str, params: Mapping[str, Any] | None = None) -> str:
        full_url = self._build_url(url, params or {})
        cache_path = self._cache_path("text", full_url, ".txt")
        with self._cache_lock(cache_path):
            if cache_path.exists():
                return cache_path.read_text(encoding="utf-8")

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            text = self._request_text(full_url)
            temp_path = cache_path.with_suffix(cache_path.suffix + f".tmp-{threading.get_ident()}")
            temp_path.write_text(text, encoding="utf-8")
            os.replace(temp_path, cache_path)
            return text

    def _build_url(self, url: str, params: Mapping[str, Any]) -> str:
        query = urlencode(params, doseq=True)
        return f"{url}?{query}" if query else url

    def _cache_path(self, namespace: str, full_url: str, suffix: str) -> Path:
        digest = hashlib.sha256(f"{namespace}\n{full_url}".encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}{suffix}"

    def _cache_lock(self, cache_path: Path) -> threading.Lock:
        key = str(cache_path)
        with self._cache_locks_lock:
            lock = self._cache_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._cache_locks[key] = lock
            return lock

    def _request_json(self, full_url: str) -> Any:
        raw = self._request(full_url, accept="application/json")
        return json.loads(raw)

    def _request_text(self, full_url: str) -> str:
        return self._request(full_url, accept="text/html, text/plain;q=0.9, */*;q=0.5")

    def _request(self, full_url: str, accept: str) -> str:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            self._respect_rate_limit()
            request = Request(
                full_url,
                headers={
                    "Accept": accept,
                    "User-Agent": self.user_agent,
                },
            )
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    raw_bytes = response.read()
                    charset = response.headers.get_content_charset() or "utf-8"
                return raw_bytes.decode(charset, errors="replace")
            except HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504}:
                    raise
            except (URLError, TimeoutError, UnicodeDecodeError, RemoteDisconnected) as exc:
                last_error = exc
            time.sleep(2**attempt)

        if last_error is not None:
            raise last_error
        raise RuntimeError(f"failed to fetch {full_url}")

    def _respect_rate_limit(self) -> None:
        with self._rate_limit_lock:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last_request_at = time.monotonic()
