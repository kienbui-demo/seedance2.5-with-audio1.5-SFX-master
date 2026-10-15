"""Small provider adapters. Paid POSTs are deliberately never blindly retried."""
import json
import re
import socket
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from .config import UserError


class APIError(UserError):
    def __init__(self, message: str, uncertain: bool = False, details=None):
        super().__init__(message)
        self.uncertain = uncertain
        self.details = details or {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def public_url(value: str) -> str:
    p = urlparse(value)
    if p.scheme not in ("http", "https") or not p.netloc or p.username or p.password:
        raise UserError("Expected an HTTP(S) media URL without embedded credentials.")
    return value


def json_request(base: str, path: str, key: str, timeout: float, payload=None):
    public_url(base)
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    method = "GET" if body is None else "POST"
    req = Request(base + path, data=body, method=method,
                  headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    opener = build_opener(NoRedirect())
    for attempt in range(3 if method == "GET" else 1):
        try:
            with opener.open(req, timeout=timeout) as response:
                result = json.load(response)
            if not isinstance(result, dict):
                raise APIError("Provider returned a non-object response.", method == "POST")
            if result.get("error"):
                raise APIError("Provider returned an error object; inspect the provider console.")
            return result
        except HTTPError as exc:
            code = exc.code
            retry_after = exc.headers.get("Retry-After", 2 ** attempt)
            details = {"http_status": code}
            try:
                error_body = json.loads(exc.read(65536))
                error = error_body.get("error", error_body)
                if isinstance(error, dict):
                    for field in ("code", "message", "request_id", "param", "type"):
                        if field in error and isinstance(error[field], (str, int)):
                            value = str(error[field]).replace(key, "[redacted]") if key else str(error[field])
                            details[field] = re.sub(r"https?://\S+", "[URL]", value)[:4000]
            except (ValueError, OSError, AttributeError):
                pass
            exc.close()
            if method == "GET" and code in (429, 500, 502, 503, 504) and attempt < 2:
                try:
                    delay = min(30, max(0, float(retry_after)))
                except ValueError:
                    delay = 2 ** attempt
                time.sleep(delay)
                continue
            # Do not include provider body: it can echo credentials or signed URLs.
            raise APIError(f"Provider HTTP {code}; inspect provider logs.",
                           method == "POST" and (code >= 500 or 300 <= code < 400), details) from None
        except (URLError, TimeoutError, socket.timeout, OSError) as exc:
            if method == "GET" and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise APIError("Provider connection failed or timed out.", method == "POST") from None
        except (ValueError, UnicodeError):
            raise APIError("Provider returned invalid JSON.", method == "POST") from None


def download(url: str, path: Path, limit: int = 1024 * 1024 * 1024):
    public_url(url)
    temporary = path.with_suffix(path.suffix + ".part")
    try:
        with urlopen(Request(url), timeout=120) as response, temporary.open("wb") as output:
            size = 0
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise UserError("Downloaded media exceeds the configured size limit.")
                output.write(chunk)
        if size == 0:
            raise UserError("Provider returned an empty media file.")
        temporary.replace(path)
    except HTTPError as exc:
        exc.close()
        raise UserError("Media download failed. The signed URL may have expired.") from None
    except (URLError, TimeoutError, OSError):
        # Some provider artifact hosts resolve to one unreachable address while
        # another address serves the same signed URL. Keep the URL out of logs.
        host = urlparse(url).hostname
        try:
            addresses = sorted({row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
        except OSError:
            addresses = []
        for address in addresses:
            temporary.unlink(missing_ok=True)
            try:
                result = subprocess.run(['curl','--fail','--silent','--location','--connect-timeout','8',
                                         '--max-time','120','--max-filesize',str(limit),
                                         '--resolve',f'{host}:443:{address}','--output',str(temporary),url],
                                        capture_output=True,timeout=125)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if result.returncode == 0 and temporary.exists() and 0 < temporary.stat().st_size <= limit:
                temporary.replace(path)
                return
        raise UserError("Media download failed. The signed URL may have expired.") from None
    finally:
        temporary.unlink(missing_ok=True)


def audio_items(response: dict) -> list[dict]:
    content = response.get("content", {})
    items = content.get("audios") if isinstance(content, dict) else None
    if not isinstance(items, list) or not items:
        raise UserError("Unsupported Audio 1.5 response: expected content.audios[]. Inspect saved response.")
    if any(not isinstance(x, dict) or not isinstance(x.get("url"), str) for x in items):
        raise UserError("Invalid Audio 1.5 audio item.")
    for item in items:
        public_url(item["url"])
    return items
