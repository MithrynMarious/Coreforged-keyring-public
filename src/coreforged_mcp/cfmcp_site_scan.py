"""What a buyer's site shows of its Google tag, and the read of GA4 Realtime, for every channel.

The scan lives in the gateway, so every channel has it. That includes an installed product copy loaded on its own at
the buyer's terminal, which can't import its own files. A product passes its own door to the KeyRing as
`creds`, which PageSpeed's lab run and Realtime need. With no door, the scan reads the HTML alone, and Realtime is no
answer. The scan never touches the KeyRing itself: the door adds the key, and nothing here sees, logs or returns it.

The scan reads two things: the site's HTML, and the requests PageSpeed's lab run makes. Its URL comes only from the buyer's
own answer, never from an AI argument.

A read fails the gate only on a failure it positively sees, and passes it only on proof that's the buyer's own.
Anything less is "unknown", and the buyer is asked. The scan's result is one of:
- "tag_fires": a GA4 hit (/g/collect) for the buyer's own recorded measurement ID fires in the lab run. A tag hidden
  from the buyer's own browser, by an ad blocker or by consent denied by default, still fires there. With no ID
  recorded, or with a hit for anyone else's ID, the scan never passes;
- "ua_id": the site still runs Universal Analytics (a UA- hit, analytics.js or ga.js, or a UA- snippet with no
  container beside it), and no G- ID shows anywhere;
- "unpublished_container": Tag Manager's gtm.js answers the container's own 404, as it does for one never published;
- "preview_only": an environment's snippet (gtm_auth and gtm_preview) loads while no GA4 hit fires, or, with the
  buyer's ID on record, that ID is missing from the page, the lab run's requests and every container the page loads;
- "unknown": anything else. A tag that waits for consent, or fires on a trigger other than page view, sends no hit in
  the lab run, and a missing hit is never a failure. A debug marker (gtm_debug) or Tag Assistant alone is no proof
  either.

With no lab run, the scan reads the HTML alone. It sees a tag's snippet, not whether the tag fires, so it catches a UA-
snippet but can't tell an unpublished container or a preview-only tag from a working one.

Every fetch and every KeyRing call has a deadline, and none of them raises: a slow, broken or odd answer is no answer.
The scan refuses localhost and literal loopback, private, link-local and reserved addresses, at every hop.
It reads the page in one pass, whatever the page holds, so a hostile page can't stall the gateway.
"""
from __future__ import annotations

import contextvars
import http.client
import ipaddress
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

FETCH_TIMEOUT_S = 8.0  # each socket read
FETCH_DEADLINE_S = 8.0  # the whole page, however slowly it drips
PAGESPEED_DEADLINE_S = 30.0  # PageSpeed's lab run, through the KeyRing
REALTIME_DEADLINE_S = 5.0  # GA4 Realtime, through the KeyRing
REPORT_DEADLINE_S = 8.0  # one GA4 report, through the KeyRing
_MAX_HTML_BYTES = 2_000_000
_UA_ID = re.compile(r"\bUA-\d{4,12}-\d{1,4}\b")
_G_ID = re.compile(r"\bG-[A-Z0-9]{4,14}\b")
_GTM_ID = re.compile(r"\bGTM-[A-Z0-9]{4,12}\b")
_UA_LIBRARY = re.compile(r"google-analytics\.com/(?:analytics|ga)\.js", re.I)
_UA_HIT = re.compile(r"google-analytics\.com/(?:r/|j/)?collect\?[^\s\"']{0,2048}\btid=UA-", re.I)
_GTM_JS = re.compile(r"googletagmanager\.com/gtm\.js\?[^\s\"']*\bid=GTM-", re.I)
_ENVIRONMENT = re.compile(r"[?&](?:gtm_auth|gtm_preview)=", re.I)  # an environment's snippet, not the live one
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")  # keeps every position
_TAG_ENDS = (("<script", "</script"), ("<noscript", "</noscript"), ("<iframe", ">"))  # where a snippet can live
_ADDRESS = "googletagmanager.com/"
_JS_TYPES = frozenset({"", "text/javascript", "application/javascript", "module", "text/ecmascript",
                       "application/ecmascript", "application/x-javascript", "text/jscript"})  # what a browser runs
_ATTR = re.compile(r"""(?<![-\w])(src|type)\s{0,8}=\s{0,8}(?:"([^"]{0,2048})"|'([^']{0,2048})'|([^\s"'>]{1,2048}))""", re.I)
_QUERY_STOP = re.compile(r"[\s\"'<>]")
_SNIPPET_CALL = re.compile(  # the canonical snippet's call, every run bounded so that it can't backtrack far
    r"\(\s{0,16}window\s{0,16},\s{0,16}document\s{0,16},\s{0,16}['\"]script['\"]\s{0,16},\s{0,16}['\"][\w$]{1,64}['\"]"
    r"\s{0,16},\s{0,16}['\"](GTM-[A-Z0-9]{4,12})['\"]\s{0,16}\)")
HTML_ONLY_NOTE = ("With no PageSpeed key, the scan read the page's HTML alone, and the live containers it names. It sees "
                  "a tag's snippet and a container never published, not whether the tag fires. Until the buyer's "
                  "GA4 measurement ID is on record, it can't tell a preview-only tag from a working one.")


