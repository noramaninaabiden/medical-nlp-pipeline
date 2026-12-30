# Medical NLP Pipeline

An end-to-end clinical NLP and semantic concept-matching pipeline built with Python, a locally hosted large language model, text embeddings, PostgreSQL, and pgvector.

> **Project status:** Independent portfolio rebuild in progress. The public demo dataset, reproducible setup, automated tests, and refreshed diagrams are being prepared.

## Overview

Clinical notes contain useful information in unstructured text. This project explores a data-engineering workflow for extracting selected clinical mentions and mapping them to canonical vocabulary concepts.

The pipeline combines:

1. **Clinical information extraction** — use a locally hosted LLM to identify condition and medication mentions in synthetic clinical notes.
2. **Semantic concept matching** — generate text embeddings and retrieve similar canonical concepts with PostgreSQL and pgvector.
3. **Traceable data processing** — organise source records, processed clinical data, and matching outputs into Bronze, Silver, and Gold layers.

This is an information extraction and data engineering demonstration. It is **not** a diagnostic system, clinical decision-support tool, or substitute for professional clinical judgement.

## Architecture

```mermaid
flowchart TD
    A["Synthetic clinical notes"] --> B["Bronze: source notes and raw extraction"]
    B --> C["LLM extraction"]
    C --> D["Silver: structured mentions and vitals"]
    E["Canonical vocabulary"] --> F["Vocabulary normalisation and embeddings"]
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

- Python
- PostgreSQL 16
- pgvector
- Ollama
- Qwen3.5 4B for local LLM-based extraction
- nomic-embed-text for text embeddings (768 dimensions)
- Docker Compose

The final setup guide will document the supported local Ollama arrangement and required model downloads.

## Matching approach

The matching workflow combines deterministic text handling with vector retrieval:

1. Preserve the original mention and prepare normalised matching text.
2. Apply curated aliases and selected ambiguity rules.
3. Generate an embedding for the normalised mention.
4. Retrieve up to five candidates from the corresponding vocabulary domain using cosine similarity.
5. Apply the matching decision rules and persist the outcome.

The current implementation uses a similarity threshold of 0.56. Explicitly ambiguous terms can be sent for review; mentions without an acceptable candidate remain unmatched. The similarity margin is recorded for analysis but is not currently part of the production decision rule.

A cosine similarity score is a retrieval signal, **not a calibrated probability or measure of clinical correctness**.

## Evaluation

A manually curated retrieval evaluation script is included in the project lineage. It contains positive, negative, and ambiguous examples. Its current positive-case metrics assess whether expected concepts appear in the retrieved top-five candidates.

The existing evaluation does not measure the correctness of production rejection decisions for negative or ambiguous cases, and it does not establish clinical accuracy. Reproducible evaluation results and an expanded test suite will be published here after the independent demo environment is finalised.

## Data and privacy

The public version is being prepared with independently authored synthetic example notes and vocabulary data. No real patient records are intended to be used.

Do not commit real clinical data, credentials, private assessment materials, or datasets whose redistribution rights are unclear.

## Limitations

- LLM extraction can omit, misclassify, or incorrectly interpret mentions.
- Semantic similarity does not establish that two clinical concepts are equivalent.
- Curated aliases and ambiguity rules require maintenance.
- The current similarity threshold is a configurable heuristic, not a clinically validated threshold.
- The project is an educational engineering demonstration and has not been validated for clinical use.

## Repository status

The repository is being rebuilt as a standalone public project. Setup instructions, demo data, automated tests, refreshed architecture assets, and measured evaluation results will be added as they are verified.

## License

No license has been added yet. Until a license is selected, the repository is publicly viewable but reuse is not automatically granted.
