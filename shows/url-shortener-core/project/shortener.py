"""In-memory URL shortener (first pass)."""

import hashlib


def _validate_url(url):
    if not isinstance(url, str) or not url:
        raise ValueError("url must be a non-empty string")
    if any(char.isspace() for char in url):
        raise ValueError("url must not contain whitespace")
    for scheme in ("http://", "https://"):
        if url.startswith(scheme):
            host = url[len(scheme):].split("/", 1)[0]
            host = host.split("?", 1)[0].split("#", 1)[0]
            if host:
                return
            break
    raise ValueError(
        "url must start with http:// or https:// and have a host")


class URLShortener:
    """Shorten URLs to short codes and resolve them back."""

    def __init__(self):
        self._by_code = {}
        self._by_url = {}
        self._counter = 0

    def shorten(self, url):
        _validate_url(url)
        if url in self._by_url:
            return self._by_url[url]
        self._counter += 1
        code = hashlib.sha256(
            ("%s#%d" % (url, self._counter)).encode("utf-8")
        ).hexdigest()[:8]
        while code in self._by_code:
            self._counter += 1
            code = hashlib.sha256(
                ("%s#%d" % (url, self._counter)).encode("utf-8")
            ).hexdigest()[:8]
        self._by_code[code] = url
        self._by_url[url] = code
        return code

    def resolve(self, code):
        try:
            return self._by_code.get(code)
        except TypeError:
            return None

    def count(self):
        return len(self._by_code)
