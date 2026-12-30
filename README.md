# Medical NLP Pipeline

An end-to-end clinical NLP and semantic concept-matching pipeline built with Python, a locally hosted LLM, text embeddings, PostgreSQL, and pgvector.

> **Status:** Independent portfolio project. The repository includes a synthetic demo dataset and the initial pipeline implementation. The setup and results are still being validated; see the limitations below.

## Overview

Clinical notes contain useful information in unstructured text. This project explores a data-engineering workflow for extracting selected clinical mentions and mapping them to canonical vocabulary concepts.

1. **Clinical information extraction** — use a locally hosted LLM to identify condition and medication mentions in synthetic clinical notes.
2. **Semantic concept matching** — generate text embeddings and retrieve similar canonical concepts with PostgreSQL and pgvector.
3. **Traceable data processing** — organise source records, processed clinical data, and matching outputs into Bronze, Silver, and Gold layers.

This is an information extraction and data-engineering demonstration. It is **not** a diagnostic system, clinical decision-support tool, or substitute for professional clinical judgement.

## Architecture

```mermaid
flowchart TD
    A["Synthetic clinical notes"] --> B["Bronze: source notes and raw extraction"]
    B --> C["Local LLM extraction"]
    C --> D["Silver: structured mentions and vitals"]
    E["Canonical vocabulary"] --> F["Normalisation and embeddings"]
    F --> G[("PostgreSQL + pgvector")]
    D --> H["Semantic retrieval and matching"]
    G --> H
    H --> I["Gold: concept match outcomes"]
```

### Medallion layers

| Layer | Responsibility | Example contents |
|---|---|---|
| Bronze | Preserve source inputs and raw extraction outputs | Clinical notes, source vocabulary, raw LLM responses |
| Silver | Store structured and validated data | Condition mentions, medication mentions, extracted vital signs, normalised vocabulary |
| Gold | Store downstream matching outcomes | Candidate concept, similarity score, match status, source mention reference |

Vital signs are parsed separately from the LLM extraction path and stored in Silver. Gold contains semantic matching outcomes, not vital-sign records.

## Technology

- Python 3.11
- PostgreSQL 16 with pgvector
- Ollama
- Qwen3.5 4B for local LLM-based extraction
- nomic-embed-text for text embeddings (768 dimensions)
- Docker Compose

## Quick start

### Prerequisites

- Docker Desktop with Docker Compose
- Ollama installed and running on the host machine
- The following models pulled into the host Ollama instance:

```powershell
ollama pull qwen3.5:4b
ollama pull nomic-embed-text
```

The pipeline container connects to host Ollama at `host.docker.internal:11434`. The Compose file intentionally does not start a second Ollama instance, avoiding a split between the model-download service and the service the pipeline actually calls.

### Configure and run

Clone the repository, then from its root:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and replace `DB_PASSWORD` with a local password. Then start the database:

```powershell
docker compose up -d db
```

Build and run the pipeline:

```powershell
docker compose build pipeline
docker compose run --rm pipeline
```

The database is exposed on host port `5434` by default. The pipeline connects to the database over the internal Compose network on port `5432`.

The first database start creates the schemas and tables from `database/init.sql`. The CSV files under `data/` are mounted read-only into the pipeline container.

To stop the database:

```powershell
docker compose down
```

To remove the local database volume as well (this permanently deletes the local demo database):

```powershell
docker compose down -v
```

### Run a smaller batch

Set `BATCH_LIMIT=3` in `.env` to limit the number of source notes selected for extraction. Set it back to `0` to process all remaining eligible notes.

## Ingestion and processing reliability

Bronze ingestion is incremental and idempotent:

- The two CSV files are validated before database writes. Missing or duplicate logical source keys stop ingestion.
- A stable SHA-256 hash is calculated from each source record.
- Unchanged records are left untouched; changed notes are updated in place, retaining their internal `source_row_id`.
- When a note's source content changes, its derived Silver and Gold records are invalidated so they can be rebuilt. Previous raw extraction attempts in Bronze are retained.
- Vocabulary records are also updated in place using `(seed_concept_id, domain_id)` as their logical key.

For databases created before source hashing was introduced, ingestion adds the `source_hash` columns and the unique logical-key indexes if they are missing. If a legacy row has no hash but its stored content matches the CSV, ingestion backfills the hash without invalidating its existing derived outputs. If the content differs, the normal changed-source handling applies.

**Before the first run against an existing database, make a database backup.** The migration does not delete duplicate records automatically. If the unique indexes cannot be created because duplicate logical keys already exist, ingestion will fail; inspect and resolve those duplicates deliberately rather than deleting rows blindly. The read-only checks below can identify duplicates:

```sql
SELECT note_id, COUNT(*)
FROM bronze.raw_clinical_notes
WHERE note_id IS NOT NULL
GROUP BY note_id
HAVING COUNT(*) > 1;

SELECT seed_concept_id, domain_id, COUNT(*)
FROM bronze.raw_seed_vocabulary
WHERE seed_concept_id IS NOT NULL
  AND domain_id IS NOT NULL
GROUP BY seed_concept_id, domain_id
HAVING COUNT(*) > 1;
```

