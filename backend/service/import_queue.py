"""Bounded in-process document queue. Only parsed rows persist until preview expiry."""

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import BoundedSemaphore
from urllib.parse import unquote

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from .contracts import MAX_BATCH_ROWS, MAX_FILES, ImportDocument
from .identity import identifier, now, stamp
from .imports import process_rows, read
from .agent import DocumentJob
from .import_ai import extract
from .internal_import import process_internal, read_internal
from .program_ai import extract_program
from .registry import normalize

LOCK = 20261217
FINAL = ("ready", "partial", "failed")


def owned(conn, batch_id, uid):
    row = conn.execute(
        "SELECT * FROM import_batches WHERE id=? AND created_by=? AND expires_at>?",
        (batch_id, uid, stamp()),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Загрузка не найдена или истёк срок хранения.")
    return row


def documents(conn, batch_id):
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM import_documents WHERE batch_id=? ORDER BY id", (batch_id,)
        )
    ]


def settle(conn, batch_id):
    docs = documents(conn, batch_id)
    if not docs or any(d["status"] in ("queued", "processing") for d in docs):
        return
    failed = sum(d["status"] == "failed" for d in docs)
    status = "failed" if failed == len(docs) else "partial" if failed else "ready"
    conn.execute(
        "UPDATE import_batches SET status=?,revision=revision+1 WHERE id=? AND status='processing'",
        (status, batch_id),
    )


