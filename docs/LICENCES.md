# Licences of what reads scanned pages

| Part | Used for | Licence |
|---|---|---|
| Tesseract (program) | reading words | Apache 2.0 |
| tessdata_best `hin`, `eng` 4.1.0 (model weights) | reading words | Apache 2.0 |
| `engine/hindi_words.txt`, 12,683 words | settling doubtful words | taken from the `hin` model above with `dawg2wordlist`, Apache 2.0 |
| opencv-python-headless 5.1.0.95 | straightening, lines, ink | Apache 2.0. Its wheel also carries FFmpeg as separate LGPL 2.1 libraries, for video; nothing here calls them |
| numpy 2.5.5 | the same | BSD-3-Clause, with parts under 0BSD, MIT, Zlib and CC0 |

No GPL or AGPL code and no non-commercial weights. Apple Vision is used only to check results on a Mac and is not part of the product.
If the program is ever handed to customers (not only run on our server), keep the licence files that come with these packages.

Rebuild the word list: `combine_tessdata -u hin.traineddata hin.` then `dawg2wordlist hin.lstm-unicharset hin.lstm-word-dawg hindi_words.txt`.

- segno (QR code for UPI payments): BSD-3-Clause.