Clinical-note extraction retries transient Ollama request failures (network errors, HTTP 429, and HTTP 5xx responses) up to three attempts, with delays of two and four seconds. Client HTTP errors and invalid model output are not retried automatically.

The pipeline's process exit status is meaningful:

- `0` means all stages completed without extraction, skipped-note, embedding, or matching errors. Unmatched and REVIEW concept outcomes are valid results and do not by themselves fail the run.
- `1` means the pipeline completed with record-level extraction, skipped-note, or matching errors. Fatal stage errors also terminate the run with a non-zero status.
- Vocabulary embedding failures stop the pipeline before clinical-note extraction and concept matching.

## Matching approach

The matching workflow combines deterministic text handling with vector retrieval:

1. Preserve the original mention and prepare normalised matching text.
2. Apply curated aliases and selected ambiguity rules.
3. Generate an embedding for the normalised mention.
4. Retrieve up to five candidates from the corresponding vocabulary domain using cosine similarity.
5. Apply the matching decision rules and persist the outcome.

The current implementation uses a similarity threshold of 0.56. Explicitly ambiguous terms can be sent for review; mentions without an acceptable candidate remain unmatched. The similarity margin is recorded for analysis but is not currently part of the production decision rule.

A cosine similarity score is a retrieval signal, **not** a calibrated probability or measure of clinical correctness.

## Synthetic demo data

The repository includes:
- `data/sample_notes.csv` — 12 fictional, synthetic clinical-note examples.
- `data/seed_vocabulary.csv` — a small illustrative vocabulary across Condition, Drug, and Measurement domains.

The demo data is intentionally small and independently authored. It is not real patient data and is not intended to represent a complete clinical terminology.

## Tests

Run the unit and mocked orchestration tests locally with:

```powershell
py -3 -m unittest discover -s tests -v
```

The PostgreSQL integration-test class is skipped unless `MEDICAL_NLP_TEST_DATABASE_URL` is set. The suite does not call a live Ollama model and does not measure embedding quality or clinical correctness.

### PostgreSQL integration tests

The integration tests exercise ingestion and processing behaviour against a real PostgreSQL/pgvector instance. They use a separate Compose file, a dedicated database named `medical_nlp_test`, a separate host port (`5544`), and temporary in-memory database storage. They do not use the normal development database or its named volume.

From the repository root in PowerShell:

```powershell
docker compose -f compose.integration.yaml up -d
docker compose -f compose.integration.yaml ps
```

Wait until the test database reports healthy, then run the full suite with the integration database enabled:

```powershell
$env:MEDICAL_NLP_TEST_DATABASE_URL = "postgresql://medical_nlp_test:medical_nlp_test_only@localhost:5544/medical_nlp_test"
py -3 -m unittest discover -s tests -v
Remove-Item Env:MEDICAL_NLP_TEST_DATABASE_URL
```

Stop and remove the isolated test container:

```powershell
docker compose -f compose.integration.yaml down
```

The integration test refuses to initialise schemas unless the connected database name is exactly `medical_nlp_test`. It verifies the actual connected database before recreating only the project's Bronze, Silver, and Gold schemas. Test data is synthetic. The Compose database uses temporary storage, so its contents are discarded when the container is removed. Do not change the test database name or connection URL to point at a development or production database.

## Evaluation

A manually curated retrieval evaluation script is planned for the project. Evaluation should distinguish:
- retrieval ranking for positive examples;
- correct rejection of negative examples;
- ambiguous examples requiring review;
- end-to-end extraction quality.

A retrieval hit rate alone cannot establish extraction correctness or clinical accuracy. Reproducible evaluation results will be published only after the standalone evaluation dataset and execution have been verified.

## Data traceability

- Bronze source notes receive an internal `source_row_id`.
- Silver condition and medication mentions retain the source row and note identifiers.
- Gold match rows reference the source Silver mention through a foreign key and retain the source identifiers for inspection.

The Bronze-to-Silver relationship is maintained through application-level identifiers; not every layer relationship is enforced by a database foreign key.

## Limitations

- LLM extraction can omit, misclassify, or incorrectly interpret mentions.
- Allergy exclusion is implemented as a lightweight text-section filter and is not a comprehensive allergy reconciliation system.
- Vital-sign plausibility ranges are illustrative data-quality checks, not diagnostic thresholds.
- Semantic similarity does not establish that two clinical concepts are equivalent.
- Curated aliases and ambiguity rules require maintenance.
- The current similarity threshold is a heuristic, not a clinically validated threshold.
- The pipeline has not been validated for clinical use.

## Privacy and safe use

Do not commit real clinical data, credentials, private assessment materials, or datasets whose redistribution rights are unclear. Use synthetic or appropriately licensed data only.

## Project status

This is an evolving portfolio project. The current branch includes isolated PostgreSQL integration tests, incremental Bronze ingestion, safe legacy hash backfill, bounded retries for transient extraction-request failures, retry-safe downstream processing, and pipeline exit-code reporting. Further work includes separate evaluation of extraction and matching, refreshed diagrams, and verified end-to-end run metrics.

## License

No license has been added yet. Until a license is selected, the repository is publicly viewable but reuse is not automatically granted.
