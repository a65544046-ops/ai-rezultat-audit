#!/usr/bin/env python3
"""Конвертер Markdown → DOCX (заголовки, списки, таблицы, код) для документов переноса.

Использование: python3 tools/md_to_docx.py вход.md выход.docx
Требует python-docx (входит в зависимости DSH).
"""
from __future__ import annotations

import re
import sys

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt


def clean(text: str) -> str:
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return text.strip()


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    lines = open(src, encoding="utf-8").read().splitlines()
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(11)

    in_code = False
    table_lines: list[str] = []
    bullets: list[str] = []
    numbered: list[str] = []

    def flush_bullets() -> None:
        nonlocal bullets
        for b in bullets:
            p = doc.add_paragraph(clean(b), style="List Bullet")
            p.paragraph_format.space_after = Pt(2)
        bullets = []

    def flush_numbered() -> None:
        nonlocal numbered
        for n in numbered:
            doc.add_paragraph(clean(n), style="List Number")
        numbered = []

    def flush_table() -> None:
        nonlocal table_lines
        rows = [r for r in table_lines if not re.match(r"^\s*\|?[\s:\-|]+\|?\s*$", r)]
        if rows:
            cells = [[clean(c) for c in row.strip().strip("|").split("|")] for row in rows]
            cols = max(len(r) for r in cells)
            t = doc.add_table(rows=len(cells), cols=cols)
            t.style = "Table Grid"
            for i, row in enumerate(cells):
                for j in range(cols):
                    val = row[j] if j < len(row) else ""
                    cell = t.cell(i, j)
                    cell.text = val
                    if i == 0:
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
            doc.add_paragraph("")
        table_lines = []

    for raw in lines:
        line = raw.rstrip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            p = doc.add_paragraph(line)
            p.paragraph_format.space_after = Pt(0)
            for run in p.runs:
                run.font.name = "Menlo"
                run.font.size = Pt(9)
            continue
        if line.startswith("|"):
            table_lines.append(line)
            continue
        elif table_lines:
            flush_table()
        if re.match(r"^\s*[-*] ", line):
            bullets.append(re.sub(r"^\s*[-*] ", "", line))
            continue
        elif bullets:
            flush_bullets()
        if re.match(r"^\s*\d+\.\s", line):
            numbered.append(re.sub(r"^\s*\d+\.\s+", "", line))
            continue
        elif numbered:
            flush_numbered()
        if not line.strip():
            continue
        if line.startswith("# "):
            h = doc.add_heading(clean(line[2:]), level=0)
            for run in h.runs:
                run.font.name = "Times New Roman"
        elif line.startswith("## "):
            doc.add_heading(clean(line[3:]), level=1)
        elif line.startswith("### "):
            doc.add_heading(clean(line[4:]), level=2)
        elif line.startswith(">"):
            p = doc.add_paragraph(clean(line.lstrip("> ")))
            p.paragraph_format.left_indent = Pt(18)
            for run in p.runs:
                run.italic = True
        elif line.strip() in {"---", "***"}:
            doc.add_paragraph("_" * 40).alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            doc.add_paragraph(clean(line))
    flush_bullets()
    flush_numbered()
    flush_table()
    doc.save(dst)
    print("DOCX сохранён:", dst)


if __name__ == "__main__":
    main()
