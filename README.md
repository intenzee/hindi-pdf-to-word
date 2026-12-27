# Hindi PDF to Word

Turns Hindi PDFs into Word files with real, editable Hindi, keeping the layout.
Most converters fail on these files because the Hindi is stored as English letters (Kruti Dev, DevLys), scrambled, or only a picture.

## Results
Hindi words that match an independent reader (Apple Vision), on public government and court pages. Run `tools/evaluate.py` and `tools/evaluate2.py` to repeat it.

| Kind of page | Pages | Typical | Lowest |
|---|---|---|---|
| Kruti Dev / DevLys | 17 | 99% | 97% |
| Scrambled hidden text | 6 | 97.5% | 97% |
| Other old font (ISRO report) | 2 | 95% | 93% |
| Scans | 15 | 93% | 69% |

The reader is a check, not perfect truth. These are the pages the converter was built against, so expect lower scores on new files.

## How it works
1. `engine/legacy.py` spots old fonts (even with the name hidden) and maps their letters to Unicode.
2. `engine/ocr.py` runs Tesseract for scans and scrambled pages. Unsure words are marked yellow.
   `engine/scan.py` rebuilds a scanned page: it turns and straightens the picture, finds drawn lines, tables, stamps and signatures, reads small table cells one by one, and joins words into paragraphs. Figures on which two readings differ are marked yellow. Signatures, stamps and emblems stay as small pictures in their place.
3. `engine/layout.py` rebuilds lines, paragraphs, columns, tables, borders and form blanks.
4. `engine/word.py` writes the Word file.
5. `web/` is the site: 3 free PDFs a day, English and Hindi pages. Each file is converted in a separate process, in memory, and never saved.

## Run it
```
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -r requirements.txt pytest httpx
.venv/bin/python -m uvicorn web.app:app --port 8000      # http://localhost:8000
.venv/bin/python -m pytest
```
Scans also need `tesseract` and the `hin` and `eng` files from tessdata_best in `models/`. The Dockerfile does this for you.

Going live and SEO: see `docs/LAUNCH.md`. Licences of the reading parts: `docs/LICENCES.md`.

Made by Tanmoy Roy