class Page(str):
    """A fetched page's text, with the HTTP status it came with, and the address it ended up at after any redirects (None where the fetch can't say)."""
    status: int | None = None
    url: str | None = None


def page_of(text: str, status: int | None, url: str | None = None) -> Page:
    page = Page(text)
    page.status = status
    page.url = url
    return page


def _private_host(host: str) -> bool:
    """Whether the host is localhost, or a literal loopback, private, link-local, reserved or unspecified address, in
    any form the resolver takes, such as 2130706433 for 127.0.0.1."""
    host = (host or "").strip("[]").rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            address = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError):
            return False  # a name, not an address
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not address.is_global or address.is_multicast


def safe_url(url) -> str | None:
    """The URL if the scan may fetch it: http or https, with a public host, and no user name or password in it."""
    if not isinstance(url, str) or not url.strip() or any(ch.isspace() for ch in url.strip()):
        return None
    url = url.strip()
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018  (a bad port raises)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc or _private_host(host):
        return None
    return url


def _refuse_private_peer(sock) -> None:
    """Refuses a connection whose peer is a private address, whatever name led there, a name that resolves to one
    or one rebound after the check included. The request is never sent."""
    try:
        peer = sock.getpeername()[0]
    except (OSError, AttributeError, IndexError, TypeError):
        peer = None
    if peer is None or _private_host(str(peer).split("%")[0]):
        try:
            sock.close()
        except Exception:  # closing is best effort; the refusal below is what counts
            pass
        raise OSError("the site scan fetches public addresses only")


def _public_connection(address, *args, **kwargs):
    """socket.create_connection, refusing a private peer before a byte goes out, not even a TLS hello."""
    sock = socket.create_connection(address, *args, **kwargs)
    _refuse_private_peer(sock)
    return sock


class _PublicHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _public_connection


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _public_connection  # the peer is checked before the TLS wrap


class _PublicHTTPHandler(urllib.request.HTTPHandler):
    """Connects only to a public address, at every hop."""

    def http_open(self, req):
        return self.do_open(_PublicHTTPConnection, req)


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    """Connects only to a public address, at every hop."""

    def https_open(self, req):
        return self.do_open(_PublicHTTPSConnection, req, context=self._context)


class _WebRedirectsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to a public http or https address, and never from https down to http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url).scheme, urllib.parse.urlsplit(newurl).scheme
        if new not in ("http", "https") or (old == "https" and new == "http") or safe_url(newurl) is None:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_html(url: str, deadline: float | None = None) -> Page | None:
    """The page's text with its HTTP status, or None when it can't all be fetched by the deadline, however slowly it
    drips. An HTTP error, such as a container's own 404, comes back as empty text with its status."""
    ends = time.monotonic() + (FETCH_DEADLINE_S if deadline is None else deadline)
    opener = urllib.request.build_opener(_WebRedirectsOnly, _PublicHTTPHandler, _PublicHTTPSHandler)
    request = urllib.request.Request(url, headers={"User-Agent": "CoreForged-DAM-site-scan"})
    try:
        with opener.open(request, timeout=FETCH_TIMEOUT_S) as reply:
            status = getattr(reply, "status", None)
            read = reply.read1 if hasattr(reply, "read1") else reply.read
            chunks, size = [], 0
            while size < _MAX_HTML_BYTES:
                if time.monotonic() > ends:
                    return None
                chunk = read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            final = getattr(reply, "url", None)  # where the fetch ended up, after any redirects: the attribute first, since geturl is deprecated
            if not isinstance(final, str) and hasattr(reply, "geturl"):
                final = reply.geturl()
            return page_of(b"".join(chunks)[:_MAX_HTML_BYTES].decode("utf-8", errors="replace"), status, final if isinstance(final, str) else None)
    except urllib.error.HTTPError as error:  # the server answered with an error, such as a container's own 404
        return page_of("", error.code)
    except Exception:  # an unreachable, refused or redirected-away page: the scan reads nothing from it
        return None


def _within(seconds: float, call, *args, **kwargs):
    """The call's answer, or None when it raises or isn't back by the deadline, so a KeyRing call never stalls or
    breaks the scan. It runs in a daemon thread, so a call that never returns can't hold the process open.

    The thread runs in a copy of the caller's context, as asyncio.to_thread does. A bare thread starts with an empty one,
    where the KeyRing serves no principal (cfmcp_principal), so a gate's read made through here would be refused while
    the same request in the tool's own call goes through. The copy carries what the call already runs as, and sets
    nothing."""
    box: dict = {}
    context = contextvars.copy_context()

    def run():
        try:
            box["answer"] = context.run(call, *args, **kwargs)
        except Exception:  # not yet; the KeyRing's error carries no key, and none is kept here
            pass

    worker = threading.Thread(target=run, name="site-scan", daemon=True)
    worker.start()
    worker.join(seconds)
    return box.get("answer")


