from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

SUPPORTED_EXTENSIONS = {".txt", ".md", ".docx"}

_DOCX_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _load_docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as docx:
            xml_bytes = docx.read("word/document.xml")
    except KeyError as exc:
        raise ValueError("Invalid docx: missing word/document.xml") from exc
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid docx: not a zip file") from exc

    root = ET.fromstring(xml_bytes)
    paragraphs = []
    for para in root.iter(f"{_DOCX_NAMESPACE}p"):
        parts = []
        for node in para.iter():
            tag = node.tag
            if tag == f"{_DOCX_NAMESPACE}t" and node.text:
                parts.append(node.text)
            elif tag == f"{_DOCX_NAMESPACE}tab":
                parts.append("\t")
            elif tag == f"{_DOCX_NAMESPACE}br":
                parts.append("\n")
            elif tag == f"{_DOCX_NAMESPACE}cr":
                parts.append("\n")
        text = "".join(parts)
        if text:
            paragraphs.append(text)

    return "\n".join(paragraphs)


def load_text(source_path: str) -> str:
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"Source file not found: {source_path}")
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {path.suffix}")
    if suffix == ".docx":
        return _load_docx_text(path)
    return path.read_text(encoding="utf-8", errors="replace")
