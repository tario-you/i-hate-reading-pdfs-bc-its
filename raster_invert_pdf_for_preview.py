#!/usr/bin/env python3
"""
Create a Preview-safe dark PDF by rasterizing pages, inverting pixels, and
copying original PDF annotations back on top.

Tradeoff: the output opens reliably in Preview with dark pages, but the page
text is no longer selectable because the page content is rasterized. Highlight
annotations are kept as annotations when possible.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pikepdf
from pikepdf import Array


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


@dataclass(frozen=True)
class PdfInfo:
    page_count: int
    width_pt: float
    height_pt: float
    annotation_count: int


def default_output(input_pdf: Path) -> Path:
    return input_pdf.with_name(f"{input_pdf.stem}.raster-dark{input_pdf.suffix}")


def pdf_info(input_pdf: Path) -> PdfInfo:
    with pikepdf.open(input_pdf) as pdf:
        box = pdf.pages[0].obj.get("/CropBox", pdf.pages[0].obj["/MediaBox"])
        annots = sum(len(page.obj.get("/Annots", [])) for page in pdf.pages)
        return PdfInfo(
            page_count=len(pdf.pages),
            width_pt=float(box[2]) - float(box[0]),
            height_pt=float(box[3]) - float(box[1]),
            annotation_count=annots,
        )


def chunk_ranges(page_count: int, chunk_pages: int) -> list[tuple[int, int]]:
    return [
        (start, min(start + chunk_pages - 1, page_count))
        for start in range(1, page_count + 1, chunk_pages)
    ]


def copy_annotations(original_pdf: Path, image_pdf: Path, output_pdf: Path) -> int:
    copied = 0
    with pikepdf.open(original_pdf) as original, pikepdf.open(image_pdf) as dark:
        if len(original.pages) != len(dark.pages):
            raise RuntimeError(
                f"Page count mismatch: original has {len(original.pages)}, "
                f"dark PDF has {len(dark.pages)}"
            )

        for original_page, dark_page in zip(original.pages, dark.pages):
            annots = original_page.obj.get("/Annots")
            if annots:
                dark_page.obj["/Annots"] = Array(
                    [dark.copy_foreign(annot) for annot in annots]
                )
                copied += len(annots)

        with dark.open_metadata(set_pikepdf_as_editor=False) as metadata:
            with original.open_metadata() as original_metadata:
                for key, value in original_metadata.items():
                    metadata[key] = value

        dark.save(output_pdf)

    return copied


def render_invert_chunk(
    *,
    gs: str,
    magick: str,
    input_pdf: Path,
    temp_dir: Path,
    dpi: int,
    first_page: int,
    last_page: int,
) -> tuple[int, list[Path]]:
    chunk_dir = temp_dir / f"chunk-{first_page:04d}-{last_page:04d}"
    chunk_dir.mkdir()
    page_pattern = chunk_dir / "page-%04d.png"

    run(
        [
            gs,
            "-q",
            "-dSAFER",
            "-dBATCH",
            "-dNOPAUSE",
            "-dShowAnnots=false",
            "-sDEVICE=png16m",
            f"-r{dpi}",
            f"-dFirstPage={first_page}",
            f"-dLastPage={last_page}",
            f"-sOutputFile={page_pattern}",
            str(input_pdf),
        ]
    )

    pages = sorted(chunk_dir.glob("page-*.png"))
    expected = last_page - first_page + 1
    if len(pages) != expected:
        raise RuntimeError(
            f"Rendered {len(pages)} pages for range {first_page}-{last_page}; "
            f"expected {expected}"
        )

    run(
        [
            magick,
            "mogrify",
            "-alpha",
            "remove",
            "-alpha",
            "off",
            "-colorspace",
            "sRGB",
            "-negate",
            *[str(page) for page in pages],
        ]
    )
    return first_page, pages


def render_chunks(
    *,
    gs: str,
    magick: str,
    input_pdf: Path,
    temp_dir: Path,
    dpi: int,
    page_count: int,
    jobs: int,
    chunk_pages: int,
) -> list[Path]:
    ranges = chunk_ranges(page_count, chunk_pages)
    print(
        f"Rendering and inverting {page_count} pages at {dpi} dpi "
        f"with {jobs} jobs across {len(ranges)} chunks...",
        flush=True,
    )

    rendered: dict[int, list[Path]] = {}
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        futures = [
            executor.submit(
                render_invert_chunk,
                gs=gs,
                magick=magick,
                input_pdf=input_pdf,
                temp_dir=temp_dir,
                dpi=dpi,
                first_page=first_page,
                last_page=last_page,
            )
            for first_page, last_page in ranges
        ]

        finished = 0
        for future in as_completed(futures):
            first_page, pages = future.result()
            rendered[first_page] = pages
            finished += len(pages)
            print(f"Finished {finished}/{page_count} pages...", flush=True)

    return [
        page
        for first_page in sorted(rendered)
        for page in rendered[first_page]
    ]


def render_and_invert(
    input_pdf: Path,
    output_pdf: Path,
    dpi: int,
    jobs: int,
    chunk_pages: int,
) -> None:
    gs = shutil.which("gs")
    magick = shutil.which("magick")
    if not gs:
        raise RuntimeError("Ghostscript command not found: gs")
    if not magick:
        raise RuntimeError("ImageMagick command not found: magick")

    info = pdf_info(input_pdf)

    with tempfile.TemporaryDirectory(prefix="pdf-raster-dark-") as temp_name:
        temp_dir = Path(temp_name)
        image_list = temp_dir / "images.txt"
        base_pdf = temp_dir / "base.pdf"

        pages = render_chunks(
            gs=gs,
            magick=magick,
            input_pdf=input_pdf,
            temp_dir=temp_dir,
            dpi=dpi,
            page_count=info.page_count,
            jobs=jobs,
            chunk_pages=chunk_pages,
        )

        image_list.write_bytes(b"".join(str(page).encode() + b"\0" for page in pages))

        print("Building raster PDF...", flush=True)
        run(
            [
                sys.executable,
                "-m",
                "img2pdf",
                "--from-file",
                str(image_list),
                "--engine",
                "pikepdf",
                "--pagesize",
                f"{info.width_pt}ptx{info.height_pt}pt",
                "--fit",
                "fill",
                "--output",
                str(base_pdf),
            ]
        )

        print(
            f"Copying {info.annotation_count} annotations back onto dark pages...",
            flush=True,
        )
        copied = copy_annotations(input_pdf, base_pdf, output_pdf)
        print(f"Wrote {output_pdf}", flush=True)
        print(f"Copied {copied} annotations", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Raster-invert a PDF for Preview and preserve annotations."
    )
    parser.add_argument("input", type=Path, help="PDF to convert")
    parser.add_argument(
        "output",
        nargs="?",
        type=Path,
        help="Output PDF path. Defaults to '<input>.raster-dark.pdf'.",
    )
    parser.add_argument("--dpi", type=int, default=180, help="Rasterization DPI")
    parser.add_argument(
        "--jobs",
        type=int,
        default=min(4, os.cpu_count() or 1),
        help="Parallel Ghostscript/ImageMagick jobs",
    )
    parser.add_argument(
        "--chunk-pages",
        type=int,
        default=24,
        help="Pages per parallel chunk",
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
    if args.dpi < 72:
        print("--dpi must be at least 72", file=sys.stderr)
        return 2
    if args.jobs < 1:
        print("--jobs must be at least 1", file=sys.stderr)
        return 2
    if args.chunk_pages < 1:
        print("--chunk-pages must be at least 1", file=sys.stderr)
        return 2

    render_and_invert(input_pdf, output_pdf, args.dpi, args.jobs, args.chunk_pages)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
