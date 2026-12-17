# The source manual

TMUTCD Navigator answers from one document: the **Texas Manual on Uniform Traffic Control Devices,
Revision 1 (2026-10-12)**, published by the Texas Department of Transportation.

| | |
| --- | --- |
| Publisher | Texas Department of Transportation (TxDOT) |
| Edition | Revision 1, dated 2026-10-12 |
| URL | https://www.txdot.gov/content/dam/docs/division/trf/tmutcd/tmutcd-revision-1-2026-10-12.pdf |
| Size | 49,778,250 bytes |
| SHA-256 | `c76da49ca4f9299dbd1e81ab9dea59af09d6d070062244b0a8c2c56d607c2fd6` |

## Why it isn't in the repository

The manual is TxDOT's publication and TxDOT's site is its authoritative source; the file is also
large (49.8 MB). Instead, the repository pins the edition by its SHA-256 and fetches it.

## Fetching it

```bash
make fetch-manual
```

downloads the PDF to `data/manual/tmutcd-revision-1-2026-10-12.pdf` (git-ignored) and checks its
size and SHA-256. If TxDOT refuses the download, get the PDF in a browser from the URL above, then:

```bash
make fetch-manual FROM=~/Downloads/tmutcd-revision-1-2026-10-12.pdf
```

The tool (`tools/fetch_manual.py`) writes to a temporary file and moves it into place only after
the hash matches, so a wrong or partial file never sits at the final path. Running it again when
the verified file is already there does nothing.

## A new edition

A new edition is a new decision in [ARCHITECTURE.md](../ARCHITECTURE.md): change the URL, size and
hash in `tools/fetch_manual.py` and this page together, and rebuild everything derived from the old
edition, since every citation refers to the text the hash pins.
