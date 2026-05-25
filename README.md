# i-hate-reading-pdfs-bc-its

Make dark PDFs for Apple Preview by rasterizing pages, inverting colors, and copying PDF annotations back on top.

## Install

```bash
brew install ghostscript imagemagick
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Usage

```bash
.venv/bin/python raster_invert_pdf_for_preview.py input.pdf output.dark.pdf --dpi 500 --jobs 5 --chunk-pages 8
```

Higher DPI is sharper but slower and larger. Because pages are rasterized, text selection/search may be worse, but Preview highlights and links are copied back when possible.
