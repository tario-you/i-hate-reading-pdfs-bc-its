#!/usr/bin/env python3
"""
Create a vector-preserving dark PDF for Apple Preview.

This avoids rasterizing pages. It adds a black page background and rewrites
common PDF color-setting operators so black vector text becomes white vector
text. Existing annotations remain attached to the PDF.
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import sys

import pikepdf
from pikepdf import Operator


def default_output(input_pdf: Path) -> Path:
    return input_pdf.with_name(f"{input_pdf.stem}.vector-dark{input_pdf.suffix}")


def number(value: object) -> Decimal:
    return Decimal(str(float(value))).quantize(Decimal("0.000001")).normalize()


def clamp01(value: object) -> Decimal:
    value = number(value)
    if value < 0:
        return Decimal("0")
    if value > 1:
        return Decimal("1")
    return value


def invert_unit(value: object) -> Decimal:
    return Decimal("1") - clamp01(value)


def cmyk_to_inverted_rgb(operands: list[object]) -> list[Decimal]:
    c, m, y, k = (clamp01(item) for item in operands)
    # Approximate CMYK -> RGB, then invert. This maps rich/standard black to
    # white, and white paper fills to black.
    return [
        min(Decimal("1"), c + k),
        min(Decimal("1"), m + k),
        min(Decimal("1"), y + k),
    ]


def rewritten_instruction(instruction: object) -> object:
    if isinstance(instruction, pikepdf.ContentStreamInlineImage):
        return instruction

    operator = str(instruction.operator)
    operands = list(instruction.operands)

    if operator in {"g", "G"} and len(operands) == 1:
        return [invert_unit(operands[0])], Operator(operator)

    if operator in {"rg", "RG"} and len(operands) == 3:
        return [invert_unit(item) for item in operands], Operator(operator)

    if operator == "k" and len(operands) == 4:
        return cmyk_to_inverted_rgb(operands), Operator("rg")

    if operator == "K" and len(operands) == 4:
        return cmyk_to_inverted_rgb(operands), Operator("RG")

    if operator in {"sc", "SC", "scn", "SCN"}:
        rewritten = [
            invert_unit(item) if isinstance(item, (int, float, Decimal)) else item
            for item in operands
        ]
        return rewritten, Operator(operator)

    return operands, Operator(operator)


def rewrite_content_stream(stream_or_page: object) -> bytes:
    instructions = pikepdf.parse_content_stream(stream_or_page)
    rewritten = [rewritten_instruction(item) for item in instructions]
    return pikepdf.unparse_content_stream(rewritten)


def page_box(page: pikepdf.Page) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    box = page.obj.get("/CropBox", page.obj.get("/MediaBox"))
    if box is None or len(box) != 4:
        raise ValueError("Page is missing a valid CropBox/MediaBox")

    llx, lly, urx, ury = (number(item) for item in box)
    return llx, lly, urx - llx, ury - lly


def black_background(page: pikepdf.Page) -> bytes:
    llx, lly, width, height = page_box(page)
    return f"q\n0 0 0 rg\n{llx} {lly} {width} {height} re\nf\nQ\n".encode("ascii")


def rewrite_form_xobjects(resources: object, seen: set[tuple[int, int]]) -> None:
    if not resources or "/XObject" not in resources:
        return

    for xobject in resources["/XObject"].values():
        objgen = getattr(xobject, "objgen", None)
        if objgen in seen:
            continue
        if objgen is not None:
            seen.add(objgen)

        if xobject.get("/Subtype") == "/Form":
            xobject.write(rewrite_content_stream(xobject))
            rewrite_form_xobjects(xobject.get("/Resources"), seen)


def convert(input_pdf: Path, output_pdf: Path) -> None:
    with pikepdf.open(input_pdf, allow_overwriting_input=False) as pdf:
        seen_xobjects: set[tuple[int, int]] = set()
        for index, page in enumerate(pdf.pages, 1):
            try:
                rewrite_form_xobjects(page.obj.get("/Resources"), seen_xobjects)
                content = black_background(page) + rewrite_content_stream(page)
                page.obj["/Contents"] = pdf.make_stream(content)
            except Exception as exc:
                raise RuntimeError(f"Failed to rewrite page {index}") from exc

        pdf.save(output_pdf, min_version="1.4")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Invert PDF colors while preserving vector text."
    )
    parser.add_argument("input", type=Path, help="PDF to convert")
    parser.add_argument(
        "output",
        nargs="?",
        type=Path,
        help="Output PDF path. Defaults to '<input>.vector-dark.pdf'.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_pdf = args.input.expanduser().resolve()
    output_pdf = (args.output or default_output(input_pdf)).expanduser().resolve()

    if not input_pdf.exists():
        print(f"Input PDF does not exist: {input_pdf}", file=sys.stderr)
        return 2
    if input_pdf.suffix.lower() != ".pdf":
        print(f"Input does not look like a PDF: {input_pdf}", file=sys.stderr)
        return 2
    if input_pdf == output_pdf:
        print("Refusing to overwrite the input PDF.", file=sys.stderr)
        return 2

    convert(input_pdf, output_pdf)
    print(output_pdf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
