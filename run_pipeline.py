import sys
import time
import requests
import psycopg

from config import (
    DB_CONFIG,
    OLLAMA_BASE_URL,
    EXTRACTION_MODEL,
    EMBEDDING_MODEL,
)

import load_bronze
import embed_vocabulary
import process_batch
import match_concepts


def wait_for_database(max_attempts=30, delay=5):
    print("\nWaiting for PostgreSQL...")

    for attempt in range(1, max_attempts + 1):
        try:
            with psycopg.connect(**DB_CONFIG):
                print("PostgreSQL is ready.")
                return
        except Exception as error:
            print(
                f"PostgreSQL not ready "
                f"({attempt}/{max_attempts}): {error}"
            )
            time.sleep(delay)

    raise RuntimeError("PostgreSQL did not become ready.")


def wait_for_ollama(max_attempts=60, delay=5):
    print("\nWaiting for Ollama and required models...")

    tags_url = f"{OLLAMA_BASE_URL.rstrip('/')}/api/tags"

    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.get(tags_url, timeout=10)
            response.raise_for_status()

            available_models = {
                model["name"]
                for model in response.json().get("models", [])
            }

            required_models = {
                EXTRACTION_MODEL if ":" in EXTRACTION_MODEL
                else f"{EXTRACTION_MODEL}:latest",

                EMBEDDING_MODEL if ":" in EMBEDDING_MODEL
                else f"{EMBEDDING_MODEL}:latest",
            }

            missing_models = required_models - available_models

            if not missing_models:
                print("Ollama is ready.")
                print(f"Available models: {required_models}")
                return

            print(f"Waiting for models: {missing_models}")

        except requests.RequestException as error:
            print(
                f"Ollama not ready "
                f"({attempt}/{max_attempts}): {error}"
            )

        time.sleep(delay)

    raise RuntimeError(
        "Ollama or its required models did not become ready."
    )


def sync_vocabulary():
    print("\nSyncing Bronze vocabulary into Silver...")

    query = """
        INSERT INTO silver.seed_vocabulary AS target (
            vocabulary_row_id,
            seed_concept_id,
            concept_name,
            normalized_name,
            domain_id,
            vocabulary_id
        )
        SELECT
            vocabulary_row_id,
            NULLIF(BTRIM(seed_concept_id), ''),
            concept_name,
            LOWER(
                REGEXP_REPLACE(
                    BTRIM(concept_name),
                    '[[:space:]]+',
                    ' ',
                    'g'
                )
            ),
            NULLIF(BTRIM(domain_id), ''),
            NULLIF(BTRIM(vocabulary_id), '')
        FROM bronze.raw_seed_vocabulary
        ON CONFLICT (vocabulary_row_id) DO UPDATE SET
            seed_concept_id = EXCLUDED.seed_concept_id,
            concept_name = EXCLUDED.concept_name,
            normalized_name = EXCLUDED.normalized_name,
            domain_id = EXCLUDED.domain_id,
            vocabulary_id = EXCLUDED.vocabulary_id,

            embedding = CASE
                WHEN target.seed_concept_id IS DISTINCT FROM EXCLUDED.seed_concept_id
                  OR target.concept_name IS DISTINCT FROM EXCLUDED.concept_name
                  OR target.domain_id IS DISTINCT FROM EXCLUDED.domain_id
                THEN NULL
                ELSE target.embedding
            END,

            embedding_model = CASE
                WHEN target.seed_concept_id IS DISTINCT FROM EXCLUDED.seed_concept_id
                  OR target.concept_name IS DISTINCT FROM EXCLUDED.concept_name
                  OR target.domain_id IS DISTINCT FROM EXCLUDED.domain_id
                THEN NULL
                ELSE target.embedding_model
            END,

            embedded_at = CASE
                WHEN target.seed_concept_id IS DISTINCT FROM EXCLUDED.seed_concept_id
                  OR target.concept_name IS DISTINCT FROM EXCLUDED.concept_name
                  OR target.domain_id IS DISTINCT FROM EXCLUDED.domain_id
                THEN NULL
                ELSE target.embedded_at
            END;
    """

    with psycopg.connect(**DB_CONFIG) as connection:
        with connection.cursor() as cursor:
            cursor.execute(query)
            print(
                f"Vocabulary sync completed. "
                f"Rows affected: {cursor.rowcount}"
            )


def run_stage(stage_name, stage_function):
    print("\n" + "=" * 60)
    print(f"STARTING: {stage_name}")
    print("=" * 60)

    start_time = time.time()

    try:
        result = stage_function()
        elapsed = time.time() - start_time
        print(f"COMPLETED: {stage_name} ({elapsed:.2f} seconds)")
        return result

    except Exception as error:
        elapsed = time.time() - start_time
        print(f"FAILED: {stage_name} ({elapsed:.2f} seconds)")
        print(f"Reason: {error}")
        raise


def main():
    pipeline_start = time.time()

    print("=" * 60)
    print("MEDICAL NLP PIPELINE")
    print("=" * 60)

    wait_for_database()
    wait_for_ollama()

    run_stage("Bronze ingestion", load_bronze.main)
    run_stage("Vocabulary synchronisation", sync_vocabulary)

    embedding_summary = run_stage(
        "Vocabulary embedding",
        embed_vocabulary.main
    )

    if embedding_summary and embedding_summary["failed"] > 0:
        raise RuntimeError(
            "Vocabulary embedding incomplete. "
            f"{embedding_summary['failed']} concepts failed. "
            "Concept matching was not started."
        )

    extraction_summary = run_stage(
        "Clinical note extraction",
        process_batch.main
    )

    matching_summary = run_stage(
        "Concept matching",
        match_concepts.main
    )

    total_elapsed = time.time() - pipeline_start

    has_issues = (
        (extraction_summary and (
            extraction_summary["failed"] > 0
            or extraction_summary["skipped"] > 0
        ))
        or (matching_summary and matching_summary["errors"] > 0)
    )

    print("\n" + "=" * 60)

    if has_issues:
        print("PIPELINE COMPLETED WITH ISSUES")
    else:
        print("PIPELINE COMPLETED SUCCESSFULLY")

    if embedding_summary:
        print(f"Vocabulary embedded: {embedding_summary['success']}")
        print(f"Embedding failures: {embedding_summary['failed']}")

    if extraction_summary:
        print(f"Successful notes: {extraction_summary['success']}")
        print(f"Skipped notes: {extraction_summary['skipped']}")
        print(f"Failed notes: {extraction_summary['failed']}")

    if matching_summary:
        print(f"Mentions processed: {matching_summary['processed']}")
        print(f"Matched: {matching_summary['matched']}")
        print(f"Unmatched: {matching_summary['unmatched']}")
        print(f"Review: {matching_summary['review']}")
        print(f"Matching errors: {matching_summary['errors']}")

    print(f"Total runtime: {total_elapsed:.2f} seconds")
    print("=" * 60)

    # A completed run with record-level failures must still be visible to
    # shells and orchestrators as unsuccessful. Unmatched and REVIEW
    # outcomes are valid matching results, not pipeline execution errors.
    return 1 if has_issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
