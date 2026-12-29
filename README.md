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

## Open every light PDF, image and video dark automatically

`DarkPDFOpener/` builds `Dark PDF.app`, a background app set as the default opener for PDFs, images (PNG, JPEG, WebP, GIF, TIFF, BMP, HEIC) and MP4/MOV videos.
When a PDF is opened (double-click, browser download, mail attachment), it samples up to five pages:
a light PDF is converted with the vector converter and the dark copy opens in Preview; an already dark PDF opens as is.

```bash
DarkPDFOpener/build.sh            # build to /Applications, set as default opener
"/Applications/Dark PDF.app/Contents/MacOS/DarkPDF" --check file.pdf   # show the decision
"/Applications/Dark PDF.app/Contents/MacOS/DarkPDF" --uninstall        # give files back to Preview and QuickTime Player
```

- The dark copy is saved next to the original as `NAME.dark.EXT` (WebP comes out as PNG) and opened. It is remade when the original changes. A copy that has been written on, or a file the app did not make, is never replaced: the next one is `NAME.dark 2.EXT`.
- Images and videos are plainly inverted, and only digital ones: screenshots, diagrams, chats, notes, plots. Real-life photos, footage and product renders open as they are. The test (`Media.swift`) is how much of the picture has photo-like texture, or a camera name in the file. `--check` prints lightness, texture and ink for any file.
- A video that takes over 3 seconds to convert opens as it is; its dark copy is there the next time.
- Right-click files in Finder: `Open in Light Mode` shows the original; `Open in Dark Mode` inverts even a photo.
- Mail attachments, temporary files and read-only folders get their dark copy in `~/Library/Application Support/DarkPDF/copies/` instead. Log: `~/Library/Application Support/DarkPDF/dark-pdf.log`.
- Scanned pages (1-bit JBIG2/CCITT images) with an OCR text layer: the OCR words are shown as real font text and the scan pixels under them are wiped; whatever OCR did not cover (rules, figures, missed words) is traced into vector outlines with potrace. Everything stays sharp at any zoom. OCR misreads become visible text. Needs `brew install potrace jbig2dec` (build.sh does it).
- Pages are 0.18 gray so their edges show against Preview's dark gutter.
- Opening from inside Preview (File > Open, Open Recent) or with Open With > Preview skips the app and shows the original.

## Preview Selection Plugin

`PreviewSelectionColor/` is an experimental MacForge/SIMBL plugin that tries to force Preview PDF selections to use the same color when focused and unfocused.

```bash
make -C PreviewSelectionColor
make -C PreviewSelectionColor install
```

Modern macOS blocks this kind of app injection by default. You need MacForge-style injection set up before the plugin can load into Preview.
