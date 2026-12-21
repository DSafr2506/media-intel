"""Read bounded office and text files locally, without evaluating formulas or links."""

import csv
import io
import posixpath
import re
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

from .contracts import MAX_ROWS
from .documents import pdf_text

MONTHS = "Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь".split()
ALIASES = {
    "title": (
        "название конференции",
        "название мероприятия",
        "название",
        "мероприятие",
        "конференция",
        "title",
        "name",
        "event",
    ),
    "year": ("год", "year"),
    "month": ("месяц", "month"),
    "dateRaw": ("дата", "дата проведения", "даты", "date", "start"),
    "city": ("город", "city"),
    "country": ("страна", "country"),
    "website": ("официальный сайт", "сайт", "ссылка", "url", "website"),
    "description": ("описание", "краткое описание", "description"),
    "topic": ("тематика", "направление", "topic"),
    "priceRaw": ("стоимость участия", "стоимость", "price"),
}
FIELDS = {v: k for k, values in ALIASES.items() for v in values}


def xml(archive, path):
    raw = archive.read(path).decode("utf-8-sig")
    if "<!DOCTYPE" in raw or "<!ENTITY" in raw or "\0" in raw:
        raise ValueError
    return ET.fromstring(raw)


def content(element):
    return "".join(t.text or "" for t in element.iter() if t.tag.endswith("}t")).strip()


def relationships(archive, path):
    if path not in archive.namelist():
        return {}
    return {r.get("Id"): r.get("Target", "") for r in xml(archive, path)}


def xlsx(archive):
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        shared = [content(x) for x in xml(archive, "xl/sharedStrings.xml")]
    rels = relationships(archive, "xl/_rels/workbook.xml.rels")
    book = xml(archive, "xl/workbook.xml")
    loaded = set()
    for sheet in book.findall(".//{*}sheet"):
        if sheet.get("state", "visible") != "visible":
            continue
        rid = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
        path = posixpath.normpath(posixpath.join("xl", rels[rid])).lstrip("/")
        if not path.startswith("xl/worksheets/"):
            raise ValueError
        if path in loaded:
            raise ValueError
        loaded.add(path)
        tree = xml(archive, path)
        links = relationships(
            archive, "xl/worksheets/_rels/" + posixpath.basename(path) + ".rels"
        )
        targets = {
            h.get("ref"): links.get(v)
            for h in tree.findall(".//{*}hyperlink")
            for k, v in h.attrib.items()
            if k.endswith("}id")
        }
        rows = []
        for i, row in enumerate(tree.findall(".//{*}sheetData/{*}row"), 1):
            cells = {}
            for cell in row.findall("{*}c"):
                ref = cell.get("r", "")
                col = re.match("[A-Z]{1,3}", ref)
                if not col or cell.find("{*}f") is not None:
                    continue
                index = 0
                for c in col[0]:
                    index = index * 26 + ord(c) - 64
                if index > 100:
                    continue
                value = cell.findtext("{*}v") or ""
                if cell.get("t") == "s":
                    value = shared[int(value)]
                if cell.get("t") == "inlineStr":
                    value = content(cell)
                if (
                    targets.get(ref, "")
                    and not value.startswith("https://")
                    and value.lower()
                    in ("сайт", "ссылка", "перейти", "link", "website", "")
                ):
                    value = targets[ref]
                cells[index] = value.strip()
            if len(rows) > MAX_ROWS + 30:
                raise ValueError
            if any(cells.values()):
                rows.append(
                    (
                        int(row.get("r", i)),
                        [cells.get(n, "") for n in range(1, max(cells) + 1)],
                    )
                )
        yield sheet.attrib["name"], rows


def office(data, kind, *, ordered=False):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = archive.infolist()
        if (
            len(files) > 500
            or sum(f.file_size for f in files) > 16_000_000
            or any(
                f.flag_bits & 1 or f.filename.lower().endswith("vbaproject.bin")
                for f in files
            )
        ):
            raise ValueError
        if kind == "xlsx":
            yield from xlsx(archive)
        else:
            body = xml(archive, "word/document.xml").find("{*}body")
            paragraphs = []
            for n, node in enumerate(body, 1):
                if node.tag.endswith("}tbl"):
                    rows = [
                        (i, [content(c) for c in row.findall("{*}tc")])
                        for i, row in enumerate(node.findall("{*}tr"), 1)
                    ]
                    if ordered:
                        paragraphs.extend((n, cells) for _, cells in rows)
                    else:
                        yield f"Таблица {n}", rows
                elif node.tag.endswith("}p"):
                    paragraphs.append((n, [content(node)]))
            yield "Word", paragraphs


