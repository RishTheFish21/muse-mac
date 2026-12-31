# SPDX-License-Identifier: Apache-2.0
import time
import http.client
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def ensure(test, message):
    if not test:
        raise ValueError(message)


CHUNK = 33554432
BUFSIZE = 1048576

def trusted(url):
    x = urlsplit(url)
    return (
        x.scheme == "https"
        and not x.username
        and not x.password
        and x.port in (None, 443)
        and x.hostname
        and any(
            x.hostname == h or x.hostname.endswith("." + h)
            for h in ("huggingface.co", "hf.co")
        )
    )


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ensure(trusted(newurl), "Refusing unexpected download host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_range(entry, start, n, stop, *, opener=None):
    ensure(
        0 <= start <= entry["bytes"] - n and 0 < n <= CHUNK, "Invalid transfer range"
    )
    last = start + n - 1
    url = (
        "https://huggingface.co/"
        + entry["repo"]
        + "/resolve/"
        + entry["revision"]
        + "/"
        + quote(entry["path"], safe="")
    )
    headers = {
        "Range": f"bytes={start}-{last}",
        "Accept-Encoding": "identity",
        "User-Agent": "ModelLab-Muse/0.1",
    }
    request = Request(url, headers=headers)
    stop()
    if opener is None:
        opener = build_opener(Redirect()).open
    with opener(request, timeout=35) as r:
        ensure(
            trusted(r.geturl())
            and r.status == 206
            and r.headers.get("Content-Range")
            == f"bytes {start}-{last}/{entry['bytes']}"
            and r.headers.get("Content-Encoding", "identity") == "identity"
            and r.headers.get("Content-Length", str(n)) == str(n),
            "Unexpected download response. Refusing to read it",
        )
        out = bytearray()
        while len(out) < n:
            stop()
            chunk = r.read(min(n - len(out), BUFSIZE))
            ensure(0 < len(chunk) <= n - len(out), "Short or overlong download")
            out.extend(chunk)
        ensure(not r.read(1), "Trailing data")
        return out


def obtain(entry, start, n, stop, *, reader=read_range, sleep=time.sleep):
    for i in range(4):
        stop()
        try:
            data = reader(entry, start, n, stop)
            ensure(len(data) == n, "Short range")
            return data
        except HTTPError as exc:
            exc.close()
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError(
                    f"Range request refused with status {exc.code}"
                ) from None
        except (URLError, TimeoutError, ConnectionError, http.client.IncompleteRead):
            pass
        if i < 3:
            for _ in range(2 << (i * 2)):
                stop()
                sleep(1)
    raise RuntimeError("Transfer interrupted. Verified ranges are resumable") from None
