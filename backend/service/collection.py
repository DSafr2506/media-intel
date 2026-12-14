import hashlib
import json
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from urllib.robotparser import RobotFileParser
from backend.app.collector import fetch_page, extract, SourceSpec, USER_AGENT
from backend.app.catalog import Entry, current_time
from .identity import identifier, stamp
from backend.app.deadlines import extract_deadline
from .models import EXTRACTION_VERSION, ModelGateway, TextPage
from .model_client import model_identity
from .catalog_window import catalog_event
from .organizers import extract_organizer
from .registry import candidate_id
from .documents import snapshot


class Links(HTMLParser):
    def __init__(self, root):
        super().__init__()
        self.root, self.links = root, set()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href", "")
        if tag not in ("a", "link") or not href:
            return
        value = urlsplit(urljoin(self.root, href))
        root = urlsplit(self.root)
        if (
            value.scheme != "https"
            or value.hostname != root.hostname
            or value.port not in (None, 443)
            or value.username
            or value.password
        ):
            return
        if value.path.lower().endswith(
            (".pdf", ".jpg", ".png", ".zip", ".css", ".js", ".svg")
        ):
            return
        query = urlencode(
            sorted(
                (k, v)
                for k, v in parse_qsl(value.query)
                if not k.startswith("utm_") and k not in ("fbclid", "gclid")
            )
        )
        url = urlunsplit((value.scheme, value.netloc, value.path, query, ""))
        self.links.add(url)


