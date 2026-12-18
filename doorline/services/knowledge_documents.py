import re
from io import BytesIO
from pathlib import PurePath
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_DOCUMENT_BYTES = 5_000_000
MAX_ARTICLE_CHARS = 60000
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def word_paragraphs(content):
    with ZipFile(BytesIO(content)) as document:
        part = document.getinfo("word/document.xml")
        if part.file_size > 12_000_000:
            raise ValueError("The Word document is too large after extraction.")
        xml = document.read(part)
    if b"<!DOCTYPE" in xml.upper():
        raise ValueError("This Word document contains unsupported XML.")
    root = ElementTree.fromstring(xml)
    for paragraph in root.iter(WORD_NS + "p"):
        yield "".join(node.text or "" for node in paragraph.iter(WORD_NS + "t"))


def pdf_pages(content):
    pdf = PdfReader(BytesIO(content))
    if pdf.is_encrypted:
        raise ValueError("Upload a PDF without password protection.")
    if len(pdf.pages) > 100:
        raise ValueError("Import up to 100 PDF pages at a time.")
    for page in pdf.pages:
        yield page.extract_text() or ""


def extract_document(filename, content):
    extension = PurePath(filename).suffix.casefold()
    try:
        if extension == ".docx":
            parts = word_paragraphs(content)
        elif extension == ".pdf":
            parts = pdf_pages(content)
        elif extension == ".txt":
            encoding = "utf-16" if content.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            parts = (content.decode(encoding),)
        else:
            raise ValueError("Choose a .docx, .pdf, or .txt file.")
        paragraphs = []
        total = 0
        for part in parts:
            text = part.replace("\x00", "").strip()
            if text:
                total += len(text) + (2 if paragraphs else 0)
                if total > MAX_ARTICLE_CHARS:
                    raise ValueError("This document exceeds 60,000 characters. Split it into smaller articles.")
                paragraphs.append(text)
    except (BadZipFile, KeyError, ElementTree.ParseError, UnicodeError, PdfReadError) as error:
        raise ValueError("Couldn’t read this document. Check the file format and try again.") from error
    if not paragraphs:
        raise ValueError("This file has no extractable text. For a scanned PDF, use OCR before uploading.")
    title = PurePath(filename).stem.strip()[:120] or "Knowledge base article"
    return {"title": title, "body": "\n\n".join(paragraphs)}


def topic_words(topic):
    return list(dict.fromkeys(
        word.casefold() for word in re.findall(r"(?:[\u0B80-\u0BFF]+|[^\W_]+)", topic)
        if len(word) > 2 and word.casefold() not in {"the", "and", "what", "how", "can", "for", "with"}
    ))[:8]


def relevant_passages(articles, words):
    ranked = []
    for article in articles:
        body = article["body"]
        title = article.get("title", "").casefold()
        for offset in range(0, len(body), 950):
            chunk = body[offset:offset + 1200].strip()
            searchable = chunk.casefold()
            body_hits = sum(word in searchable for word in words)
            title_hits = sum(word in title for word in words)
            if chunk and (body_hits or (offset == 0 and title_hits)):
                ranked.append((body_hits * 2 + title_hits, {"title": article.get("title", ""), "body": chunk}))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return [passage for _, passage in ranked[:4]]
