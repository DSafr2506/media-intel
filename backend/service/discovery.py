"""Find potential edition pages. Discovery never changes publication or calendar state."""

import hashlib
import heapq
import html
from http.client import HTTPException
import json
import re
from urllib.parse import (
    urljoin,
    urlsplit,
    urlunsplit,
    parse_qsl,
    urlencode,
    unquote,
    quote,
)
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import httpx

from backend.app.collector import USER_AGENT, Scripts, fetch_bytes, structured_events
from .documents import DocumentError, snapshot, pdf_text, render_html
from .identity import now, stamp
from .models import TextPage
from .organizers import PROFILES as LAYOUTS
from .registry import identity, normalize

INITIAL_PAGES = 12
MAX_DEPTH = 3
SECTIONS = re.compile(
    r"events?|conference|summit|forum|calendar|agenda|program|meetup|афиша|мероприят|конференц|форум|программ|sitemap|rss|feed|atom|page[=/]",
    re.I,
)


def clean_url(base, href):
    try:
        if not href or len(href) > 2000 or "\\" in href:
            return None
        p = urlsplit(urljoin(base, href))
        if (
            p.scheme != "https"
            or not p.hostname
            or p.username is not None
            or p.port not in (443, None)
        ):
            return None
        host = p.hostname.encode("idna").decode()
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            return None
        query = urlencode(
            [
                (k, v)
                for k, v in parse_qsl(p.query, keep_blank_values=True)
                if not k.lower().startswith("utm_")
                and k.lower() not in ("fbclid", "gclid")
            ]
        )
        return urlunsplit(
            ("https", host, quote(p.path or "/", safe="/%:@!$&'()*+,;=-._~"), query, "")
        )
    except ValueError:
        return None


class Page(TextPage):
    def __init__(self):
        super().__init__()
        self.links = []
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        a = dict(attrs)
        if (
            not self.hidden
            and tag in ("a", "link")
            and a.get("href")
            and len(self.links) < 5000
        ):
            label = " ".join(str(a.get(k) or "") for k in ("title", "type", "rel"))
            self.links.append([a["href"], label])
            if tag == "a":
                self.anchor = self.links[-1]

    def handle_data(self, data):
        super().handle_data(data)
        if self.anchor and not self.hidden:
            self.anchor[1] = (self.anchor[1] + " " + data)[:300]

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "a":
            self.anchor = None


def xml_links(body):
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", body, re.I):
        raise ValueError("unsafe_xml")
    root = ElementTree.fromstring(body)
    for node in root.iter():
        kind = node.tag.split("}")[-1]
        if kind not in {"url", "sitemap", "entry", "item"}:
            continue
        fields = {child.tag.split("}")[-1]: child for child in node}
        title = fields.get("title")
        for child in node:
            if child.tag.split("}")[-1] in {"link", "loc"}:
                yield (
                    child.get("href") or (child.text or "").strip(),
                    (
                        "sitemap"
                        if kind == "sitemap"
                        else (title.text or "")
                        if title is not None
                        else ""
                    ),
                )


def words(s):
    return re.findall(r"[\w+#]+", normalize(s))


def title_pattern(seed):
    name = identity(seed.title, seed.year)
    name = re.sub(rf"[-'’]{seed.year % 100:02d}$", "", name)
    tokens = words(name)
    if not tokens:
        return re.compile(r"(?!)")
    parts = r"[\W_]+".join(map(re.escape, tokens))
    if name == "itm-ai" and urlsplit(seed.website).hostname == "itm-ai.ru":
        parts = r"(?:itm[\W_]+ai|и[тt][мm] ии)"
    return re.compile(r"(?<!\w)" + parts + r"(?!\w)")


