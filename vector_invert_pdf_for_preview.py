#!/usr/bin/env python3
"""
Create a vector-preserving dark PDF for Apple Preview.

This avoids rasterizing pages. It adds a black page background and rewrites
common PDF color-setting operators so black vector text becomes white vector
text. Existing annotations remain attached to the PDF.
"""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pikepdf
from pikepdf import Name, Operator
from PIL import Image, ImageDraw, ImageOps


POTRACE = shutil.which("potrace") or next(
    (p for p in ("/opt/homebrew/bin/potrace", "/usr/local/bin/potrace") if Path(p).exists()),
    None,
)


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


def rewritten_instruction(instruction: object, theme: Theme, show_ocr: bool = False) -> object:
    if isinstance(instruction, pikepdf.ContentStreamInlineImage):
        return instruction

    operator = str(instruction.operator)
    operands = list(instruction.operands)

    if show_ocr and operator == "Tr" and operands and int(operands[0]) == 3:
        return [0], Operator("Tr")  # invisible OCR text -> filled vector text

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


def rewrite_content_stream(stream_or_page: object, theme: Theme, show_ocr: bool = False) -> bytes:
    instructions = pikepdf.parse_content_stream(stream_or_page)
    rewritten = [rewritten_instruction(item, theme, show_ocr) for item in instructions]
    return pikepdf.unparse_content_stream(rewritten)


Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m: Matrix, n: Matrix) -> Matrix:
    """m then n, in PDF's row-vector convention."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def inverse(m: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    det = a * d - b * c
    return (d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det)


def ocr_layout(page: pikepdf.Page) -> tuple[list[tuple[float, float, float, float]], dict[str, Matrix]]:
    """Page-space boxes of invisible (OCR) text runs, and the matrix each XObject is drawn with."""
    fonts = page.obj.get("/Resources", {}).get("/Font", {})
    tables: dict[str, dict[int, float]] = {}

    def widths(name: str) -> dict[int, float]:
        if name not in tables:
            font = fonts.get(name)
            table: dict[int, float] = {}
            if font is not None and font.get("/Widths") is not None:
                first = int(font.get("/FirstChar", 0))
                table = {first + i: float(w) for i, w in enumerate(font["/Widths"])}
            tables[name] = table
        return tables[name]

    ctm, stack = IDENTITY, []
    tm = tlm = IDENTITY
    font, size, tc, tw, th, tl, rise, mode = "", 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0
    boxes: list[tuple[float, float, float, float]] = []
    placements: dict[str, Matrix] = {}

    def show(data: bytes) -> None:
        nonlocal tm
        table = widths(font)
        advance = sum(
            (table.get(code, 500.0) / 1000 * size + tc + (tw if code == 32 else 0)) * th for code in data
        )
        if mode == 3 and advance > 0:
            trm = mul(tm, ctm)
            points = [apply(trm, x, y) for x in (0, advance) for y in (rise - 0.40 * size, rise + 0.90 * size)]
            xs, ys = [pt[0] for pt in points], [pt[1] for pt in points]
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
        tm = mul((1, 0, 0, 1, advance, 0), tm)

    def next_line(tx: float, ty: float) -> None:
        nonlocal tm, tlm
        tlm = mul((1, 0, 0, 1, tx, ty), tlm)
        tm = tlm

    for instruction in pikepdf.parse_content_stream(page):
        if isinstance(instruction, pikepdf.ContentStreamInlineImage):
            continue
        op, args = str(instruction.operator), list(instruction.operands)
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            ctm = stack.pop() if stack else IDENTITY
        elif op == "cm":
            ctm = mul(tuple(float(v) for v in args), ctm)
        elif op == "BT":
            tm = tlm = IDENTITY
        elif op == "Tf":
            font, size = str(args[0]), float(args[1])
        elif op == "Tc":
            tc = float(args[0])
        elif op == "Tw":
            tw = float(args[0])
        elif op == "Tz":
            th = float(args[0]) / 100
        elif op == "TL":
            tl = float(args[0])
        elif op == "Ts":
            rise = float(args[0])
        elif op == "Tr":
            mode = int(args[0])
        elif op == "Td":
            next_line(float(args[0]), float(args[1]))
        elif op == "TD":
            tl = -float(args[1])
            next_line(float(args[0]), float(args[1]))
        elif op == "Tm":
            tlm = tm = tuple(float(v) for v in args)
        elif op == "T*":
            next_line(0, -tl)
        elif op == "Tj":
            show(bytes(args[0]))
        elif op == "'":
            next_line(0, -tl)
            show(bytes(args[0]))
        elif op == '"':
            tw, tc = float(args[0]), float(args[1])
            next_line(0, -tl)
            show(bytes(args[2]))
        elif op == "TJ":
            for item in args[0]:
                if isinstance(item, pikepdf.String):
                    show(bytes(item))
                else:
                    tm = mul((1, 0, 0, 1, -float(item) / 1000 * size * th, 0), tm)
        elif op == "Do":
            placements[str(args[0])] = ctm
    return boxes, placements


def ocr_wipes(pdf: pikepdf.Pdf) -> tuple[dict[tuple[int, int], list[tuple[float, float, float, float]]], set[int]]:
    """For scans drawn once under an OCR layer: the pixel boxes its OCR words cover, and those pages."""
    uses: dict[tuple[int, int], int] = {}
    for page in pdf.pages:
        for xobject in page.obj.get("/Resources", {}).get("/XObject", {}).values():
            uses[xobject.objgen] = uses.get(xobject.objgen, 0) + 1

    wipes: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
    pages: set[int] = set()
    for index, page in enumerate(pdf.pages):
        xobjects = page.obj.get("/Resources", {}).get("/XObject", {})
        scans = {name: x for name, x in xobjects.items() if x.get("/Subtype") == "/Image" and is_bitonal_scan(x)}
        if not scans:
            continue
        boxes, placements = ocr_layout(page)
        if not boxes:
            continue
        for name, image in scans.items():
            if uses.get(image.objgen) != 1 or name not in placements:
                continue
            to_unit = inverse(placements[name])
            width, height = int(image["/Width"]), int(image["/Height"])
            rects = []
            for x0, y0, x1, y1 in boxes:
                (u0, v0), (u1, v1) = apply(to_unit, x0, y0), apply(to_unit, x1, y1)
                rects.append((min(u0, u1) * width, (1 - max(v0, v1)) * height,
                              max(u0, u1) * width, (1 - min(v0, v1)) * height))
            wipes[image.objgen] = rects
            pages.add(index)
    return wipes, pages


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
    pdf: pikepdf.Pdf,
    resources: object,
    seen: set[tuple[int, int]],
    images: dict[tuple[int, int], pikepdf.Object],
    theme: Theme,
) -> None:
    if not resources or "/XObject" not in resources:
        return

    xobjects = resources["/XObject"]
    for name, xobject in list(xobjects.items()):
        objgen = getattr(xobject, "objgen", None)
        subtype = xobject.get("/Subtype")

        if subtype == "/Image":
            if objgen is not None and objgen in images:
                xobjects[name] = images[objgen]
                continue

            image = dark_image(pdf, xobject, theme)
            xobjects[name] = image
            if objgen is not None:
                images[objgen] = image
            continue

        if objgen in seen:
            continue

        if objgen is not None:
            seen.add(objgen)

        if subtype == "/Form":
            xobject.write(rewrite_content_stream(xobject, theme))
            rewrite_form_xobjects(pdf, xobject.get("/Resources"), seen, images, theme)


def invert_image(image: Image.Image) -> Image.Image:
    if image.mode in {"RGBA", "LA"}:
        rgba = image.convert("RGBA")
        rgb = rgba.convert("RGB")
        inverted = ImageOps.invert(rgb).convert("RGBA")
        inverted.putalpha(rgba.getchannel("A"))
        return inverted.convert("RGB")

    return ImageOps.invert(image.convert("RGB"))


def decode_components(colorspace: object) -> int | None:
    """Components a /Decode flip inverts as gray or RGB, or None if it cannot."""
    if isinstance(colorspace, pikepdf.Array) and len(colorspace) > 1:
        family = colorspace[0]
        if family == "/ICCBased":
            components = int(colorspace[1].get("/N", 0))
            return components if components in (1, 3) else None
        if family == "/CalGray":
            return 1
        if family == "/CalRGB":
            return 3
        return None
    if colorspace == "/DeviceGray":
        return 1
    if colorspace == "/DeviceRGB":
        return 3
    return None


def invert_by_decode(image_object: pikepdf.Object, theme: Theme) -> bool:
    """Invert an image without decoding it (works for JBIG2/CCITT/JPEG scans)."""
    filters = image_object.get("/Filter")
    if isinstance(filters, pikepdf.Array):
        filters = list(filters)
    else:
        filters = [] if filters is None else [filters]
    if any(item == "/JPXDecode" for item in filters):
        return False  # JPX ignores /Decode

    colorspace = image_object.get("/ColorSpace")
    if (
        isinstance(colorspace, pikepdf.Array)
        and len(colorspace) == 4
        and colorspace[0] == "/Indexed"
    ):
        base, hival, lookup = colorspace[1], colorspace[2], colorspace[3]
        if decode_components(base) is None:
            return False
        data = lookup.read_bytes() if isinstance(lookup, pikepdf.Stream) else bytes(lookup)
        table = [round(255 * theme.map(invert_unit(Decimal(v) / 255))) for v in range(256)]
        image_object[Name("/ColorSpace")] = pikepdf.Array(
            [Name("/Indexed"), base, hival, pikepdf.String(bytes(table[v] for v in data))]
        )
        return True

    components = decode_components(colorspace)
    if components is None:
        return False

    old = image_object.get("/Decode")
    if old is not None and len(old) == 2 * components:
        pairs = [(old[2 * i], old[2 * i + 1]) for i in range(components)]
    else:
        pairs = [(0, 1)] * components
    image_object[Name("/Decode")] = pikepdf.Array(
        [theme.map(invert_unit(value)) for pair in pairs for value in pair]
    )
    return True


def is_bitonal_scan(image_object: pikepdf.Object) -> bool:
    return (
        not image_object.get("/ImageMask")
        and int(image_object.get("/BitsPerComponent", 0)) == 1
        and decode_components(image_object.get("/ColorSpace")) == 1
    )


def bitonal_scans(pdf: pikepdf.Pdf) -> dict[tuple[int, int], pikepdf.Object]:
    """1-bit page images (typical scans), found the way rewrite_form_xobjects walks."""
    found: dict[tuple[int, int], pikepdf.Object] = {}
    seen: set[tuple[int, int]] = set()

    def walk(resources: object) -> None:
        if not resources or "/XObject" not in resources:
            return
        for xobject in resources["/XObject"].values():
            objgen = xobject.objgen
            if objgen in seen:
                continue
            seen.add(objgen)
            subtype = xobject.get("/Subtype")
            if subtype == "/Image" and is_bitonal_scan(xobject):
                found[objgen] = xobject
            elif subtype == "/Form":
                walk(xobject.get("/Resources"))

    for page in pdf.pages:
        walk(page.obj.get("/Resources"))
    return found


def traced_scans(
    pdf: pikepdf.Pdf,
    theme: Theme,
    workdir: Path,
    stack: ExitStack,
    wipes: dict[tuple[int, int], list[tuple[float, float, float, float]]],
) -> dict[tuple[int, int], pikepdf.Object]:
    """Replace 1-bit scans with potrace vector outlines, so what OCR text does not cover
    (rules, figures, missed words) stays sharp at any zoom."""
    if POTRACE is None:
        return {}

    jobs = []
    for objgen, image_object in bitonal_scans(pdf).items():
        try:
            bitmap = pikepdf.PdfImage(image_object).as_pil_image().convert("1")
        except Exception as exc:
            print(f"warning: kept a scan as raster: {exc}", file=sys.stderr)
            continue
        decode = image_object.get("/Decode")
        filters = image_object.get("/Filter")
        ccitt = "/CCITTFaxDecode" in (
            [str(f) for f in filters] if isinstance(filters, pikepdf.Array) else [str(filters)]
        )
        if decode is not None and len(decode) == 2 and float(decode[0]) > float(decode[1]) and not ccitt:
            bitmap = ImageOps.invert(bitmap.convert("L")).convert("1")
        if objgen in wipes:
            draw = ImageDraw.Draw(bitmap)
            for x0, y0, x1, y1 in wipes[objgen]:
                draw.rectangle((x0 - 2, y0 - 2, x1 + 2, y1 + 2), fill=1)  # white: OCR text replaces it
        pbm = workdir / f"{objgen[0]}-{objgen[1]}.pbm"
        bitmap.save(pbm)
        jobs.append((objgen, pbm, bitmap.size))

    gray = round(255 * float(theme.foreground))
    color = f"#{gray:02x}{gray:02x}{gray:02x}"

    def trace(job):
        objgen, pbm, size = job
        out = pbm.with_suffix(".pdf")
        try:
            subprocess.run(
                [POTRACE, str(pbm), "-b", "pdf", "-o", str(out), "-r", "72", "-M", "0", "-u", "2", "-t", "8", "-C", color],
                check=True,
                capture_output=True,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"warning: kept a scan as raster: {exc}", file=sys.stderr)
            return None
        return objgen, out, size

    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        results = [item for item in pool.map(trace, jobs) if item is not None]

    forms: dict[tuple[int, int], pikepdf.Object] = {}
    for objgen, out, (width, height) in results:
        source = stack.enter_context(pikepdf.open(out))  # copied lazily: keep open until save
        form = pdf.copy_foreign(source.pages[0].as_form_xobject())
        precision = Decimal("0.000000001")
        form[Name("/BBox")] = pikepdf.Array([0, 0, width, height])
        form[Name("/Matrix")] = pikepdf.Array(
            [(Decimal(1) / width).quantize(precision), 0, 0, (Decimal(1) / height).quantize(precision), 0, 0]
        )
        forms[objgen] = form
    return forms


def dark_image(pdf: pikepdf.Pdf, image_object: pikepdf.Object, theme: Theme) -> pikepdf.Object:
    if image_object.get("/ImageMask"):
        return image_object  # stencil: painted with the rewritten fill color
    if invert_by_decode(image_object, theme):
        return image_object
    try:
        return dark_image_stream(pdf, image_object)
    except Exception as exc:
        print(f"warning: left an image unchanged: {exc}", file=sys.stderr)
        return image_object


def dark_image_stream(pdf: pikepdf.Pdf, image_object: pikepdf.Object) -> pikepdf.Object:
    image = pikepdf.PdfImage(image_object).as_pil_image()
    inverted = invert_image(image)

    stream = pdf.make_stream(inverted.tobytes())
    stream[Name("/Type")] = Name("/XObject")
    stream[Name("/Subtype")] = Name("/Image")
    stream[Name("/Width")] = inverted.width
    stream[Name("/Height")] = inverted.height
    stream[Name("/ColorSpace")] = Name("/DeviceRGB")
    stream[Name("/BitsPerComponent")] = 8

    for key in (Name("/SMask"), Name("/Mask"), Name("/Interpolate"), Name("/Intent")):
        if key in image_object:
            stream[key] = image_object[key]

    return stream


def convert(input_pdf: Path, output_pdf: Path, theme: Theme) -> None:
    with ExitStack() as stack, pikepdf.open(input_pdf, allow_overwriting_input=False) as pdf:
        workdir = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        seen_xobjects: set[tuple[int, int]] = set()
        wipes, ocr_pages = ocr_wipes(pdf) if POTRACE else ({}, set())
        converted_images = traced_scans(pdf, theme, workdir, stack, wipes)
        fg = theme.foreground.normalize()
        default_colors = f"{fg} g\n{fg} G\n".encode("ascii")
        for index, page in enumerate(pdf.pages, 1):
            try:
                rewrite_form_xobjects(
                    pdf,
                    page.obj.get("/Resources"),
                    seen_xobjects,
                    converted_images,
                    theme,
                )
                content = (
                    dark_background(page, theme)
                    + default_colors
                    + rewrite_content_stream(page, theme, show_ocr=index - 1 in ocr_pages)
                )
                page.obj["/Contents"] = pdf.make_stream(content)
            except Exception as exc:
                raise RuntimeError(f"Failed to rewrite page {index}") from exc

        # Keep already-compressed streams (scans, traced outlines) as they are: re-encoding them is slow.
        pdf.save(output_pdf, min_version="1.4", stream_decode_level=pikepdf.StreamDecodeLevel.none)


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
