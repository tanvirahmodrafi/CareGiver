# Evaluation report

All numbers below were **measured** by `eval/run_eval.py`. It uploads a labelled dataset through the running
HTTP API (Docker stack: FastAPI → Redis → Celery workers → Postgres) and scores the stored results against ground truth.
Raw output: `eval/results/20261226-135610-rules-final.json`.

> **Which extractor was measured.** No OpenRouter API key was available in the build environment, so this run used the
> built-in **rule-based extractor** for PDFs and images (`EXTRACTOR=auto` falls back to it) and the deterministic
> **column mapper** for spreadsheets. The LLM path (`backend/app/infrastructure/llm/openrouter.py`, via OpenRouter) is implemented and covered by
> tests against a fake OpenRouter server, but it is **not measured here**. To measure it, set `OPENROUTER_API_KEY` in `.env`, run
> `docker compose up -d`, and re-run the command in §6 (or `GOLDEN_EXTRACTOR=llm LIVE_OPENROUTER_API_KEY=… pytest -m golden -s`).
> The same evaluation also runs automatically as `backend/tests/test_golden_eval.py`; see the README, "How it was tested". The report generator writes a new results file next to this one.

## 1. Setup

| | |
|---|---|
| Hardware | Apple M1 Pro laptop; Docker VM limited to **2 vCPU / 8 GB** |
| Stack | `docker compose`: 1 API container (2 uvicorn workers), 1 `default` worker (concurrency 4), 1 `ocr` worker (concurrency 4), Postgres 17 + pgvector, Redis 7 |
| OCR | Tesseract 5 (LSTM), 300 dpi rendering, three-pass selection (§5) |
| Dataset | `eval/synth.py`, seed 7: **54 files, 80 labelled invoices** + a 1000-page stress PDF |

### Dataset composition

| Variant | Files | Notes |
|---|---|---|
| Digital PDF | 8 | text layer, 3 different layouts / label vocabularies |
| Scanned PDF | 8 | rasterized at 200 dpi, rotation ±2.5°, Gaussian noise σ=12, image-only PDF |
| PNG | 8 | 170 dpi, noise, rotation |
| JPG "phone photo" | 8 | 170 dpi, rotation ±4°, noise σ=22, blur, uneven lighting gradient, JPEG q=70 |
| TIFF | 8 | 200 dpi, LZW |
| Multi-invoice PDF | 1 | 8 invoices, some spanning 2 pages ("Page 1 of 2", "Continued on next page") |
| XLSX (multi-sheet) | 2 | title row above the header, a second "Info" sheet; one is the cross-verification ledger |
| XLS (legacy) | 1 | 5 invoices |
| CSV | 2 | line-level rows (invoice number repeated), comma and semicolon delimiters |
| Duplicates | 2 | same invoice re-rendered; same invoices in two CSVs |
| Corrupted / unreadable | 5 | truncated PDF, random bytes `.png`, fake `.xlsx`, empty CSV, blank page |

Ground truth includes injected defects: **7 printed totals that don't add up** and **6 line items where qty × price ≠ amount**,
spread across every input variant. Currencies: USD, EUR, GBP, BDT (`Tk`). Dates appear in 4 formats.

## 2. Headline results

| Metric | Result |
|---|---|
| **Field extraction accuracy** (8 header fields × 80 invoices) | **97.2 %** |
| Invoice detection (precision / recall) | 98.8 % / 98.8 % (79 of 80 found, 1 spurious) |
| Line items, amount-level F1 | 0.911 (precision 1.000, recall 0.836) |
| Line items, exact count per invoice | 73.8 % |
| **Document success rate** (valid documents processed with ≥ 1 invoice) | **100 %** (49 / 49) |
| Corrupted / blank files correctly failed with a reason | 100 % (5 / 5) |
| **Failure rate**, all uploaded documents | 9.3 % (5 / 54, exactly the 5 intentionally broken files) |
| Unexpected failures (crashes, timeouts) | 0 |
| **Processing time per document** | avg **6.2 s**, p50 7.1 s, p95 14.1 s |
| Batch throughput (54 files, 2 vCPU) | 78.9 s wall clock ≈ 41 docs/min |
| **1000-page PDF** (773 invoices) | **61.3 s** wall clock = **16.3 pages/s**, 773 / 773 invoices extracted, 20 parallel page batches |