def pagespeed_requests(url: str, creds=None, deadline: float | None = None) -> list[dict] | None:
    """The requests PageSpeed's lab run made, as {url, status}, through the product's KeyRing door, or None with no
    door, no key, no answer or an odd one. The address goes to Google without its query or fragment, so a pasted
    preview token never leaves."""
    if creds is None:
        return None
    parts = urllib.parse.urlsplit(url)
    page = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    reply = _within(PAGESPEED_DEADLINE_S if deadline is None else deadline, creds.request, creds.SERVICE_PAGESPEED,
                    "GET", "pagespeedonline/v5/runPagespeed",
                    params={"url": page, "strategy": "desktop", "category": ["performance"]},
                    purpose="dam_tag_gate_scan")
    try:
        if not reply.get("ok"):
            return None
        audits = reply["data"].get("lighthouseResult", {}).get("audits", {})
        items = audits.get("network-requests", {}).get("details", {}).get("items", [])
        if not isinstance(items, list):
            return None
        return [{"url": str(item.get("url", "")), "status": item.get("statusCode")} for item in items
                if isinstance(item, dict)]
    except (AttributeError, KeyError, TypeError):  # an odd reply from Google is no answer
        return None


def _hit_ids(urls) -> set[str]:
    """The measurement IDs that the lab run's GA4 hits (/g/collect) carry, by their tid."""
    ids = set()
    for url in urls:
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            continue
        if parts.path.endswith("/g/collect"):
            for tid in urllib.parse.parse_qs(parts.query).get("tid", []):
                tid = tid.strip().upper()
                if _G_ID.fullmatch(tid):
                    ids.add(tid)
    return ids


class Found(dict):
    """A scan's result, with the container it's about kept beside it rather than in it."""
    container: str | None = None


def _found(result: str, by: str = "pagespeed", cannot_see: str | None = None, detail: str | None = None,
           container: str | None = None) -> Found:
    found = Found(result=result, by=by, cannot_see=cannot_see)
    if detail:
        found["detail"] = detail
    found.container = container
    return found


def _google_container(cid: str) -> str:
    """Google's own address for a container: never a host that a page or a third party names."""
    return f"https://www.googletagmanager.com/gtm.js?id={cid}"


