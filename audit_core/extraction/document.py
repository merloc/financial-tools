"""Local PDF/DOCX/DOC extraction with page-level provenance."""
from __future__ import annotations

import shutil
import re
import subprocess
import tempfile
import os
from functools import lru_cache
from pathlib import Path

import pymupdf as fitz
from docx import Document
from docx.table import Table

from .amounts import amount_tokens
from .methods import DOCX, OCR_FAILED, OCR_UNAVAILABLE, PDF_OCR, PDF_TEXT, REGION_OCR


def _data_amounts(text):
    return [token for line in str(text or "").splitlines()
            if not re.fullmatch(r"\s*20\d{2}\s*年?(?:度|末|初)?\s*", line)
            and not re.search(r"(?:单位|單位)\s*[:：]", line)
            for token in amount_tokens(line)]


def _pdf_blocks(page):
    data = page.get_text("dict", sort=True)
    blocks, words = [], []
    for block_index, block in enumerate(data.get("blocks", [])):
        if block.get("type") != 0:
            continue
        block_text = []
        for line_index, line in enumerate(block.get("lines", [])):
            spans = line.get("spans", [])
            text = "".join(span.get("text", "") for span in spans)
            if text:
                block_text.append(text)
            for span_index, span in enumerate(spans):
                if span.get("text"):
                    words.append({
                        "text": span["text"], "bbox": span.get("bbox"),
                        "block": block_index, "line": line_index, "span": span_index,
                    })
        if block_text:
            blocks.append({"id": f"b{block_index}", "bbox": block.get("bbox"), "text": "\n".join(block_text)})
    return blocks, words


@lru_cache(maxsize=1)
def tesseract_runtime():
    executable = shutil.which("tesseract")
    if not executable:
        candidates = []
        if os.environ.get("ProgramFiles"):
            candidates.append(Path(os.environ["ProgramFiles"]) / "Tesseract-OCR" / "tesseract.exe")
        if os.environ.get("LOCALAPPDATA"):
            candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Tesseract-OCR" / "tesseract.exe")
        for candidate in candidates:
            if candidate.is_file():
                executable = str(candidate)
                break
    if not executable:
        return None, None, set()
    executable = str(Path(executable).resolve())
    data_dirs = [os.environ.get("TESSDATA_PREFIX"),
                 str(Path(os.environ["LOCALAPPDATA"]) / "AnnualCheckWorkbench" / "tessdata") if os.environ.get("LOCALAPPDATA") else None,
                 str(Path(executable).parent / "tessdata")]
    data_dir = next((Path(directory) for directory in data_dirs if directory and Path(directory).is_dir()
                     and any(Path(directory).glob("*.traineddata"))
                     and (Path(directory) / "configs" / "tsv").is_file()), None)
    languages = {path.stem for path in data_dir.glob("*.traineddata")} if data_dir else set()
    return executable, str(data_dir) if data_dir else None, languages


def _ocr_language(hint, languages):
    simplified = sum(hint.count(char) for char in "资产负债现币损权益营综总额应证计单报预录国")
    traditional = sum(hint.count(char) for char in "資產負債現幣損權益營綜總額應證計單報預錄國")
    if "chi_sim" in languages and "chi_tra" in languages:
        chinese = "chi_tra" if traditional > simplified else "chi_sim" if simplified > traditional else "chi_sim+chi_tra"
    elif "chi_tra" in languages:
        chinese = "chi_tra"
    elif "chi_sim" in languages:
        chinese = "chi_sim"
    else:
        chinese = ""
    return "+".join(filter(None, (chinese, "eng" if "eng" in languages else "")))


