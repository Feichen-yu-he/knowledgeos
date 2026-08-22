#!/usr/bin/env python3
"""Generate byte-stable synthetic Sprint 2 data-engineering fixtures."""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pymupdf as fitz
from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw
from pptx import Presentation

ORGANIZATION = "华东示例制造有限公司"
POLICY_CODE = "EVAL-POLICY-2026"
DEVICE = "ZX-900"
FIXED_TIME = datetime(2026, 1, 1, tzinfo=UTC)
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
CORE_TIME = b"2026-01-01T00:00:00Z"

MARKDOWN = f"""# {ORGANIZATION}设备维护规程

- S2-A01 文档编号：{POLICY_CODE}
- S2-A02 适用设备：{DEVICE}

## 温度阈值

S2-A03 {DEVICE} 高温告警阈值为 70°C。
S2-A04 恢复运行前需将温度降至 55°C 以下。

## 处置步骤

S2-A05 第一步：停止设备并切断动力。
S2-A06 第二步：记录告警代码 ZX9-TEMP-HIGH。
S2-A07 第三步：由两名授权人员复核。

## 质量与存档

S2-A08 表单必须包含设备号、日期和复核人。
S2-A09 质量分数范围为 0.00 至 1.00。
S2-A10 同一文档家族内保留版本关系。
S2-A11 父块仅用于上下文扩展，不参与直接检索。
S2-A12 扫描件需要 OCR；OCR 不可用时不得生成 Chunk。
"""

PLAIN_TEXT = MARKDOWN.replace("# ", "").replace("## ", "")


def _pdf_bytes(pages: list[list[str]]) -> bytes:
    document = fitz.open()
    try:
        for lines in pages:
            page = document.new_page(width=595, height=842)
            point = fitz.Point(54, 72)
            for line in lines:
                page.insert_text(point, line, fontname="china-s", fontsize=10)
                point.y += 22
        document.set_metadata({})
        return document.tobytes(
            garbage=4,
            clean=True,
            deflate=True,
            no_new_id=True,
        )
    finally:
        document.close()


def _scanned_pdf_bytes() -> bytes:
    image = Image.new("RGB", (1200, 700), "white")
    draw = ImageDraw.Draw(image)
    draw.text((80, 90), f"{POLICY_CODE} / {DEVICE}", fill="black")
    draw.text((80, 180), "S2-A12 OCR REQUIRED - NO TEXT LAYER", fill="black")
    png = io.BytesIO()
    image.save(png, format="PNG", compress_level=9, optimize=False)
    document = fitz.open()
    try:
        page = document.new_page(width=600, height=350)
        page.insert_image(page.rect, stream=png.getvalue())
        document.set_metadata({})
        return document.tobytes(
            garbage=4,
            clean=True,
            deflate=True,
            no_new_id=True,
        )
    finally:
        document.close()


def _normalize_zip(path: Path) -> None:
    with zipfile.ZipFile(path) as source:
        members = []
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "docProps/core.xml":
                data = re.sub(
                    rb"(<dcterms:(?:created|modified)[^>]*>)[^<]*(</dcterms:(?:created|modified)>)",
                    rb"\g<1>" + CORE_TIME + rb"\g<2>",
                    data,
                )
            members.append((info.filename, data, info.external_attr))
    buffer = io.BytesIO()
    with zipfile.ZipFile(
        buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
        strict_timestamps=True,
    ) as target:
        for name, data, external_attr in sorted(members):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = external_attr
            info.create_system = 0
            target.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    path.write_bytes(buffer.getvalue())


def _write_docx(path: Path) -> None:
    document = Document()
    document.core_properties.author = ORGANIZATION
    document.core_properties.title = POLICY_CODE
    document.core_properties.created = FIXED_TIME
    document.core_properties.modified = FIXED_TIME
    document.add_heading(f"{POLICY_CODE} / {DEVICE}", level=1)
    for line in MARKDOWN.splitlines():
        normalized = line.removeprefix("- ")
        if normalized.startswith("S2-"):
            document.add_paragraph(normalized)
    document.save(path)
    _normalize_zip(path)


