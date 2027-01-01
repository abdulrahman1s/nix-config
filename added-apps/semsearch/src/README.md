# semsearch

Local multimodal semantic file search: the index and query service behind the
Vicinae extension in `config/vicinae/extensions/semantic-search`. Packaged by
`added-apps/semsearch/package.nix`, configured and sandboxed by
`modules/semantic-search.nix`.

Everything runs on this machine. The embedding model is Google's
EmbeddingGemma 2 (text, images, audio in one vector space), run by llama.cpp's
`llama-server` as a child process over a unix socket. The service has no
network access.

## Pieces

| Module | Does |
| --- | --- |
| `rules.py` | Which files are indexed, as what; what is never read (secrets, hidden folders, dependencies, caches, generated files) |
| `extract.py` | Text out of documents (stdlib readers for docx/pptx/xlsx/odt/ods/odp/epub/html/csv, poppler for PDF, catdoc for legacy Office); passages and code stretches |
| `media.py` | Pictures sized as the model's image processor does; 30 s audio windows; sampled video frames (ffmpeg) |
| `embedder.py` | `llama-server` lifetime and the `/v1/embeddings` client |
| `store.py` | One SQLite file: files, segments, float16 vectors, FTS5 keyword index |
| `indexer.py` | Scan (new, changed, moved, deleted, unavailable) and the indexing job |
| `search.py` | Hybrid ranking: per-query z-scores of cosine similarity plus keyword coverage |
| `daemon.py` | HTTP+JSON API on `$XDG_RUNTIME_DIR/semsearch/daemon.sock` |
| `selftest.py`, `fixtures.py` | End-to-end check with the real model on synthetic files |

## What a search result points at

| File | Segments | Opens at |
| --- | --- | --- |
| PDF | each page's text; pages with little text also as a picture | page |
| Documents | overlapping passages; slides and sheets keep their number | slide/sheet shown, file opened |
| Pictures | one vector (280 tokens for screenshots, 140 for photos) | the file |
| Audio | 30 s windows every 25 s, silent ones skipped; tags as keywords | timestamp |
| Video | a frame every 3 s without near-duplicates, plus the soundtrack as audio | timestamp |
| Code (`code:` queries) | stretches of whole lines, cut at definitions | line |

## Command line

```bash
semsearch status            # what is indexed, what the indexer is doing
semsearch search "words"    # same ranking as the launcher; --json for everything
semsearch index [--wait]    # look for changes now; --retry-failed
semsearch failures          # files that could not be read, and why
semsearch selftest          # 66 checks with the real model, on its own temporary index
```

`semsearch selftest` is the check to run after changing the llama.cpp version,
the weights or anything in `media.py`/`embedder.py`. The unit tests
(`python -m unittest discover -s tests -t .`, run by the Nix build) use a
stand-in for the model.

## Changing what vectors mean

`indexer.fingerprint()` covers the model revision and every setting that
changes a vector. When it differs from the one stored in the index, every file
is embedded again on the next pass; keyword search keeps working meanwhile.
Bump `PIPELINE` in `indexer.py` for changes the fingerprint cannot see.