class ImportQueue:
    def __init__(self, app):
        self.app = app
        self.db = app.state.db
        self.pool = ThreadPoolExecutor(2, thread_name_prefix="import")
        self.capacity = BoundedSemaphore(20)
        self.pending = {}
        graph = StateGraph(DocumentJob)
        graph.add_node("parse_document", self.parse)
        graph.add_edge(START, "parse_document")
        graph.add_node("extract_events", self.extract_events)
        graph.add_conditional_edges(
            "parse_document",
            lambda job: "extract_events" if job.get("ai_format") else END,
            ["extract_events", END],
        )
        graph.add_edge("extract_events", END)
        self.graph = graph.compile()

    def cleanup(self):
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            conn.execute("DELETE FROM import_batches WHERE expires_at<=?", (stamp(),))
            # Work interrupted by a process restart must not stay pending forever.
            cutoff = (now() - timedelta(minutes=15)).isoformat()
            for row in conn.execute(
                "SELECT id FROM import_batches WHERE created_at<? AND status IN ('uploading','processing')",
                (cutoff,),
            ).fetchall():
                conn.execute(
                    "UPDATE import_documents SET status='failed',error=? WHERE batch_id=? AND status IN ('queued','processing')",
                    ("Обработка прервана. Загрузите файл повторно.", row["id"]),
                )
                conn.execute(
                    "UPDATE import_batches SET status='processing' WHERE id=?",
                    (row["id"],),
                )
                settle(conn, row["id"])
                conn.execute(
                    "UPDATE import_batches SET status='failed' WHERE id=? AND status='processing'",
                    (row["id"],),
                )

    def create(self, uid, key, allow_ai=False, mode="conference", staff_names=""):
        if mode == "internal" and allow_ai:
            raise HTTPException(422, "Внутренние документы обрабатываются локально.")
        if mode == "program" and not allow_ai:
            raise HTTPException(422, "Разрешите ИИ разобрать эту программу.")
        staff = sorted({normalize(name) for name in staff_names.splitlines() if name.strip()})
        if staff and (mode != "program" or len(staff) > 50 or any(len(name) > 100 for name in staff)):
            raise HTTPException(422, "Укажите до 50 имён сотрудников, по одному на строку.")
        summary = json.dumps(staff, ensure_ascii=False) if staff else None
        if allow_ai and not self.app.state.config.model_enabled:
            raise HTTPException(409, "ИИ отключён на сервере.")
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            existing = conn.execute(
                "SELECT id,allow_external_ai,service,summary FROM import_batches WHERE created_by=? AND idempotency_key=?",
                (uid, key),
            ).fetchone()
            if existing:
                if (bool(existing["allow_external_ai"]) != allow_ai or existing["service"] != mode
                        or existing["summary"] != summary):
                    raise HTTPException(409, "Параметры загрузки изменились.")
                return {"batchId": existing["id"]}
            if (
                conn.execute(
                    "SELECT count(*) FROM import_batches WHERE created_by=? AND status IN ('uploading','processing')",
                    (uid,),
                ).fetchone()[0]
                >= 3
            ):
                raise HTTPException(429, "Дождитесь завершения предыдущих загрузок.")
            batch_id = identifier()
            conn.execute(
                "INSERT INTO import_batches (id,created_by,target_year,service,status,created_at,expires_at,idempotency_key,allow_external_ai,summary) VALUES (?,?,?,?,'uploading',?,?,?,?,?)",
                (
                    batch_id,
                    uid,
                    self.app.state.config.catalog_year,
                    mode,
                    stamp(),
                    (now() + timedelta(hours=1)).isoformat(),
                    key,
                    int(allow_ai),
                    summary,
                ),
            )
            return {"batchId": batch_id}

    def upload(self, uid, batch_id, filename, data):
        filename = unquote(filename)
        try:
            doc = ImportDocument(
                documentId=identifier(),
                batchId=batch_id,
                filename=filename,
                format=filename.rpartition(".")[2].lower(),
                sizeBytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                status="queued",
                rowsFound=0,
            )
        except ValidationError:
            raise HTTPException(
                422, "Проверьте имя, размер и формат документа."
            ) from None
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            batch = owned(conn, batch_id, uid)
            if batch["service"] == "internal" and doc.format != "docx":
                raise HTTPException(422, "Для внутреннего мероприятия нужен DOCX по шаблону.")
            if batch["service"] == "program" and doc.format not in ("docx", "pdf", "txt"):
                raise HTTPException(422, "Для программы нужен DOCX, текстовый PDF или TXT.")
            if batch["status"] != "uploading":
                raise HTTPException(409, "Приём файлов завершён.")
            docs = documents(conn, batch_id)
            for other in docs:
                if doc.sha256 == other["sha256"]:
                    return {"documentId": other["id"], "duplicate": True}
            if len(docs) >= MAX_FILES:
                raise HTTPException(422, "До 10 документов в одной загрузке.")
            conn.execute(
                "INSERT INTO import_documents (id,batch_id,filename,format,size_bytes,sha256,status,rows_found) VALUES (?,?,?,?,?,?,'queued',0)",
                (
                    doc.document_id,
                    batch_id,
                    doc.filename,
                    doc.format,
                    doc.size_bytes,
                    doc.sha256,
                ),
            )
        if not self.capacity.acquire(False):
            self.finish(
                batch_id,
                doc.document_id,
                [],
                "Очередь заполнена. Повторите загрузку позже.",
            )
        else:
            self.pending[doc.document_id] = data
            self.pool.submit(self.run, batch_id, doc.document_id)
        return {"documentId": doc.document_id, "duplicate": False}

    def run(self, batch_id, doc_id):
        try:
            self.graph.invoke({"batch_id": batch_id, "document_id": doc_id})
        except Exception as exc:
            logging.getLogger("media_intel").error(
                "Import failed: %s", type(exc).__name__
            )
            self.finish(batch_id, doc_id, [], "Не удалось обработать документ.")
        finally:
            self.pending.pop(doc_id, None)
            self.capacity.release()

    def parse(self, job):
        batch_id, doc_id = job["batch_id"], job["document_id"]
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            doc = conn.execute(
                "UPDATE import_documents SET status='processing' WHERE id=? AND batch_id=? AND status='queued' RETURNING format",
                (doc_id, batch_id),
            ).fetchone()
            if not doc:
                return {}
            batch = conn.execute(
                "SELECT service,allow_external_ai,summary FROM import_batches WHERE id=?", (batch_id,)
            ).fetchone()
            mode = batch["service"]
            internal = mode == "internal"
            if (
                not internal and doc["format"] in ("pdf", "txt", "docx")
                and batch["allow_external_ai"]
            ):
                return {"ai_format": doc["format"], "ai_program": mode == "program",
                        "staff": json.loads(batch["summary"]) if batch["summary"] else []}
        try:
            rows = (read_internal(self.pending[doc_id]) if internal
                    else read(self.pending[doc_id], doc["format"], wait=True))
        except HTTPException as exc:
            self.finish(batch_id, doc_id, [], exc.detail)
        else:
            self.finish(batch_id, doc_id, rows, None)
        return {}

    def extract_events(self, job):
        batch, doc = job["batch_id"], job["document_id"]

        def active():
            with self.db.connect() as conn:
                return bool(
                    conn.execute(
                        "SELECT 1 FROM import_documents d JOIN import_batches b ON b.id=d.batch_id "
                        "WHERE d.id=? AND b.id=? AND d.status='processing' AND b.allow_external_ai=1 AND b.expires_at>?",
                        (doc, batch, stamp()),
                    ).fetchone()
                )

        try:
            parser = extract_program if job.get("ai_program") else extract
            kwargs = {"staff": job.get("staff", [])} if job.get("ai_program") else {}
            rows = parser(
                self.pending[doc],
                job["ai_format"],
                self.app.state.config,
                self.db,
                active,
                **kwargs,
            )
        except Exception as exc:
            logging.getLogger("media_intel").warning(
                "Document AI failed: %s", type(exc).__name__
            )
            self.finish(
                batch,
                doc,
                [],
                "ИИ не смог завершить разбор. Проверьте формат и лимиты или загрузите без ИИ.",
            )
        else:
            self.finish(
                batch,
                doc,
                rows,
                None if rows else "ИИ не нашёл мероприятий выбранного года.",
            )
        return {}

    def finish(self, batch_id, doc_id, rows, error):
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            total = sum(d["rows_found"] for d in documents(conn, batch_id))
            if total + len(rows) > MAX_BATCH_ROWS:
                rows, error = [], "Превышен лимит 2 000 строк. Загрузите файл отдельно."
            result = conn.execute(
                "UPDATE import_documents SET status=?,rows_found=?,error=? WHERE id=? AND batch_id=? AND status IN ('queued','processing')",
                (
                    "failed" if error else "processed",
                    len(rows),
                    error,
                    doc_id,
                    batch_id,
                ),
            )
            if not result.rowcount:
                return
            if rows:
                conn.execute(
                    "INSERT INTO import_candidates (id,batch_id,status,payload) VALUES (?,?,'parsed',?)",
                    (doc_id, batch_id, json.dumps(rows, ensure_ascii=False)),
                )
            settle(conn, batch_id)

    def seal(self, uid, batch_id):
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            if owned(conn, batch_id, uid)["status"] == "uploading":
                if not documents(conn, batch_id):
                    raise HTTPException(422, "Нет загруженных документов.")
                conn.execute(
                    "UPDATE import_batches SET status='processing' WHERE id=?",
                    (batch_id,),
                )
                settle(conn, batch_id)
        return self.status(uid, batch_id)

    def status(self, uid, batch_id):
        with self.db.connect() as conn:
            batch = owned(conn, batch_id, uid)
            docs = documents(conn, batch_id)
            return {
                "batchId": batch_id,
                "status": batch["status"],
                "documents": [
                    ImportDocument(
                        document_id=d["id"], **{k: v for k, v in d.items() if k != "id"}
                    )
                    for d in docs
                ],
            }

    def cancel(self, uid, batch_id):
        with self.db.connect() as conn:
            self.db.lock(conn, LOCK)
            owned(conn, batch_id, uid)
            conn.execute("DELETE FROM import_batches WHERE id=?", (batch_id,))
        return {"ok": True}

    def review(self, actor, batch_id, token=None, selection=None):
        with self.db.connect() as conn:
            if token is not None:
                self.db.lock(conn, LOCK)
            batch = owned(conn, batch_id, actor["id"])
            if (
                batch["status"] not in ("ready", "partial")
                or batch["target_year"] != self.app.state.config.catalog_year
            ):
                raise HTTPException(409, "Загрузка недоступна для импорта.")
            rows = []
            for doc in conn.execute(
                "SELECT d.filename,d.sha256,c.payload FROM import_documents d JOIN import_candidates c ON c.id=d.id AND c.batch_id=d.batch_id WHERE d.batch_id=? ORDER BY d.filename,d.id",
                (batch_id,),
            ):
                for item in json.loads(doc["payload"]):
                    item["sourceRef"].update(
                        snapshotId=doc["sha256"].upper(), filename=doc["filename"]
                    )
                    rows.append(item)
            if batch["service"] in ("internal", "program"):
                result = process_internal(
                    self.app, actor, rows, batch_id, token, selection,
                    program=batch["service"] == "program",
                )
            else:
                result = process_rows(
                    self.app, actor, rows, batch_id, "batch", token, selection
                )
            if token is not None:
                conn.execute(
                    "UPDATE import_batches SET status='completed' WHERE id=?",
                    (batch_id,),
                )
                conn.execute(
                    "DELETE FROM import_candidates WHERE batch_id=?", (batch_id,)
                )
            return result
