#!/usr/bin/env python3
"""
Create a vector-preserving dark PDF for Apple Preview.

This avoids rasterizing pages. It adds a black page background and rewrites
common PDF color-setting operators so black vector text becomes white vector
text. Existing annotations remain attached to the PDF.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Theme:
    background: Decimal
    foreground: Decimal

    def map(self, value: object) -> Decimal:
        value = clamp01(value)
        return (self.background + (self.foreground - self.background) * value).normalize()


def cmyk_to_inverted_rgb(operands: list[object], theme: Theme) -> list[Decimal]:
    c, m, y, k = (clamp01(item) for item in operands)
    # Approximate CMYK -> RGB, then invert. This maps rich/standard black to
    # white, and white paper fills to black.
    return [
        theme.map(min(Decimal("1"), c + k)),
        theme.map(min(Decimal("1"), m + k)),
        theme.map(min(Decimal("1"), y + k)),
    ]


def rewritten_instruction(instruction: object, theme: Theme) -> object:
    if isinstance(instruction, pikepdf.ContentStreamInlineImage):
        return instruction

    operator = str(instruction.operator)
    operands = list(instruction.operands)

    if operator in {"g", "G"} and len(operands) == 1:
        return [theme.map(invert_unit(operands[0]))], Operator(operator)

    if operator in {"rg", "RG"} and len(operands) == 3:
        return [theme.map(invert_unit(item)) for item in operands], Operator(operator)

    if operator == "k" and len(operands) == 4:
        return cmyk_to_inverted_rgb(operands, theme), Operator("rg")

    if operator == "K" and len(operands) == 4:
        return cmyk_to_inverted_rgb(operands, theme), Operator("RG")

    if operator in {"sc", "SC", "scn", "SCN"}:
        rewritten = [
            theme.map(invert_unit(item))
            if isinstance(item, (int, float, Decimal))
            else item
            for item in operands
        ]
        return rewritten, Operator(operator)

    return operands, Operator(operator)


def rewrite_content_stream(stream_or_page: object, theme: Theme) -> bytes:
    instructions = pikepdf.parse_content_stream(stream_or_page)
    rewritten = [rewritten_instruction(item, theme) for item in instructions]
    return pikepdf.unparse_content_stream(rewritten)


def page_box(page: pikepdf.Page) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    box = page.obj.get("/CropBox", page.obj.get("/MediaBox"))
    if box is None or len(box) != 4:
        raise ValueError("Page is missing a valid CropBox/MediaBox")

    llx, lly, urx, ury = (number(item) for item in box)
    return llx, lly, urx - llx, ury - lly


def dark_background(page: pikepdf.Page, theme: Theme) -> bytes:
    llx, lly, width, height = page_box(page)
    background = theme.background.normalize()
    return (
        f"q\n{background} {background} {background} rg\n"
        f"{llx} {lly} {width} {height} re\nf\nQ\n"
    ).encode("ascii")


def rewrite_form_xobjects(
    resources: object,
    seen: set[tuple[int, int]],
    theme: Theme,
) -> None:
    if not resources or "/XObject" not in resources:
        return

    for xobject in resources["/XObject"].values():
        objgen = getattr(xobject, "objgen", None)
        if objgen in seen:
            continue
        if objgen is not None:
            seen.add(objgen)

        if xobject.get("/Subtype") == "/Form":
            xobject.write(rewrite_content_stream(xobject, theme))
            rewrite_form_xobjects(xobject.get("/Resources"), seen, theme)


def convert(input_pdf: Path, output_pdf: Path, theme: Theme) -> None:
    with pikepdf.open(input_pdf, allow_overwriting_input=False) as pdf:
        seen_xobjects: set[tuple[int, int]] = set()
        for index, page in enumerate(pdf.pages, 1):
            try:
                rewrite_form_xobjects(page.obj.get("/Resources"), seen_xobjects, theme)
                content = dark_background(page, theme) + rewrite_content_stream(page, theme)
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
    parser.add_argument(
        "--background-gray",
        type=Decimal,
        default=Decimal("0.10"),
        help="Dark page background from 0.0 black to 1.0 white",
    )
    parser.add_argument(
        "--foreground-gray",
        type=Decimal,
        default=Decimal("0.96"),
        help="Light text target from 0.0 black to 1.0 white",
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
    if not Decimal("0") <= args.background_gray <= Decimal("1"):
        print("--background-gray must be between 0 and 1", file=sys.stderr)
        return 2
    if not Decimal("0") <= args.foreground_gray <= Decimal("1"):
        print("--foreground-gray must be between 0 and 1", file=sys.stderr)
        return 2
    if args.background_gray >= args.foreground_gray:
        print("--background-gray must be lower than --foreground-gray", file=sys.stderr)
        return 2

    convert(
        input_pdf,
        output_pdf,
        Theme(
            background=args.background_gray,
            foreground=args.foreground_gray,
        ),
    )
    print(output_pdf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