class Collector:
    def __init__(self, db, config, bot):
        self.db, self.config, self.bot = db, config, bot
        self.models = ModelGateway(config, db)

    @staticmethod
    def guard(url, root, policy=None):
        if urlsplit(url).hostname != urlsplit(root).hostname:
            raise ValueError("Новый домен требует подтверждения администратором")
        if policy is not None and not policy.can_fetch(USER_AGENT, url):
            raise ValueError("Источник запрещает обработку в robots.txt")

    def page(self, url, root, policy):
        html, final = fetch_page(url, guard=lambda u: self.guard(u, root, policy))
        self.guard(final, root, policy)
        return html, final

    def run(self, record):
        source = SourceSpec.model_validate(record)
        policy = RobotFileParser()
        try:
            robots, _ = fetch_page(
                urljoin(source.url, "/robots.txt"),
                guard=lambda u: self.guard(u, source.url),
            )
            policy.parse(robots.splitlines())
        except ValueError as exc:
            if "HTTP 404" not in str(exc):
                raise
            policy.parse([])
        root, root_url = self.page(source.url, source.url, policy)
        links = Links(root_url)
        links.feed(root)
        if root.lstrip().startswith("<?xml") or root.lstrip().startswith(
            ("<rss", "<feed", "<urlset", "<sitemapindex")
        ):
            from xml.etree import ElementTree

            try:
                document = ElementTree.fromstring(root)
                for node in document.iter():
                    if node.tag.split("}")[-1] in ("loc", "link"):
                        href = node.attrib.get("href") or (node.text or "").strip()
                        if href:
                            links.handle_starttag("a", [("href", href)])
            except ElementTree.ParseError:
                pass
        # Bounded discovery: only the explicitly approved domain, depth one.
        urls = [root_url] + (
            sorted(links.links - {source.url, root_url})[:20]
            if record.get("discover", True)
            else []
        )
        successes, found, errors = 0, [], 0
        for url in urls:
            if getattr(self, "stop", None) is not None and self.stop.is_set():
                break
            try:
                html, url = (
                    (root, root_url)
                    if url == root_url
                    else self.page(url, source.url, policy)
                )
                now = current_time()
                document_hash = hashlib.sha256(html.encode()).hexdigest()
                cache_key = "document:" + hashlib.sha256(url.encode()).hexdigest()
                cached = self.db.get_setting(cache_key)
                signature = (
                    "parser-4|"
                    + EXTRACTION_VERSION
                    + "|"
                    + json.dumps(source.model_dump(), sort_keys=True)
                    + model_identity(self.config)
                    + hashlib.sha256(self.config.model_url.encode()).hexdigest()
                    + str(self.config.model_enabled)
                    + str(self.config.model_text_chars)
                    + str(self.config.catalog_year)
                )
                page_source = source.model_copy(update={"url": url})
                candidates = extract_organizer(html, page_source, now) or extract(
                    html, page_source, now
                )
                if (
                    not candidates
                    and cached
                    and cached.get("hash") == document_hash
                    and cached.get("pipeline") == signature
                ):
                    candidates = [
                        Entry.model_validate(x).model_copy(
                            update={"checkedAt": now.isoformat()}
                        )
                        for x in cached["entries"]
                    ]
                elif not candidates:
                    candidates = self.models.extract(html, page_source, now)
                visible = TextPage()
                if len(candidates) == 1 and source.official:
                    visible.feed(html)
                candidates = [
                    e
                    for e in candidates
                    if catalog_event(e, now, self.config.catalog_year)
                ]
                page_found = []
                with self.db.connect() as conn:
                    self.db.lock(conn, 20261211)
                    snapshot(self.db, url, html.encode(), "html")
                    registry_ids = {
                        row[0]
                        for row in conn.execute(
                            "SELECT event_id FROM conference_editions UNION SELECT event_id FROM registry_aliases"
                        )
                    }
                    for entry in candidates:
                        if entry.sourceOfficial and entry.status == "active":
                            description = TextPage()
                            description.feed(entry.description)
                            texts = [" ".join(description.parts)]
                            page_text = " ".join(visible.parts)
                            offset = page_text.casefold().find(entry.title.casefold())
                            if offset >= 0:
                                texts.append(page_text[offset:offset+1800])
                            zone = entry.eventZone or ("Europe/Moscow" if entry.city in ("moscow", "spb") else "")
                            deadline, proof = extract_deadline(texts, entry.start, zone)
                            entry = entry.model_copy(update={
                                "registrationDeadline": deadline,
                                "evidence": {**entry.evidence, **proof},
                            })
                        entry = entry.model_copy(
                            update={
                                "evidence": {
                                    **entry.evidence,
                                    "documentHash": document_hash,
                                }
                            }
                        )
                        # Prefer an already known official canonical URL and same title,
                        # but never merge different dated editions automatically.
                        existing = [
                            Entry.model_validate(x) for x in self.db.rows("entries")
                        ]
                        registered = candidate_id(conn, entry)
                        if not registered and entry.sourceUrl != url:
                            registered = candidate_id(
                                conn, entry.model_copy(update={"sourceUrl": url})
                            )
                        match = next(
                            (
                                e
                                for e in existing
                                if not registered
                                and e.id not in registry_ids
                                and e.service == entry.service
                                and e.sourceUrl == entry.sourceUrl
                                and e.title == entry.title
                                and (
                                    not e.start
                                    or not entry.start
                                    or e.start[:4] == entry.start[:4]
                                )
                            ),
                            None,
                        )
                        if registered or entry.id in registry_ids:
                            # The registry pipeline owns these cards, including cancellations.
                            page_found.append(registered or entry.id)
                            continue
                        if match:
                            entry = entry.model_copy(update={"id": match.id})
                        old = next((e for e in existing if e.id == entry.id), None)
                        if (
                            old
                            and old.evidence.get("reviewedDocumentHash")
                            == document_hash
                        ):
                            entry = old.model_copy(
                                update={"checkedAt": now.isoformat()}
                            )
                        self.db.put("entries", entry.id, entry.model_dump())
                        content = json.dumps(
                            entry.model_dump(exclude={"checkedAt"}),
                            ensure_ascii=False,
                            sort_keys=True,
                        )
                        if old is None or content != json.dumps(
                            old.model_dump(exclude={"checkedAt"}),
                            ensure_ascii=False,
                            sort_keys=True,
                        ):
                            conn.execute(
                                "INSERT INTO event_revisions(id,event_id,payload,observed_at) VALUES(?,?,?,?)",
                                (
                                    identifier(),
                                    entry.id,
                                    json.dumps(entry.model_dump(), ensure_ascii=False),
                                    stamp(),
                                ),
                            )
                            self.bot.queue_change(old, entry)
                        page_found.append(entry.id)
                    self.db.setting(
                        cache_key,
                        {
                            "hash": document_hash,
                            "pipeline": signature,
                            "entries": [e.model_dump() for e in candidates],
                        },
                    )
                found.extend(page_found)
                successes += 1
            except Exception:
                errors += 1
        if not successes:
            raise ValueError("Не удалось обработать страницы источника")
        return {"count": len(set(found)), "pages": successes, "failedPages": errors}