def sheets(data, kind):
    if kind in ("xlsx", "docx"):
        yield from office(data, kind)
        return
    if kind == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError
        text = pdf_text(data)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251")
        if "\0" in text:
            raise ValueError
    if text.count("\n") > 10000 or text.count("\r") > 10000:
        raise ValueError
    if kind == "csv":
        header = text.splitlines()[0]
        sep = max(",;\t", key=header.count)
        yield (
            "CSV",
            list(
                enumerate(csv.reader(io.StringIO(text), delimiter=sep, strict=True), 1)
            ),
        )
    else:
        yield (
            kind.upper(),
            [(i, [line.strip()]) for i, line in enumerate(text.splitlines(), 1)],
        )


def fields(rows):
    for index, (_, cells) in enumerate(rows[:30]):
        keys = [FIELDS.get(c.strip().casefold()) for c in cells]
        if "title" in keys and (len(cells) > 1 or index == 0):
            for row, values in rows[index + 1 :]:
                if any(values):
                    yield (
                        row,
                        {k: v.strip() for k, v in zip(keys, values) if k and v.strip()},
                    )
            return
    # Lists and labelled blocks. Only recognise a title with explicit context.
    block = {}
    first = 0
    for row, cells in rows:
        line = " ".join(cells).strip()
        label, _, value = line.partition(":")
        field = FIELDS.get(label.casefold().strip())
        if field and value.strip():
            if field == "title" and block:
                yield first, block
                block = {}
            if not block:
                first = row
            block[field] = value.strip()
        elif block and (not line or line.startswith("https://")):
            if line:
                block["website"] = line
            yield first, block
            block = {}
        elif (
            len(line) <= 500
            and re.search(r"\b20\d\d\b", line)
            and not re.match(r"^https?://", line)
        ):
            if block:
                yield first, block
            parts = re.split(
                r"\s*[|;\t]\s*|\s+[—–-]\s+", re.sub(r"^(?:\d+[.)]|[-•])\s+", "", line)
            )
            link = re.search(r"https://[^\s|;]+", line)
            first = row
            block = {"title": parts[0].split("https://")[0].strip()}
            if link:
                block["website"] = link[0]
            for part in parts[1:]:
                if re.fullmatch(r"20\d\d", part):
                    block["year"] = part
                elif re.fullmatch(r"\d{1,2}\.\d{1,2}\.20\d\d|20\d\d-\d\d-\d\d", part):
                    block["dateRaw"] = part
                elif not part.startswith("http"):
                    block.setdefault("city", part)
    if block:
        yield first, block


def parse_file(data, kind):
    result = []
    for sheet, rows in sheets(data, kind):
        for row, item in fields(rows):
            if len(result) >= MAX_ROWS or any(len(v) > 4000 for v in item.values()):
                raise ValueError
            if not 1 <= row <= 1048576 or len(sheet) > 200:
                raise ValueError
            item["sourceRef"] = {"sheet": sheet, "row": row}
            date = item.get("dateRaw", "")
            if re.fullmatch(r"\d{5}(?:\.0+)?", date):
                date = (
                    (datetime(1899, 12, 30) + timedelta(days=int(float(date))))
                    .date()
                    .isoformat()
                )
            for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
                try:
                    parsed = datetime.strptime(date, fmt)
                except ValueError:
                    continue
                item.setdefault("year", str(parsed.year))
                if str(parsed.year) == item["year"]:
                    item.update(month=MONTHS[parsed.month - 1], dateRaw=str(parsed.day))
                else:
                    item["year"] = "conflict"
                break
            if re.fullmatch(
                r"\d{1,2}\.\d{1,2}\.20\d\d|20\d\d-\d\d-\d\d", item.get("dateRaw", "")
            ):
                item["error"] = "Некорректная дата или расхождение с годом"
            item.setdefault("dateRaw", "")
            result.append(item)
    return result
