# Hindi PDF to Word

Turns Hindi PDFs into Word files with real, editable Hindi, keeping the layout.
Most converters fail on these files because the Hindi is stored as English letters (Kruti Dev, DevLys), scrambled, or only a picture.

## Results
Final test on 153 public PDFs from websites that were never used while building, run once on 28 December 2026 (`tools/score.py`). The score is out of 100 and strict: it counts words, numbers, layout, page count, tables, pictures and junk, not only words. "Before" is the first version of this converter.

| Kind of PDF | Files | Before | Now, average | Now, middle file |
|---|---|---|---|---|
| Kruti Dev / DevLys | 27 | 60 | 77 | 84 |
| Text that copies wrongly | 26 | 47 | 66 | 84 |
| Normal Hindi | 18 | 58 | 75 | 86 |
| Clean scans | 34 | 26 | 69 | 76 |
| Scans with hidden text | 10 | 25 | 64 | 66 |
| Poor scans | 17 | 20 | 58 | 61 |
| Other old fonts | 6 | 35 | 70 | 83 |
| Chanakya | 2 | 44 | 48 | 48 |
| English | 5 | 72 | 81 | 94 |
| English scans | 4 | 25 | 88 | 91 |
| Newspapers | 4 | 0 | 7 | 4 |
| **All** | 153 | 40 | 68 | 78 |

Another 214 PDFs were used for finding and fixing mistakes; the average there is 76.
Apple Vision served as the independent reader. It makes mistakes too, so the scores are a guide, not exact truth. Other converters were not tested on these files.

Known limits: newspapers do not work yet, very blurred scans may be refused or stay pictures, the live site reads about 2 scanned pages per file (10 at most on a faster computer), and some wrong characters are not marked yellow.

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