A second run on 28 Dec 2026 (`test_golden_eval.py`, same dataset, run directly on the laptop instead of the 2-vCPU Docker VM)
gave 97.3 % field accuracy, 100 % document success and an average of 0.8 s per document. Raw output:
`eval/results/golden_pytest_rules.json`. The speed difference comes from the hardware available to OCR.

### Accuracy per field

| invoice_number | invoice_date | supplier_name | customer_name | subtotal | tax | total | currency |
|---|---|---|---|---|---|---|---|
| 92.5 % | 97.5 % | 98.8 % | 98.8 % | 97.5 % | 97.5 % | 98.8 % | 96.3 % |

### Accuracy per input variant

| Digital PDF | Scanned PDF | PNG | TIFF | JPG photo | Multi-invoice PDF | XLSX | XLS | CSV |
|---|---|---|---|---|---|---|---|---|
| 100 % | 100 % | 100 % | 98.4 % | **73.4 %** | 100 % | 100 % | 100 % | 100 % |

### Processing time per variant (avg ms per document)

| Digital PDF | Multi-invoice PDF (8) | XLS | XLSX | CSV | PNG | TIFF | JPG | Scanned PDF |
|---|---|---|---|---|---|---|---|---|
| 473 | 1 821 | 570 | 1 456 | 1 010 | 7 684 | 7 887 | 8 512 | 12 196 |

The cost is in OCR. Digital pages take a few milliseconds each (the 1000-page digital PDF ran at 16 pages/s, including
extraction, validation and embeddings). OCR pages take 7–12 s each on a 2-vCPU VM, because the three-pass strategy
(§5) trades time for accuracy. OCR runs on its own queue and scales out linearly (`docker compose up --scale ocr-worker=N`).
For throughput, `OCR_DPI=200` roughly halves OCR time.

## 3. Validation and review routing

| Check | Result |
|---|---|
| Injected "total ≠ subtotal + tax" detected (`total_mismatch`) | 6 / 7 |
| Injected "qty × price ≠ amount" detected (`line_item_mismatch` / `line_items_sum_mismatch`) | 5 / 6 |
| **Injected defects routed to manual review** (any reason) | **12 / 13** |
| Duplicates flagged (`duplicate_invoice`) | 4 / 4 |
| False arithmetic alarms on clean invoices | 8.5 % (5 / 59) |
| Share of all invoices sent to review | 30.4 % |

The undetected defects are cases where the value the rule needs was never extracted. The photo whose total was not
read cannot fail an arithmetic check, but it still went to review through `missing_field`. Every false arithmetic
alarm was caused by a line item that OCR or extraction missed (Σ lines < subtotal). Those are partial extractions, and a
reviewer should see them, so flagging them is the intended behavior.

## 4. Error analysis (all misses in the final run)

| File | Problem | Cause |
|---|---|---|
| inv_003_jpg, inv_008_jpg | invoice number truncated (`INV-2023-0000`, `INV-202`) | blur + noise: OCR dropped trailing glyphs |
| inv_013_jpg | number, date, subtotal missing; tax read as `7` (the rate); currency USD instead of BDT | heavy lighting gradient; labels unreadable |
| inv_018_jpg | invoice not detected at all | OCR text too degraded for any labelled field |
| inv_033_jpg | invoice number missing | label/value split across lines by skew |
| inv_038_jpg | currency missing | `Tk` symbol not recognized (correctly left null, not guessed) |
| inv_029_tiff | `ST-2024-00030` instead of `SI-…` | single-glyph OCR confusion |