def evidence(body, page, seed, pattern):
    scripts = Scripts()
    scripts.feed(body)
    for script in scripts.scripts:
        try:
            for obj in structured_events(json.loads(script)):
                title = normalize(str(obj.get("name", "")))
                date = str(obj.get("startDate", ""))
                if pattern.search(title) and date.startswith(f"{seed.year}-"):
                    return "json_ld"
        except (ValueError, TypeError, RecursionError):
            continue
    text = normalize(" ".join(page.parts))
    for match in pattern.finditer(text):
        # A heading may be followed by an archive link to last year's program.
        suffix = text[match.end() : match.end() + 15]
        if re.match(rf"^[\s|:–—-]+{seed.year}\b", suffix):
            return "title_year"
        nearby = text[max(0, match.start() - 45) : match.end() + 75]
        if re.search(rf"\b{seed.year}\b", nearby) and not re.search(
            rf"\b(?!{seed.year})20\d\d\b", nearby
        ):
            return "title_year"
    return None


def search(db, config, seed):
    key = config.brave_search_key.get_secret_value()
    if not key or not config.search_monthly_limit:
        return "disabled", []
    with db.connect() as conn:
        db.lock(conn, 20261215)
        bucket = "brave-usage:" + now().strftime("%Y-%m")
        used = db.get_setting(bucket, 0)
        if used >= config.search_monthly_limit:
            return "limit", []
        db.setting(bucket, used + 1)
    try:
        response = httpx.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={
                "q": f'"{identity(seed.title, seed.year)[:180]}" {seed.year} official',
                "count": 5,
            },
            headers={"X-Subscription-Token": key},
            timeout=10,
            follow_redirects=False,
            trust_env=False,
        )
        response.raise_for_status()
        return "ok", [
            item["url"]
            for item in response.json().get("web", {}).get("results", [])[:5]
        ]
    except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
        return "error", []


class Blocked(ValueError):
    pass


def needs_browser(body, page):
    if not re.search(r"<script\b", body, re.I):
        return False
    return len(" ".join(page.parts)) < 350 or bool(
        re.search(
            r"""id=["'](?:root|app|__next)["']\s*>\s*</|enable javascript|включите javascript""",
            body,
            re.I,
        )
    )