def _write_xlsx(path: Path) -> None:
    workbook = Workbook()
    workbook.properties.creator = ORGANIZATION
    workbook.properties.title = POLICY_CODE
    workbook.properties.created = FIXED_TIME
    workbook.properties.modified = FIXED_TIME
    sheet = workbook.active
    sheet.title = "maintenance"
    sheet.append(["anchor", "device", "rule"])
    sheet.append(["S2-A03", DEVICE, "70°C high temperature alarm"])
    sheet.append(["S2-A04", DEVICE, "55°C recovery threshold"])
    sheet.append(["S2-A08", DEVICE, "device, date, reviewer required"])
    workbook.calculation.fullCalcOnLoad = False
    workbook.calculation.forceFullCalc = False
    workbook.calculation.calcMode = "manual"
    workbook.save(path)
    _normalize_zip(path)


def _write_pptx(path: Path) -> None:
    presentation = Presentation()
    presentation.core_properties.author = ORGANIZATION
    presentation.core_properties.title = POLICY_CODE
    presentation.core_properties.created = FIXED_TIME
    presentation.core_properties.modified = FIXED_TIME
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = f"{POLICY_CODE} / {DEVICE}"
    slide.placeholders[
        1
    ].text = "S2-A05 stop power\nS2-A06 record ZX9-TEMP-HIGH\nS2-A07 dual review"
    presentation.save(path)
    _normalize_zip(path)


def _fixture_bytes(directory: Path) -> dict[str, bytes]:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "source-policy.docx").touch()
    _write_docx(directory / "source-policy.docx")
    (directory / "source-policy.xlsx").touch()
    _write_xlsx(directory / "source-policy.xlsx")
    (directory / "source-policy.pptx").touch()
    _write_pptx(directory / "source-policy.pptx")
    csv_buffer = io.StringIO(newline="")
    writer = csv.writer(csv_buffer, lineterminator="\n")
    writer.writerow(["anchor", "device", "temperature_c", "rule"])
    writer.writerow(["S2-A03", DEVICE, "70", "high-temperature alarm"])
    writer.writerow(["S2-A04", DEVICE, "55", "recovery threshold"])
    return {
        "source-policy.md": MARKDOWN.encode(),
        "source-policy.txt": PLAIN_TEXT.encode(),
        "source-policy.csv": csv_buffer.getvalue().encode(),
        "source-policy.pdf": _pdf_bytes(
            [
                [f"S2-A01 {POLICY_CODE}", f"S2-A02 {DEVICE}", "S2-A03 alarm 70 C"],
                ["S2-A05 stop power", "S2-A06 ZX9-TEMP-HIGH", "S2-A07 dual review"],
            ]
        ),
        "cross-page-table.pdf": _pdf_bytes(
            [
                ["S2-A08 TABLE START", "device | threshold", f"{DEVICE} | 70 C"],
                ["S2-A08 TABLE CONTINUED", "field | required", "reviewer | yes"],
            ]
        ),
        "source-policy.docx": (directory / "source-policy.docx").read_bytes(),
        "source-policy.xlsx": (directory / "source-policy.xlsx").read_bytes(),
        "source-policy.pptx": (directory / "source-policy.pptx").read_bytes(),
        "scanned-policy.pdf": _scanned_pdf_bytes(),
    }


def generate(output: Path, *, replace: bool = False) -> tuple[str, ...]:
    with tempfile.TemporaryDirectory() as temporary:
        generated = _fixture_bytes(Path(temporary))
    conflicts = [
        name
        for name, data in generated.items()
        if (output / name).exists() and (output / name).read_bytes() != data
    ]
    if conflicts and not replace:
        rendered = ", ".join(sorted(conflicts))
        raise ValueError(f"existing fixture bytes differ ({rendered}); rerun with --replace")
    output.mkdir(parents=True, exist_ok=True)
    for name, data in generated.items():
        target = output / name
        temporary_target = target.with_suffix(target.suffix + ".tmp")
        temporary_target.write_bytes(data)
        temporary_target.replace(target)
    return tuple(sorted(generated))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    try:
        names = generate(args.output.resolve(), replace=args.replace)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Generated {len(names)} Sprint 2 fixtures in {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
