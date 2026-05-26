# i-hate-reading-pdfs-bc-its

Make dark PDFs for Apple Preview while preserving annotations.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Usage

```bash
.venv/bin/python vector_invert_pdf_for_preview.py input.pdf output.dark.pdf
```

This keeps text/vector content sharp and searchable when the PDF uses normal PDF color operators.
If inactive Preview text selections are too dark to see, use a charcoal background:

```bash
.venv/bin/python vector_invert_pdf_for_preview.py input.pdf output.dark.pdf --background-gray 0.24 --foreground-gray 0.97
```

If vector conversion does not work for a weird PDF, use the raster fallback:

```bash
brew install ghostscript imagemagick
.venv/bin/python raster_invert_pdf_for_preview.py input.pdf output.dark.pdf --dpi 500 --jobs 5 --chunk-pages 8
```

The raster fallback is more brute-force but can make text blurry at high zoom because pages become images.

## Preview Selection Plugin

`PreviewSelectionColor/` is an experimental MacForge/SIMBL plugin that tries to force Preview PDF selections to use the same color when focused and unfocused.

```bash
make -C PreviewSelectionColor
make -C PreviewSelectionColor install
```

Modern macOS blocks this kind of app injection by default. You need MacForge-style injection set up before the plugin can load into Preview.