def discover(seed, db, config, stop=None, *, primary=None, preferred=()):
    # A second pass starts from the saved announcement. It never uses search
    # credits and cannot treat a redirect or a copy as a second document.

    previous = (
        db.get_setting(f"announcement:{seed.year}:{seed.edition_id}", {}) if db else {}
    )
    expanded = not primary and previous.get("reason") == "page_limit"
    broaden = not primary and previous.get("reason") in (
        "page_limit",
        "no_matching_edition",
    )
    budget = 5 if primary else INITIAL_PAGES
    if expanded:
        budget = min(
            config.discovery_page_limit,
            max(INITIAL_PAGES, previous.get("budget", INITIAL_PAGES)) * 2,
        )
    depth_limit = MAX_DEPTH + int(broaden) + int(budget > 24)
    root = clean_url("", seed.website)
    result = {
        "editionId": seed.edition_id,
        "status": "missing",
        "pages": 0,
        "attempted": 0,
        "budget": budget,
        "depthLimit": depth_limit,
        "renders": 0,
        "errors": {},
        "search": "unused",
        "checkedAt": stamp(),
    }

    def fallback():
        if primary:
            return
        result["search"], hits = search(db, config, seed)
        review = set()
        for hit in hits:
            url = clean_url("", hit)
            if url and urlsplit(url).hostname != host:
                review.add(urlsplit(url).hostname)
            elif url:
                add(home, url, 0, 110)
        if review:
            result["reviewDomains"] = sorted(
                review.union(result.get("reviewDomains", []))
            )[:10]

    def finish(reason):
        return {**result, "reason": reason}

    if not root:
        return finish("invalid_url")
    host = urlsplit(root).hostname
    home = f"https://{host}/"
    policy = RobotFileParser()
    pattern = title_pattern(seed)
    queue = []
    queued = set()
    seen = set()

    def same_page(url):
        return primary and urlsplit(url).path.rstrip("/") == urlsplit(
            primary["url"]
        ).path.rstrip("/")

    def guard(url, robots=False):
        clean = clean_url("", url)
        if not clean or urlsplit(clean).hostname != host:
            if clean:
                domains = result.setdefault("reviewDomains", [])
                other = urlsplit(clean).hostname
                if other not in domains and len(domains) < 10:
                    domains.append(other)
            raise Blocked("domain_review")
        if not robots and not policy.can_fetch(USER_AGENT, clean):
            raise Blocked("robots_denied")

    def add(base, href, depth, priority=0, label=""):
        url = clean_url(base, href)
        if (
            not url
            or urlsplit(url).hostname != host
            or same_page(url)
            or url in queued
            or depth > depth_limit
        ):
            return
        path = unquote(urlsplit(url).path).lower()
        if path.endswith(
            (".zip", ".jpg", ".png", ".svg", ".js", ".css", ".gz", ".mp4")
        ):
            return
        if not priority:
            hint = normalize(unquote(url[len(home) :]) + " " + label)
            if (
                re.search(rf"(?<!\d)(?!{seed.year})20\d\d(?!\d)", hint)
                and str(seed.year) not in hint
            ):
                return
            priority = (
                50 * bool(pattern.search(hint))
                + 25 * (str(seed.year) in hint)
                + 15 * bool(SECTIONS.search(hint))
                + 18 * path.endswith(".pdf")
                + 32
                * bool(
                    (primary or broaden)
                    and re.search(
                        r"venue|about|visit|faq|location|update|important.dates|attend|registration|перенос|площадк|место проведения|участник|даты проведения|регистрац",
                        hint,
                    )
                )
            )
            if not priority:
                return
        if len(queued) < 10000:
            queued.add(url)
            heapq.heappush(queue, (-priority, depth, url))

    try:
        robots, _ = fetch_bytes(home + "robots.txt", guard=lambda u: guard(u, True))
        policy.parse(robots.decode("utf-8", "replace").splitlines())
    except Blocked as exc:
        fallback()
        return finish(str(exc))
    except (ValueError, OSError, HTTPException) as exc:
        if "HTTP 404" not in str(exc):
            fallback()
            return finish("robots_unavailable")
        policy.parse([])
    if primary:
        from .documents import read_snapshot

        doc = primary["document"]
        if doc["kind"] == "html":
            saved = Page()
            saved.feed(
                read_snapshot(db, doc.get("renderedId") or doc["id"]).decode(
                    "utf-8", "replace"
                )
            )
            for href, label in saved.links:
                add(primary["url"], href, 0, label=label)
        for url in preferred:
            add(home, url, 0, 150)
    add(home, root, 0, 120)
    add(home, previous.get("url"), 0, 115)
    add(home, seed.auditUrl, 0, 100)
    add(home, home, 0, 10 if primary else 60)
    # Resume deep crawls only after a full expanded pass. Revalidate each URL,
    # including the host, depth and the newly fetched robots policy.
    if expanded and previous.get("frontierRoot") == root:
        for depth, url in previous.get("frontier", [])[:40]:
            add(home, url, depth, 55)
    for sitemap in policy.site_maps() or []:
        add(home, sitemap, 0, 35)
    add(home, "/sitemap.xml", 0, 20)

    best = None
    follow_until = budget

    def visit(limit):
        nonlocal best, follow_until
        while queue and result["attempted"] < min(limit, follow_until):
            if best and -queue[0][0] < 15:
                break
            if stop and stop.is_set():
                return "interrupted"
            _, depth, url = heapq.heappop(queue)
            if url in seen:
                continue
            seen.add(url)
            result["attempted"] += 1
            try:
                raw, final = fetch_bytes(url, guard=guard)
                guard(final)
                final = clean_url("", final)
                seen.add(final)
                if same_page(final) or (
                    primary
                    and hashlib.sha256(raw).hexdigest()
                    == primary["document"]["contentHash"]
                ):
                    raise Blocked("duplicate_page")
                result["pages"] += 1
                pdf = raw.startswith(b"%PDF-")
                if not pdf and (
                    b"\0" in raw[:1024]
                    or (
                        urlsplit(final).path.lower().endswith(".pdf")
                        and not raw.lstrip().startswith(b"<")
                    )
                ):
                    raise DocumentError("pdf_invalid")
                doc = snapshot(db, final, raw, "pdf" if pdf else "html")
                if pdf:
                    text = pdf_text(raw)
                    doc["textId"] = snapshot(db, final, text.encode(), "text")["id"]
                    body = html.escape(text)
                else:
                    body = raw.decode("utf-8", "replace")
                if re.match(
                    r"\s*(?:<\?xml|<rss|<feed|<urlset|<sitemapindex|<rdf:RDF)",
                    body.lstrip("\ufeff"),
                    re.I,
                ) and not re.search(r"<html\b", body[:500], re.I):
                    for href, label in xml_links(body):
                        add(final, href, depth + 1, label=label)
                    continue
                page = Page()
                page.feed(body)
                proof = evidence(body, page, seed, pattern)
                if (
                    not proof
                    and not pdf
                    and result["renders"] < 2
                    and needs_browser(body, page)
                ):
                    result["renders"] += 1
                    try:
                        rendered = render_html(final, body, guard)
                        dom = Page()
                        dom.feed(rendered)
                        proof = evidence(rendered, dom, seed, pattern)
                        page.links.extend(dom.links)
                        if proof:
                            doc["renderedId"] = snapshot(
                                db, final, rendered.encode(), "rendered"
                            )["id"]
                    except DocumentError as exc:
                        errors = result["errors"]
                        errors[str(exc)] = errors.get(str(exc), 0) + 1
                if proof:
                    old = (
                        {}
                        if primary
                        else previous.get("document")
                        or previous.get("lastDocument")
                        or {}
                    )
                    if old:
                        doc["changed"] = old["id"] != doc["id"] or old.get(
                            "renderedId"
                        ) != doc.get("renderedId")
                        if doc["changed"]:
                            doc["previousId"] = old["id"]
                            if old.get("renderedId"):
                                doc["previousRenderedId"] = old["renderedId"]
                    # Keep the first lead while looking for an edition page. Only replace
                    # it with stronger evidence. Never browse past a cancellation notice.
                    content = normalize(" ".join(page.parts))
                    key = host + (urlsplit(final).path.rstrip("/") or "/")
                    definitive = proof == "json_ld" or key in LAYOUTS
                    dated = re.search(
                        rf"\b\d{{1,2}}(?:[–—-]\d{{1,2}})?\s+[а-яa-z]{{3,12}},?\s+{seed.year}\b",
                        content,
                    )
                    score = 3 if definitive else 2 if dated else 1
                    if not best:
                        follow_until = min(budget, result["attempted"] + 3)
                    if re.search(
                        r"\b(?:отмен[её]н[ао]?|перенес[её]н[ао]?|cancelled|canceled|postponed|rescheduled)\b",
                        content,
                    ):
                        best = (4, proof, final, doc)
                        break
                    if not best or score > best[0]:
                        best = (score, proof, final, doc)
                    if primary or definitive:
                        break
                for href, label in page.links:
                    add(final, href, depth + 1, label=label)
            except (Blocked, DocumentError) as exc:
                code = str(exc)
            except ElementTree.ParseError:
                code = "invalid_xml"
            except TimeoutError:
                code = "timeout"
            except (OSError, ValueError, HTTPException) as exc:
                match = re.search(r"HTTP (\d{3})", str(exc))
                code = "http_" + match[1] if match else "read_error"
            else:
                continue
            errors = result["errors"]
            errors[code] = errors.get(code, 0) + 1
        return None

    reason = visit(budget if primary else budget - 3)
    if not reason and not (stop and stop.is_set()):
        if not best:
            fallback()
        if not best or (
            not primary and best[0] < 3 and result["attempted"] == budget - 3
        ):
            reason = visit(budget)
    if reason or (stop and stop.is_set()):
        return finish("interrupted")
    if best:
        _, proof, url, document = best
        result.update(status="candidate", url=url, document=document)
        return finish(proof)
    if not result["pages"] and result["errors"]:
        for code in ("robots_denied", "domain_review", "timeout"):
            if code in result["errors"]:
                return finish(code)
        return finish(max(result["errors"], key=result["errors"].get))
    remaining = [(depth, url) for _, depth, url in sorted(queue) if url not in seen]
    if remaining:
        if expanded:
            result.update(frontierRoot=root, frontier=remaining[:40])
        return finish("page_limit")
    for code in result["errors"]:
        if code.startswith(("pdf_", "render_")):
            return finish(code)
    return finish("no_matching_edition")