All but one error is on **degraded JPG photos**; clean scans (PDF/PNG) scored 100 %. Most misses are **nulls**: the
extractor left the field empty rather than guessing. Two misses are **wrong values**, both on the same badly lit photo
(inv_013). The tax was parsed as the printed rate ("7"), and the currency defaulted to USD from a bare "$" (confidence 0.6).
That invoice was still sent to review, because three required fields were missing and the line sum did not match.
Two follow-ups come out of this: ignore numbers followed by "%" after a tax label even when OCR drops the "%",
and treat a bare "$" as unknown unless the document also prints a currency code.

## 5. OCR ablation (how the OCR strategy was chosen)

Measured on the 32 scanned/image documents of an earlier dataset build. Each OCR candidate's text went through the
same extractor and was scored against ground truth (`eval/results/ocr_ablation.json`):

| OCR configuration | Fields correct (/256) | Exact line-item tables (/32) |
|---|---|---|
| Adaptive threshold + automatic page segmentation (PSM 3), the **initial** implementation | 243 | 4 |
| Otsu threshold, PSM 6 | 197 | 12 |
| Grayscale, PSM 4 | 221 | 10 |
| Adaptive threshold, PSM 6 | 232 | 11 |
| Best of 3 by **mean confidence** | 238 | 15 |
| **Best of 3 by amount of confidently-read text (shipped)** | **248** | **15** |
| Oracle (best possible pick per file) | 249 | 16 |

Findings that shaped the code:
1. Tesseract's automatic segmentation (PSM 3) reads invoice tables **column by column** and drops narrow columns such as single-digit
   quantities. Block mode (PSM 4/6), combined with rebuilding lines from word bounding boxes, keeps table rows intact: 4 → 15 complete tables.
2. No single preprocessing wins everywhere. Otsu is best on clean scans, grayscale on noise, adaptive thresholding on unevenly lit photos.
3. Selecting by mean confidence is misleading. A pass that reads only a few words reports high confidence. Selecting by
   *how much text was read confidently* is within one field of the oracle.

### Progression across development runs (same harness)

| Run | Field accuracy | Line-item F1 | False arithmetic alarms | Notes |
|---|---|---|---|---|
| `rules-baseline` | 98.0 % | 0.772 | 13.8 % | PSM 3 OCR |
| `rules-v2` | 98.9 % | 0.906 | 15.4 % | three-pass OCR |
| `rules-final` (this report, new seed) | 97.2 % | 0.911 | 8.5 % | injected defects spread across all variants; harder photo sample |

The first two runs used a dataset build in which every injected defect landed on a PNG or JPG (a modulus bug in
the generator), so their validation numbers aren't comparable. That was fixed for the final run. Archived results: `eval/results/archive/`.

## 6. Reproduce

```bash
docker compose up -d --build
backend/.venv/bin/python eval/run_eval.py --api http://localhost:8000 --key "$API_KEY" --stress --label my-run
# with the LLM: put OPENROUTER_API_KEY in .env, `docker compose up -d`, then the same command with --label openrouter
```

## 7. Limitations and next steps

* **LLM extraction is not measured here** (no API key in the build environment). It should help most where the rule
  extractor is weakest: unlabelled or unusual layouts and noisy OCR text. The grounding check keeps its values honest.
* **Photos are the weak spot (73 %).** The fix: for pages with OCR confidence below about 80, send the page *image*
  to a vision-capable model through OpenRouter instead of OCR text, and keep the grounding check against OCR text as a sanity signal.
* The dataset is synthetic. Layouts and noise vary, but real supplier invoices are more diverse (logos, stamps,
  handwriting, multi-column addresses). A few dozen hand-labelled real invoices should be added before production.
* Timing was measured on 2 vCPUs. OCR throughput scales with OCR workers, and LLM throughput with `LLM_MAX_CONCURRENCY` and OpenRouter rate limits.
