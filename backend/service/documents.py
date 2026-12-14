"""Bounded document acquisition for registry discovery."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
import zlib

from backend.app.collector import fetch_bytes, MAX_BYTES, USER_AGENT
from .identity import stamp

_browser_slot = threading.Semaphore(1)


class DocumentError(ValueError):
    pass


def snapshot(db, url, data, kind):
    content_hash = hashlib.sha256(data).hexdigest()
    document_id = hashlib.sha256((url + content_hash).encode()).hexdigest()
    observed = stamp()
    info = dict(
        id=document_id, kind=kind, contentHash=content_hash, observedAt=observed
    )
    if db is not None:
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO source_documents(id,url,content_hash,body,observed_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET observed_at=excluded.observed_at",
                (document_id, url, content_hash, zlib.compress(data), observed),
            )
    return info


def read_snapshot(db, document_id):
    with db.connect() as conn:
        row = conn.execute(
            "SELECT body,content_hash FROM source_documents WHERE id=?", (document_id,)
        ).fetchone()
    if not row:
        raise DocumentError("snapshot_missing")
    try:
        data = zlib.decompress(row["body"])
    except zlib.error as exc:
        raise DocumentError("snapshot_invalid") from exc
    if hashlib.sha256(data).hexdigest() != row["content_hash"]:
        raise DocumentError("snapshot_invalid")
    return data


def pdf_text(data):
    try:
        process = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("pdf_text.py"))],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=12,
            env={"PATH": os.defpath},
        )
    except subprocess.TimeoutExpired as exc:
        raise DocumentError("pdf_timeout") from exc
    if process.returncode:
        raise DocumentError(
            "pdf_encrypted" if process.returncode == 2 else "pdf_invalid"
        )
    text = process.stdout.decode().strip()
    if not text:
        raise DocumentError("pdf_no_text")
    return text


def render_html(url, html, guard):
    """Chromium is offline. Only the pinned loader can supply same-site resources."""
    from playwright.sync_api import sync_playwright, Error

    with _browser_slot, sync_playwright() as pw:
        channel = (
            "chrome"
            if sys.platform == "darwin"
            and Path("/Applications/Google Chrome.app").exists()
            else None
        )
        try:
            browser = pw.chromium.launch(
                channel=channel,
                chromium_sandbox=True,
                timeout=10000,
                env={
                    k: os.environ[k]
                    for k in (
                        "PATH",
                        "HOME",
                        "TMPDIR",
                        "LANG",
                        "PLAYWRIGHT_BROWSERS_PATH",
                    )
                    if k in os.environ
                },
            )
            context = browser.new_context(
                offline=True,
                service_workers="block",
                accept_downloads=False,
                user_agent=USER_AGENT,
            )
            deadline = time.monotonic() + 10
            remaining = 10_000_000
            requests = 0
            origin = urlsplit(url).hostname
            page = context.new_page()

            def route_request(route):
                nonlocal remaining, requests
                req = route.request
                try:
                    if req.method != "GET" or time.monotonic() > deadline:
                        return route.abort()
                    if (
                        req.resource_type == "document"
                        and req.url == url
                        and req.frame == page.main_frame
                        and requests == 0
                    ):
                        requests += 1
                        return route.fulfill(
                            body=html,
                            content_type="text/html; charset=utf-8",
                            headers={
                                "Content-Security-Policy": "default-src 'none'; script-src 'self' 'unsafe-inline'; connect-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
                            },
                        )
                    if (
                        req.resource_type not in {"script", "xhr", "fetch"}
                        or requests >= 13
                        or remaining <= 0
                        or urlsplit(req.url).hostname != origin
                    ):
                        return route.abort()
                    requests += 1
                    guard(req.url)
                    payload, final = fetch_bytes(req.url, guard=guard, timeout=3)
                    remaining -= len(payload)
                    if remaining < 0 or final != req.url:
                        return route.abort()
                    return route.fulfill(
                        body=payload,
                        content_type="application/javascript"
                        if req.resource_type == "script"
                        else "application/json",
                    )
                except Exception:
                    return route.abort()

            context.route("**/*", route_request)
            page.goto(url, wait_until="domcontentloaded", timeout=12000)
            page.wait_for_timeout(1400)
            rendered = page.content()
            if page.url != url or len(rendered.encode()) > MAX_BYTES:
                raise DocumentError("render_invalid")
            return rendered
        except Error as exc:
            raise DocumentError("render_failed") from exc
        finally:
            if "browser" in locals():
                browser.close()
