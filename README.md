# Medical NLP Pipeline

An end-to-end clinical NLP data pipeline combining local LLM-based information extraction, text embeddings, semantic concept matching, and PostgreSQL with pgvector.

This independent portfolio project explores how unstructured clinical notes can be transformed into structured, traceable data and matched against a canonical vocabulary.

> **Important:** This is an engineering demonstration using synthetic data. It is not a diagnostic system or a clinically validated decision-support tool.

## Architecture

The pipeline follows a medallion-style architecture, separating source data, structured clinical information, and downstream matching results.

![Medallion architecture](images/medallion.png)

| Layer | Purpose | Contents |
|---|---|---|
| Bronze | Preserve source data and raw extraction outputs | Clinical notes, source vocabulary, raw LLM responses |
| Silver | Store structured and validated information | Condition mentions, medication mentions, vital signs, normalised vocabulary |
| Gold | Store downstream matching results | Candidate concepts, similarity scores, match statuses |

![Database entity relationship diagram](images/ERD.png)

## Processing workflow

1. **Ingestion** — validate source CSV files and load clinical notes and vocabulary into Bronze.
2. **Extraction** — use a locally hosted LLM to identify clinical condition and medication mentions.
3. **Transformation** — structure extracted information and parse vital signs into Silver.
4. **Embedding** — generate 768-dimensional embeddings for canonical vocabulary concepts.
5. **Semantic matching** — retrieve similar concepts using PostgreSQL and pgvector.
6. **Classification** — assign MATCHED, UNMATCHED, or REVIEW outcomes and persist results in Gold.

### Pipeline evidence

**Bronze — source data and extraction**

![Bronze extraction output](images/bronze_raw_extract_result.png)

**Silver — structured clinical information**

![Silver processed clinical data](images/silver_processed_clinical.png)

**Vocabulary embeddings**

![Seed vocabulary embeddings](images/seed_vocab_embedding.png)

**Gold — semantic matching results**

![Gold semantic matching](images/gold_semantic_matching.png)

![Concept match status](images/match_status.png)

**Pipeline execution logs**

The execution logs provide a view of the pipeline running through its processing stages and report the outcomes of the run.

![Pipeline execution log — part 1](images/execution_logs1.png)

![Pipeline execution log — part 2](images/execution_logs2.png)

## Technology stack

| Component | Technology |
|---|---|
| Language | Python 3.11 |
| Database | PostgreSQL 16 |
| Vector search | pgvector |
| Local LLM runtime | Ollama |
| Information extraction | Qwen3.5 4B |
| Embeddings | nomic-embed-text |
| Containerisation | Docker Compose |

The pipeline connects to Ollama running on the host machine rather than starting a second model server inside Docker.

## Reliability and data engineering

The project includes several safeguards for repeatable processing:

- **Idempotent ingestion:** logical source keys and SHA-256 hashes identify unchanged and modified records.
- **Incremental updates:** unchanged records are left untouched; changed source records are updated while retaining their internal identifiers.
- **Downstream invalidation:** changes to source notes invalidate derived Silver and Gold records so they can be rebuilt.
- **Retry handling:** transient Ollama request failures are retried with bounded delays.
- **Retry-safe processing:** failed records can be retried without duplicating processing-status rows.
- **Traceability:** source identifiers are carried through the processing layers to support inspection of downstream results.
- **Exit-code reporting:** record-level failures are reflected in the pipeline's process exit status.

Existing databases should be backed up before running ingestion migrations. The pipeline does not automatically remove duplicate logical records when unique indexes cannot be created.

## Matching approach

The matching workflow combines deterministic text normalisation with vector-based retrieval:

1. Normalise the extracted clinical mention.
2. Apply curated aliases and selected ambiguity rules.
3. Generate an embedding for the mention.
4. Retrieve up to five candidates from the corresponding vocabulary domain.
5. Apply matching rules and persist the result.

The current similarity threshold is **0.56**. Ambiguous mentions can be sent for review, while mentions without an acceptable candidate remain unmatched.

Similarity scores are retrieval signals, not calibrated probabilities or proof of clinical equivalence.

## Run locally

### Prerequisites

- Docker Desktop with Docker Compose
- Ollama installed and running
- Python 3.11 for local test execution

Pull the required models:

```powershell
ollama pull qwen3.5:4b
ollama pull nomic-embed-text
```

### Configure

Clone the repository and enter its directory:

```powershell
Copy-Item .env.example .env
```

Set `DB_PASSWORD` in `.env`, then start the database:

```powershell
docker compose up -d db
```

Build and run the pipeline:

```powershell
docker compose build pipeline
docker compose run --rm pipeline
```

The database is exposed on host port `5434` by default. The pipeline connects over the internal Docker Compose network.

To process a smaller batch, set `BATCH_LIMIT=3` in `.env`. Set it to `0` to process all remaining eligible notes.

## Testing

Run the unit and mocked orchestration tests:

```powershell
py -3 -m unittest discover -s tests -v
```

PostgreSQL integration tests use a separate Compose configuration, database (`medical_nlp_test`), and host port (`5544`). They do not use the normal development database volume.

Start the isolated test database:

```powershell
docker compose -f compose.integration.yaml up -d
```

Run the integration-enabled test suite:

```powershell
$env:MEDICAL_NLP_TEST_DATABASE_URL = "postgresql://medical_nlp_test:medical_nlp_test_only@localhost:5544/medical_nlp_test"
py -3 -m unittest discover -s tests -v
Remove-Item Env:MEDICAL_NLP_TEST_DATABASE_URL
```

Stop the test environment:

```powershell
docker compose -f compose.integration.yaml down
```

The integration tests verify that the connection targets `medical_nlp_test` before recreating the project's schemas. They use synthetic data and temporary database storage.

The automated suite does not call a live Ollama model or establish extraction quality, embedding quality, or clinical correctness.

## Demo data and limitations

The repository includes a small, independently authored synthetic dataset:

- `data/sample_notes.csv` — 12 fictional clinical-note examples.
- `data/seed_vocabulary.csv` — illustrative concepts across Condition, Drug, and Measurement domains.

Current limitations include:

- LLM extraction may omit, misclassify, or incorrectly interpret mentions.
- Allergy exclusion uses a lightweight text-section filter.
- Vital-sign plausibility ranges are illustrative data-quality checks.
- Curated aliases and ambiguity rules require ongoing maintenance.
- The similarity threshold has not been clinically validated.
- A reproducible standalone evaluation of extraction and matching quality remains future work.

## Project status

The project is an evolving engineering demonstration. Current work includes incremental Bronze ingestion, legacy source-hash backfill, bounded transient-request retries, retry-safe downstream processing, isolated PostgreSQL integration tests, and pipeline exit-code reporting.

Further work will focus on reproducible evaluation, improved matching assessment, and verified end-to-end run metrics.

## Privacy and licensing

Only synthetic or appropriately licensed data should be used. Do not commit real clinical data, credentials, or private assessment materials.

No open-source license has been added yet. Until one is selected, public visibility does not automatically grant permission to reuse the repository.