def _site_base(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _container_request(request_url: str, base: str) -> tuple[str, bool] | None:
    """(the container's ID, whether Google served it) for a lab request that loads a Tag Manager container: Google's
    own, or one from the site's own domain under server-side tagging. A request that only names the path elsewhere,
    in its query or on another host, is never a container."""
    try:
        parts = urllib.parse.urlsplit(request_url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    google = host in ("googletagmanager.com", "www.googletagmanager.com")
    if parts.path != "/gtm.js" or not (google or (base and (host == base or host.endswith("." + base)))):
        return None
    ids = [cid for cid in urllib.parse.parse_qs(parts.query).get("id", []) if _GTM_ID.fullmatch(cid)]
    return (ids[0], google) if ids else None


def _seen(mine: str, texts) -> bool:
    """Whether the buyer's ID shows in any of these: the page, or the lab run's requests."""
    return bool(mine) and any(re.search(rf"\b{re.escape(mine)}\b", text, re.I) for text in texts)


def _strip_comments(html: str) -> str:
    """The page without its HTML comments, in one pass. An unterminated comment drops the rest of the page, as a
    browser does, and a "<!--" inside script or style text starts no comment."""
    low = html.translate(_ASCII_LOWER)
    closes = {"<!--": "-->", "<script": "</script", "<style": "</style"}
    nexts = {start: low.find(start) for start in closes}
    parts, at = [], 0
    while found := [(pos, start) for start, pos in nexts.items() if pos >= 0]:
        pos, start = min(found)
        end = low.find(closes[start], pos + len(start))
        kept = at
        if start == "<!--":
            parts.append(html[at:pos])
            if end < 0:
                return "".join(parts)
            at = end + 3
        else:  # script or style text is kept whole, whatever it holds
            at = len(low) if end < 0 else end
            parts.append(html[kept:at])
        for key, value in nexts.items():
            if 0 <= value < at:
                nexts[key] = low.find(key, at)
    parts.append(html[at:])
    return "".join(parts)


def _attrs(open_tag: str) -> dict:
    """A tag's src and type attributes, from its opening text, with every run bounded."""
    found = {}
    for match in _ATTR.finditer(open_tag):
        found.setdefault(match.group(1).lower(), match.group(2) or match.group(3) or match.group(4) or "")
    return found


def _tag_parts(html: str) -> list[tuple[str, dict, str]]:
    """(name, attributes, body) for the page's script and noscript elements and its iframe tags, the only places a
    Tag Manager snippet lives. One pass, with each tag's next place found only once."""
    low = html.translate(_ASCII_LOWER)
    ends = dict(_TAG_ENDS)
    nexts = {start: low.find(start) for start in ends}
    parts, at = [], 0
    while found := [(pos, start) for start, pos in nexts.items() if pos >= 0]:
        pos, start = min(found)
        opened = low.find(">", pos)
        opened = len(low) if opened < 0 else opened + 1
        if start == "<iframe":
            at, body = opened, ""
        else:
            close = low.find(ends[start], opened)
            at = len(low) if close < 0 else close + len(ends[start])
            body = html[opened:len(html) if close < 0 else close]
        parts.append((start[1:], _attrs(html[pos:opened]), body))
        for key, value in nexts.items():
            if 0 <= value < at:
                nexts[key] = low.find(key, at)
    return parts


def _address_ids(text: str) -> set[str]:
    """Container IDs from Tag Manager's gtm.js and ns.html addresses, in one pass with no backtracking."""
    ids, at = set(), 0
    while (start := text.find(_ADDRESS, at)) >= 0:
        at = start + len(_ADDRESS)
        for path in ("gtm.js?", "ns.html?"):
            if text.startswith(path, at):
                query = at + len(path)
                stop = _QUERY_STOP.search(text, query, query + 2048)
                at = stop.start() if stop else min(len(text), query + 2048)
                for cid in urllib.parse.parse_qs(text[query:at]).get("id", []):
                    if _GTM_ID.fullmatch(cid):
                        ids.add(cid)
                break
    return ids


def _snippet_ids(html: str) -> list[str]:
    """The containers the page's own Tag Manager snippet names: a JavaScript script's src or its canonical call, an
    iframe's src, or the iframe inside a noscript. Script text that isn't code (JSON-LD, page data, templates), an
    address in a script's text, a comment or the page's text names nothing."""
    ids = set()
    for name, attrs, body in _tag_parts(html):
        if name == "script":
            if attrs.get("type", "").strip().lower() not in _JS_TYPES:
                continue
            ids |= _address_ids(attrs.get("src", ""))
            ids |= {match.group(1) for match in _SNIPPET_CALL.finditer(body)}
        elif name == "iframe":
            ids |= _address_ids(attrs.get("src", ""))
        else:  # a noscript: the iframe inside it
            for inner, inner_attrs, _inner_body in _tag_parts(body):
                if inner == "iframe":
                    ids |= _address_ids(inner_attrs.get("src", ""))
    return sorted(ids)


def _script_code(html: str) -> str:
    """The page's JavaScript, each script's src and code, where a tag really lives. A UA ID in the page's text names
    no tag."""
    return "\n".join(f"{attrs.get('src', '')}\n{body}" for name, attrs, body in _tag_parts(html)
                     if name == "script" and attrs.get("type", "").strip().lower() in _JS_TYPES)


def _live_containers(fetch, ids, mine: str, seen_elsewhere: bool, loaded=None) -> tuple[str, str] | None:
    """What the live containers say, each read from Google's own address (approved for preview-only, part a). A
    container's own 404 is ("unpublished_container", its ID). With the buyer's ID on record and missing from the page,
    the lab run's requests and every container, it's ("preview_only", their IDs). Anything else is None, and
    the ID being there is no pass on its own."""
    readable, holds_mine = True, False
    for cid in ids:
        body = fetch(_google_container(cid))
        status = getattr(body, "status", None)
        if status == 404:
            if loaded is None or cid in loaded:  # in the lab run, only a container it loaded
                return "unpublished_container", cid
            continue
        if not body or status not in (None, 200):
            readable = False
        elif _seen(mine, [body]):
            holds_mine = True
    if mine and ids and readable and not holds_mine and not seen_elsewhere:
        return "preview_only", "|".join(ids)
    return None


def scan(url, measurement_id: str | None = None, fetch=None, lab_run=None) -> dict | None:
    """What the site shows of its Google tag, as {"result", "by", "cannot_see"} (and "detail" for an environment's
    snippet), with the container it's about as `.container`, or None for a URL it won't fetch.

    measurement_id is the buyer's own recorded G- ID; with none, the scan can fail the gate but never pass it. fetch
    reads the page and its live containers (this module's fetch_html unless a product passes its own), and lab_run
    gives PageSpeed's requests through the product's KeyRing door (none here, so the HTML alone)."""
    url = safe_url(url)
    if url is None:
        return None
    fetch = fetch or fetch_html
    html = _strip_comments(fetch(url) or "")
    requests = lab_run(url) if lab_run is not None else None
    mine = (measurement_id or "").strip().upper()
    snippet_ids = _snippet_ids(html)
    code = _script_code(html)
    if requests is None:  # the HTML alone, and the live containers its snippet names
        ua = bool(_UA_ID.search(code) or _UA_LIBRARY.search(code))
        if ua and not _G_ID.search(html) and not _GTM_ID.search(html):  # any loader's GTM- ID exempts (1g)
            return _found("ua_id", "html", HTML_ONLY_NOTE)
        live = _live_containers(fetch, snippet_ids, mine, _seen(mine, [html]))
        if live:
            return _found(live[0], "html", HTML_ONLY_NOTE, container=live[1])
        return _found("unknown", "html", HTML_ONLY_NOTE)
    urls = [item["url"] for item in requests]
    hits = _hit_ids(urls)
    if mine and mine in hits:  # the buyer's own GA4 hit fires
        return _found("tag_fires")
    seen = "\n".join(urls + [html])
    ua_seen = any(_UA_HIT.search(u) or _UA_LIBRARY.search(u) for u in urls) or bool(_UA_ID.search(code))
    if ua_seen and not _GTM_ID.search(seen) and not _G_ID.search(seen):  # a container can hold a G- tag unseen
        return _found("ua_id")
    base = _site_base(url)
    containers = [(item, *loaded) for item in requests if (loaded := _container_request(item["url"], base))]
    for item, cid, google in containers:
        if google and item["status"] == 404:  # Google's 404 for the container: never published
            return _found("unpublished_container", container=cid)
    if not hits:  # an environment's snippet counts only while no GA4 hit fires
        for item, cid, _google in containers:
            if _ENVIRONMENT.search(item["url"]):
                return _found("preview_only", detail="environment", container=cid)
    # A debug marker or Tag Assistant alone is no proof the tag is unpublished: only the rule below can say so (1f).
    if mine:
        loaded = {cid for _item, cid, _google in containers}
        ids = sorted(loaded | set(snippet_ids))
        live = _live_containers(fetch, ids, mine, _seen(mine, urls + [html]), loaded=loaded)
        if live:
            return _found(live[0], container=live[1])
    return _found("unknown")  # a hit that never fires in the lab run is never a failure


# --- The dysfunction scan's HTML read -----------------------------------------------------------------------------
# PageSpeed's lab run is the dysfunction scan's first way. Google's shared quota can be used up for the whole day, so
# when PageSpeed can't answer, the scan reads the page's HTML and the containers its snippet names, and says plainly
# what that read can't see.
DYSFUNCTION_CANNOT_SEE = (
    "This is the HTML read, not the full scan. It reads the page's own code and the Tag Manager containers that code "
    "names. It can't see whether a tag fires, what a container adds once the page is running, whether visitors are "
    "asked for consent, or how slow or heavy the page's scripts are. A page with no findings here is not a clean "
    "bill of health: those checks need Google's PageSpeed run.")
_GTAG_JS = re.compile(r"googletagmanager\.com/gtag/js\?[^\s\"']{0,512}?\bid=(G-[A-Z0-9]{4,14})\b", re.I)
_GTAG_CONFIG = re.compile(r"gtag\(\s{0,16}['\"]config['\"]\s{0,16},\s{0,16}['\"](G-[A-Z0-9]{4,14})['\"]", re.I)
_CONTAINER_READS = 3  # containers read from Google per scan, so a page that names many can't stretch the scan


def _counted(items) -> dict:
    counts: dict = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return counts


def _finding(kind: str, severity: str, detail: str, sources=None) -> dict:
    """One finding, shaped like the PageSpeed way's: type, severity and detail, with the IDs or addresses behind it."""
    found = {"type": kind, "severity": severity, "detail": detail}
    if sources:
        found["sources"] = sorted({str(source)[:200] for source in sources})[:5]
    return found


def html_findings(url, fetch=None) -> dict | None:
    """What the page's own HTML shows of its analytics set-up, as findings shaped like the dysfunction scan's, for when
    PageSpeed's run can't answer. None for a URL the scan won't fetch. Otherwise {"read", "findings", "containers",
    "ga4_ids", "cannot_see"}, and with "read" False, a "why". It sees what the page's code and the Tag Manager
    containers it names say, never whether a tag fires, so each finding is a sign to check, and a page with none is
    not cleared. Like the rest of this module, it has deadlines and never raises."""
    url = safe_url(url)
    if url is None:
        return None
    fetch = fetch or fetch_html
    unread = {"read": False, "findings": [], "containers": [], "ga4_ids": [], "cannot_see": DYSFUNCTION_CANNOT_SEE}
    try:
        page = fetch(url)
        status = getattr(page, "status", None)
        if page is None:
            return {**unread, "why": "the page didn't answer in time, or can't be fetched from here"}
        if isinstance(status, int) and status >= 400:
            return {**unread, "why": f"the page answered with HTTP {status}"}
        if not str(page).strip():
            return {**unread, "why": "the page came back empty"}
        return _html_read(url, _strip_comments(str(page)), fetch)
    except Exception:  # a page that trips the read is no answer, never a break
        return {**unread, "why": "the page couldn't be read"}


def _html_read(url: str, html: str, fetch) -> dict:
    """The findings in a page's HTML, with each named container's own code read from Google's address."""
    https = urllib.parse.urlsplit(url).scheme == "https"
    code = _script_code(html)
    gtm, gtag, environments, insecure = [], [], [], []
    for name, attrs, body in _tag_parts(html):
        src = attrs.get("src", "").strip()
        if https and name in ("script", "iframe") and src[:7].lower() == "http://":
            insecure.append(src)
        if name != "script" or attrs.get("type", "").strip().lower() not in _JS_TYPES:
            continue
        loaded = sorted(_address_ids(src)) + [match.group(1) for match in _SNIPPET_CALL.finditer(body)]
        gtm += loaded
        gtag += [match.group(1).upper() for match in _GTAG_JS.finditer(src)]
        if loaded and _ENVIRONMENT.search(f"{src} {body}"):
            environments += loaded
    configured = [match.group(1).upper() for match in _GTAG_CONFIG.finditer(code)]
    containers = sorted(set(gtm))
    page_ids = sorted(set(gtag) | set(configured))
    ua = sorted(set(_UA_ID.findall(code)))
    legacy = bool(ua or _UA_LIBRARY.search(code))
    findings = []
    for cid, n in _counted(gtm).items():
        if n > 1:
            findings.append(_finding("duplicate_tag", "high", f"Tag Manager container {cid} is loaded {n} times on "
                                     f"this page, so every tag in it fires {n} times.", [cid]))
    for gid, n in _counted(gtag).items():
        if n > 1:
            findings.append(_finding("duplicate_tag", "high", f"gtag.js is loaded {n} times for {gid}, so its hits "
                                     f"are sent {n} times.", [gid]))
    for gid, n in _counted(configured).items():
        if n > 1:
            findings.append(_finding("duplicate_tag", "medium", f"gtag('config') runs {n} times for {gid} in the "
                                     "page's code. That sends each page view more than once unless one of them "
                                     "turns send_page_view off.", [gid]))
    unpublished, held = [], {}
    for cid in containers[:_CONTAINER_READS]:
        body = fetch(_google_container(cid))
        status = getattr(body, "status", None)
        if status == 404:
            unpublished.append(cid)
        elif body and status in (None, 200):
            held[cid] = set(_G_ID.findall(body))
    for cid in unpublished:
        findings.append(_finding("unpublished_container", "high", f"Tag Manager container {cid} answers 'not found' "
                                 "at Google, as one that was never published does, so none of its tags run.", [cid]))
    if environments:
        findings.append(_finding("preview_environment", "high", "The page loads a Tag Manager environment "
                                 "(gtm_auth or gtm_preview), which serves a version of the container other than the "
                                 "live one.", environments))
    for gid in page_ids:
        owners = sorted(cid for cid, ids in held.items() if gid in ids)
        if owners:
            findings.append(_finding("possible_double_count", "medium", f"{gid} is set up in the page's own code and "
                                     f"in container {', '.join(owners)}. If the container also sends GA4 hits for "
                                     "it, each visit is counted twice. Check the container's Google tags and keep "
                                     "one of the two.", [gid] + owners))
    if legacy:
        findings.append(_finding("legacy_universal_analytics", "high", "Universal Analytics code is still on the "
                                 "page. Universal Analytics no longer collects data, so it counts nothing.", ua))
    if len(containers) > 1:
        findings.append(_finding("multiple_containers", "low", f"{len(containers)} Tag Manager containers load on "
                                 "this page. That's fine when each is deliberate, and a common cause of tags firing "
                                 "twice when not.", containers))
    if insecure:
        findings.append(_finding("mixed_content", "high", f"{len(insecure)} script or frame on this https page "
                                 "loads over plain http. Browsers block it, so whatever it carries never runs.",
                                 insecure))
    if not (containers or page_ids or legacy):
        findings.append(_finding("no_google_tag_in_html", "medium", "No Google tag (gtag.js or Tag Manager) appears "
                                 "in the page's HTML. Either none is installed, or something that runs after the "
                                 "page loads adds it, which an HTML read can't see."))
    return {"read": True, "findings": findings, "containers": containers, "ga4_ids": page_ids,
            "cannot_see": DYSFUNCTION_CANNOT_SEE}


def realtime_users(property_id, creds=None, deadline: float | None = None) -> int | None:
    """GA4 Realtime's active users for the buyer's numeric property ID, through the product's KeyRing door, or None
    with no door, no property, no answer by the deadline, or an odd one."""
    return _realtime_count(property_id, creds, deadline, "activeUsers", "dam_tag_gate_realtime")


def key_events(property_id, creds=None, deadline: float | None = None, minutes: int | None = None) -> int | None:
    """GA4 Realtime's key events for the buyer's property, by the same allowlisted call, or None as above."""
    return _realtime_count(property_id, creds, deadline, "keyEvents", "dam_conversion_gate", minutes=minutes)


# The commerce gate's three reads below (add_to_cart, begin_checkout, purchase) send the filter they were merged with, with no case flag: a merged HumanGate test
# (test_hg_s07_r6b_the_commerce_gate) pins it. Their count is exact all the same, since _realtime_count checks each row's name and a row under another spelling never counts.
def add_to_carts(property_id, creds=None, deadline: float | None = None, minutes: int | None = None) -> int | None:
    """GA4 Realtime's add_to_cart events for the buyer's property, by the same allowlisted runRealtimeReport call as
    key_events, or None as it gives None."""
    return _realtime_count(property_id, creds, deadline, "eventCount", "dam_cart_adds", event="add_to_cart", minutes=minutes, case_sensitive=False)


def begin_checkouts(property_id, creds=None, deadline: float | None = None, minutes: int | None = None) -> int | None:
    """GA4 Realtime's begin_checkout events for the buyer's property, by the same allowlisted runRealtimeReport call as
    add_to_carts, or None as it gives None. A checkout hosted elsewhere begins when the visitor clicks Buy (step 17B)."""
    return _realtime_count(property_id, creds, deadline, "eventCount", "dam_begin_checkouts", event="begin_checkout",
                           minutes=minutes, case_sensitive=False)


def purchases(property_id, creds=None, deadline: float | None = None, minutes: int | None = None) -> int | None:
    """GA4 Realtime's purchase events for the buyer's property, by the same allowlisted call, or None as it gives None."""
    return _realtime_count(property_id, creds, deadline, "eventCount", "dam_purchases", event="purchase", minutes=minutes, case_sensitive=False)


# A gate's read with every read cold ends at 43.5 s of the gate's 45 (the page, the read beyond it, the sign and the three event counts). A fourth count takes only what is left of that,
# so a click read that is not answered in time is no answer, and the refusal leaves its advice unsaid.
CLICK_DEADLINE_S = 1.0


def clicks(property_id, creds=None, deadline: float | None = None, minutes: int | None = None) -> int | None:
    """GA4 Realtime's click events for the buyer's property (the outbound clicks Google's own measurement sends when a visitor follows a link off the site), by the same allowlisted call,
    or None as it gives None. Where no begin_checkout came, a click says the visitor left the site by a link, and that the site's own Buy button may not have sent it (step 17B)."""
    return _realtime_count(property_id, creds, CLICK_DEADLINE_S if deadline is None else deadline, "eventCount", "dam_clicks", event="click", minutes=minutes, case_sensitive=False)


def _realtime_count(property_id, creds, deadline, metric: str, purpose: str, event: str | None = None,
                    minutes: int | None = None, case_sensitive: bool = True) -> int | None:
    """One Realtime metric's total through the product's KeyRing door, or None with no door, no property, no answer by
    the deadline, or an odd one. With ``event``, only the rows named exactly that count: GA4's event names are case-sensitive, so each row's name is checked here, and
    the filter is told so too unless ``case_sensitive`` is false, which only the commerce gate's reads say (their filter keeps the shape it was merged with, and this check
    alone keeps their count exact whatever GA4's case default is). The KeyRing alone touches the key."""
    if creds is None or not property_id:
        return None
    try:
        prop = creds.validate_property_id(str(property_id))
    except Exception:
        return None
    reply = _within(REALTIME_DEADLINE_S if deadline is None else deadline, creds.request, creds.SERVICE_GA4, "POST",
                    f"v1beta/properties/{prop}:runRealtimeReport", body=_realtime_body(metric, event, minutes, case_sensitive),
                    purpose=purpose)
    if not isinstance(reply, dict) or not reply.get("ok") or not isinstance(reply.get("data"), dict):
        return None
    rows = reply["data"].get("rows", [])  # GA4 leaves rows out when no one is there
    if not isinstance(rows, list):
        return None
    total = 0
    for row in rows:
        values = row.get("metricValues") if isinstance(row, dict) else None
        if not isinstance(values, list):
            return None
        if event and _row_event(row, event) != event:
            continue  # another spelling (lead_form for Lead_Form) is another event, whatever GA4's filter let through
        for value in values:
            try:
                total += int(value["value"])
            except (KeyError, TypeError, ValueError):
                return None
    return total


def _row_event(row: dict, asked: str) -> str:
    """The event name a Realtime row carries. A row with no name is read as the one asked for: GA4 names every row when the event dimension is asked for, so only a
    stand-in sends one, and it counts as it did."""
    try:
        return row["dimensionValues"][0]["value"]
    except (KeyError, IndexError, TypeError):
        return asked


# The keys DAM's own code reads from a real GA4 report: rows and rowCount (ingest's pulls and its stored-address scan, and the KeyRing's GA4
# adapter, which takes a reply with either one for a report), and the two headers (that adapter's report parser and DAM's report tool). A body
# passes step 10 only if it is an object with at least one of them, each of its own kind. A proxy's empty object, or its JSON error object,
# has none. GA4 leaves rows out when no one is there, so any one of the four will do.
_REPORT_LISTS = ("rows", "dimensionHeaders", "metricHeaders")


def _is_report(data) -> bool:
    """Whether a reply's body is shaped like a GA4 report: an object with at least one of rows, rowCount and the two headers, the rows
    and the headers being lists and rowCount a count."""
    if not isinstance(data, dict):
        return False
    seen = [key for key in (*_REPORT_LISTS, "rowCount") if key in data]
    return bool(seen) and all(
        isinstance(data[key], list) if key in _REPORT_LISTS else isinstance(data[key], int) and not isinstance(data[key], bool)
        for key in seen)


def property_access(property_id, creds=None, deadline: float | None = None) -> bool | None:
    """Whether the product's KeyRing key reaches the buyer's GA4 property, by the allowlisted runRealtimeReport call
    on it: True on Google's 200, False on its 403 or 404, and None with no door, no property, no answer by the
    deadline, or any other reply, so the buyer is asked. The KeyRing alone touches the key, and Google's own error
    text is never passed on."""
    if creds is None or not property_id:
        return None
    try:
        prop = creds.validate_property_id(str(property_id))
    except Exception:
        return None
    reply = _within(REALTIME_DEADLINE_S if deadline is None else deadline, creds.request, creds.SERVICE_GA4, "POST",
                    f"v1beta/properties/{prop}:runRealtimeReport",
                    body={"metrics": [{"name": "activeUsers"}]}, purpose="dam_property_access")
    if not isinstance(reply, dict):
        return None
    if reply.get("ok") is True and reply.get("status") == 200 and _is_report(reply.get("data")):
        return True  # Google's JSON report: a 200 with none in it is some other page's answer, and is no yes
    if reply.get("status") in (403, 404):
        return False
    return None


def _realtime_by_event(property_id, creds, deadline, metric: str, purpose: str, minutes: int = 29) -> dict | None:
    """{event name: its number} for one Realtime metric over the last ``minutes`` minutes (up to the 29 Realtime keeps), through the KeyRing's read-only
    runRealtimeReport call, or None with no door, no property, no answer by the deadline, or an odd one. A row with no event name or no number is left out."""
    if creds is None or not property_id:
        return None
    try:
        prop = creds.validate_property_id(str(property_id))
    except Exception:
        return None
    body = {"metrics": [{"name": metric}], "dimensions": [{"name": "eventName"}], "minuteRanges": [{"startMinutesAgo": max(0, min(29, int(minutes))), "endMinutesAgo": 0}]}
    reply = _within(REALTIME_DEADLINE_S if deadline is None else deadline, creds.request, creds.SERVICE_GA4, "POST",
                    f"v1beta/properties/{prop}:runRealtimeReport", body=body, purpose=purpose)
    if not isinstance(reply, dict) or not reply.get("ok") or not isinstance(reply.get("data"), dict):
        return None
    rows = reply["data"].get("rows", [])
    if not isinstance(rows, list):
        return None
    found: dict = {}
    for row in rows:
        try:
            name = row["dimensionValues"][0]["value"]
            number = int(row["metricValues"][0]["value"])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        found[name] = found.get(name, 0) + number
    return found


def _report_rows(property_id, creds, deadline, body: dict, purpose: str) -> list | None:
    """The rows of one GA4 report through the product's KeyRing door, by its read-only runReport call, or None with no door, no property, no answer by
    the deadline, or an odd one. GA4 leaves rows out when there are none. The KeyRing alone touches the key."""
    if creds is None or not property_id:
        return None
    try:
        prop = creds.validate_property_id(str(property_id))
    except Exception:
        return None
    reply = _within(REPORT_DEADLINE_S if deadline is None else deadline, creds.request, creds.SERVICE_GA4, "POST",
                    f"v1beta/properties/{prop}:runReport", body=body, purpose=purpose)
    if not isinstance(reply, dict) or not reply.get("ok") or not isinstance(reply.get("data"), dict):
        return None
    rows = reply["data"].get("rows", [])
    return rows if isinstance(rows, list) else None


def _by_event(rows) -> dict | None:
    """{event name: its number} from the rows of a report with one dimension, the event's name, and one metric, or None when a row is odd."""
    found: dict = {}
    for row in rows:
        try:
            name = row["dimensionValues"][0]["value"]
            number = int(row["metricValues"][0]["value"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
        found[name] = found.get(name, 0) + number
    return found


def live_hits(property_id, creds=None, deadline: float | None = None, events=(), days: int = 7) -> dict | None:
    """How many times GA4 has counted each of ``events``, as {event: hits}: the larger of the last ``days`` days' report and Realtime's last 29 minutes, so a
    hit too new for the report still shows. None with no door, no property, or no answer for an event. One function for every step that asks whether an event
    has had a live hit. Each name counts by its exact spelling, since GA4's event names are case-sensitive and both filters are told so: Lead_Form's hits are not
    lead_form's. Both reads are the KeyRing's read-only report calls."""
    if creds is None or not property_id:
        return None
    names = [str(event) for event in events if str(event).strip()]
    if not names:
        return {}
    rows = _report_rows(property_id, creds, deadline, {
        "dateRanges": [{"startDate": f"{max(1, int(days))}daysAgo", "endDate": "today"}], "dimensions": [{"name": "eventName"}],
        "metrics": [{"name": "eventCount"}],
        "dimensionFilter": {"filter": {"fieldName": "eventName", "inListFilter": {"values": names, "caseSensitive": True}}}}, "dam_event_hits")
    reported = _by_event(rows) if rows is not None else None
    hits = {}
    for name in names:
        seen = [] if reported is None else [reported.get(name, 0)]
        live = _realtime_count(property_id, creds, deadline, "eventCount", "dam_event_hits", event=name, minutes=29, case_sensitive=True)
        if live is not None:
            seen.append(live)
        if not seen:
            return None
        hits[name] = max(seen)
    return hits


def key_event_counts(property_id, creds=None, deadline: float | None = None, days: int = 90) -> dict | None:
    """How many key events GA4 counted for each event name in the last ``days`` days, as {event: count} with the events that counted none left out, or None
    with no door, no property or no answer from the report. Realtime's last 29 minutes count too, the larger of the two for each event as live_hits reads
    them, so a first hit too new for the report shows; a Realtime that doesn't answer leaves the report's counts. GA4 counts a key event from when it was marked, so an
    event marked and not hit since isn't here. The KeyRing's read-only report calls are all this makes: the Admin API's list of key events isn't reachable."""
    rows = _report_rows(property_id, creds, deadline, {
        "dateRanges": [{"startDate": f"{max(1, int(days))}daysAgo", "endDate": "today"}], "dimensions": [{"name": "eventName"}],
        "metrics": [{"name": "keyEvents"}], "limit": 250}, "dam_key_event_audit")
    counts = _by_event(rows) if rows is not None else None
    if counts is None:
        return None
    for name, number in (_realtime_by_event(property_id, creds, deadline, "keyEvents", "dam_key_event_audit", minutes=29) or {}).items():
        counts[name] = max(counts.get(name, 0), number)  # a first hit too new for the report still counts, as it does for live_hits
    return {name: number for name, number in counts.items() if number > 0}


def _realtime_body(metric: str, event: str | None, minutes: int | None = None, case_sensitive: bool = True) -> dict:
    """The Realtime request: one metric; with ``event``, only that event's rows; with ``minutes``, only the last that
    many minutes, up to the 29 Realtime keeps. An event's filter is case-sensitive, since GA4's event names are and its filter ignores case unless told, except where
    ``case_sensitive`` is false: only the commerce gate's reads say so, to keep the filter they were merged with."""
    body = {"metrics": [{"name": metric}]}
    if minutes:
        body["minuteRanges"] = [{"startMinutesAgo": max(0, min(29, int(minutes))), "endMinutesAgo": 0}]
    if event:
        body["dimensions"] = [{"name": "eventName"}]
        body["dimensionFilter"] = {"filter": {"fieldName": "eventName", "stringFilter": {"value": event, **({"caseSensitive": True} if case_sensitive else {})}}}  # GA4's filter ignores case unless told
    return body