def _ocr_page(page, language=None, hint="", clip=None):
    executable, data_dir, languages = tesseract_runtime()
    if not executable or not data_dir:
        return None, 0.0, OCR_UNAVAILABLE, []
    language = language or _ocr_language(hint, languages)
    if not language:
        return None, 0.0, "ocr-unavailable", []
    pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False, clip=clip)
    try:
        process = subprocess.run(
            [executable, "stdin", "stdout", "--tessdata-dir", data_dir, "-l", language, "tsv"],
            input=pixmap.tobytes("png"), capture_output=True, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, 0.0, OCR_FAILED, []
    if process.returncode:
        return None, 0.0, "ocr-failed", []
    lines = process.stdout.decode("utf-8", errors="replace").splitlines()
    words, text = [], {}
    scores = []
    for line in lines[1:]:
        fields = line.split("\t", 11)
        if len(fields) != 12 or not fields[11].strip():
            continue
        try:
            score = float(fields[10]) / 100
        except ValueError:
            score = 0
        scores.append(score)
        x, y, w, h = map(int, fields[6:10])
        key = tuple(fields[2:5])
        text.setdefault(key, []).append(fields[11])
        offset_x, offset_y = (clip.x0, clip.y0) if clip is not None else (0, 0)
        words.append({"text": fields[11], "bbox": [offset_x + x / 2, offset_y + y / 2,
                                                         offset_x + (x + w) / 2, offset_y + (y + h) / 2],
                      "block": fields[2], "line": key, "confidence": score})
    confidence = sum(scores) / len(scores) if scores else 0.0
    return "\n".join(" ".join(tokens) for tokens in text.values()), confidence, PDF_OCR, words


def image_table_regions(blocks, page_rect):
    """Locate large image blocks that are not sufficiently covered by text."""
    area = page_rect.width * page_rect.height
    text_blocks = [block for block in blocks if block.get("type") == 0]
    regions = []
    for block in blocks:
        if block.get("type") != 1:
            continue
        rect = fitz.Rect(block["bbox"])
        if rect.is_empty or rect.get_area() < area * 0.12:
            continue
        overlapping_text = sum(
            len("".join(span.get("text", "") for line in text.get("lines", []) for span in line.get("spans", [])))
            for text in text_blocks if fitz.Rect(text["bbox"]).intersects(rect)
        )
        if overlapping_text < 20:
            regions.append(rect)
    return regions


def _visual_tables(page):
    """Cheap line-grid evidence; no rendering or full-page OCR required."""
    horizontal, vertical = [], []
    for drawing in page.get_drawings():
        for item in drawing.get("items", []):
            if item[0] != "l":
                continue
            a, b = item[1:3]
            if abs(a.y - b.y) < 2 and abs(a.x - b.x) > 80:
                horizontal.append((a.x, a.y, b.x))
            elif abs(a.x - b.x) < 2 and abs(a.y - b.y) > 20:
                vertical.append((a.x, a.y, b.y))
    return [{"horizontal": len(horizontal), "vertical": len(vertical)}] if len(horizontal) >= 3 and len(vertical) >= 2 else []


def extract_pdf(path: Path):
    pages = []
    with fitz.open(path) as document:
        for index, page in enumerate(document):
            text = page.get_text("text", sort=True)
            raw = page.get_text("text", sort=False)
            blocks, words = _pdf_blocks(page)
            method, confidence = PDF_TEXT, 0.9
            ocr_regions = []
            if len("".join(text.split())) < 30 or text.count("\ufffd") > max(3, len(text) // 20):
                ocr_text, ocr_confidence, ocr_method, ocr_words = _ocr_page(page, hint=text)
                if ocr_text and len(ocr_text.strip()) >= len(text.strip()):
                    text, confidence, method = ocr_text, ocr_confidence, ocr_method
                    raw, words, blocks = ocr_text, ocr_words, []
                elif len("".join(text.split())) < 30:
                    method, confidence = "unreadable", 0.0
            else:
                for region in image_table_regions(page.get_text("dict").get("blocks", []), page.rect):
                    ocr_text, ocr_confidence, ocr_method, ocr_words = _ocr_page(page, clip=region)
                    ocr_regions.append({"bbox": list(region), "method": ocr_method,
                                        "confidence": round(ocr_confidence, 3),
                                        "characters": len(ocr_text or "")})
                    if ocr_text and ocr_confidence >= 0.8:
                        text += "\n" + ocr_text
                        raw += "\n" + ocr_text
                        words.extend(ocr_words)
                        method = "pdf-text+region-ocr"
                        confidence = min(confidence, ocr_confidence)
            pages.append({
                "page": index + 1, "text": text, "raw": raw,
                "confidence": round(confidence, 3), "method": method,
                "blocks": blocks, "words": words, "ocr_regions": ocr_regions,
                "width": page.rect.width, "height": page.rect.height,
                "visual_tables": _visual_tables(page), "source_version": "pymupdf",
            })
    return pages


def extract_docx(path: Path):
    document = Document(path)
    nodes = []
    paragraph_index = table_index = 0
    for block in document.iter_inner_content():
        if not isinstance(block, Table):
            paragraph = block
            if not paragraph.text.strip():
                paragraph_index += 1
                continue
            nodes.append({
                "page": None, "location": f"paragraph:{paragraph_index}",
                "text": paragraph.text, "raw": paragraph.text,
                "confidence": 0.8, "method": DOCX,
                "blocks": [], "words": [], "node_type": "paragraph", "source_version": "python-docx",
            })
            paragraph_index += 1
            continue
        for row_index, row in enumerate(block.rows):
            values = [cell.text.strip() for cell in row.cells]
            if not any(values):
                continue
            text = " | ".join(values)
            nodes.append({
                "page": None, "location": f"table:{table_index}/row:{row_index}",
                "text": text, "raw": text, "confidence": 0.8, "method": DOCX,
                "blocks": [], "words": [], "cells": values,
                "table_index": table_index, "row_index": row_index,
                "node_type": "table_row", "source_version": "python-docx",
            })
        table_index += 1
    return nodes


def extract_document(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_pdf(path)
    if suffix == ".docx":
        return extract_docx(path)
    if suffix == ".doc":
        office = shutil.which("soffice") or shutil.which("libreoffice")
        if not office:
            raise RuntimeError("DOC 转换需要安装 LibreOffice 并将 soffice 加入 PATH")
        with tempfile.TemporaryDirectory(prefix="annual-report-doc-") as directory:
            output = Path(directory)
            process = subprocess.run([office, "--headless", "--convert-to", "docx", "--outdir", str(output), str(path)], capture_output=True, timeout=120)
            converted = output / (path.stem + ".docx")
            if process.returncode or not converted.exists():
                raise RuntimeError("DOC 转换失败: " + process.stderr.decode(errors="replace")[:300])
            return extract_docx(converted)
    raise ValueError("仅支持 PDF、DOCX、DOC")


def recover_regions(path: Path, pages, candidates, max_attempts=3):
    """Try OCR only for suspect PDF candidates, preserving both source versions."""
    if Path(path).suffix.lower() != ".pdf":
        return
    targets = [candidate for candidate in candidates if candidate.page and candidate.issues]
    if not targets:
        return
    with fitz.open(path) as document:
        for candidate in targets[:max_attempts]:
            page_data = next((item for item in pages if item.get("page") == candidate.page), None)
            if page_data is None:
                continue
            ocr_text, confidence, method, words = _ocr_page(document[candidate.page - 1], hint=page_data.get("raw", ""))
            candidate.recovery = {"method": method, "attempts": 1, "confidence": round(confidence, 3),
                                  "original_numeric_tokens": len(_data_amounts(page_data.get("raw", ""))),
                                  "ocr_numeric_tokens": len(_data_amounts(ocr_text or ""))}
            if not ocr_text:
                candidate.issues.append(method)
                continue
            page_data["ocr_alternative"] = {"text": ocr_text, "confidence": round(confidence, 3), "words": words}
            original_numbers = _data_amounts(page_data.get("raw", ""))
            ocr_numbers = _data_amounts(ocr_text)
            if original_numbers and ocr_numbers and not set(original_numbers).issubset(set(ocr_numbers)):
                candidate.issues.append("source_conflict")
                page_data["ocr_conflicts"] = True
                continue
            original_labels = len(re.findall(r"[\u3400-\u9fff]", page_data.get("raw", "")))
            ocr_labels = len(re.findall(r"[\u3400-\u9fff]", ocr_text))
            candidate.recovery["original_cjk_characters"] = original_labels
            candidate.recovery["ocr_cjk_characters"] = ocr_labels
            if len(ocr_numbers) > len(original_numbers) and confidence >= 0.5 and ocr_labels >= max(2, original_labels // 2):
                page_data["original_text"] = page_data.get("text", "")
                page_data["text"] = ocr_text
                page_data["raw"] = ocr_text
                page_data["words"] = words
                page_data["method"] = REGION_OCR
                page_data["confidence"] = round(confidence, 3)
                candidate.method = REGION_OCR
                candidate.recovery["accepted"] = True
            else:
                candidate.recovery["accepted"] = False
    for candidate in targets[max_attempts:]:
        candidate.issues.append("processing_budget_exhausted")
