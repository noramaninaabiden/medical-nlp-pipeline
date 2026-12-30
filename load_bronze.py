import hashlib
import json
from pathlib import Path

import pandas as pd
import psycopg

from config import DB_CONFIG


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def build_source_hash(record):
    payload = json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def prepare_records(file_path, columns, key_columns):
    df = pd.read_csv(file_path, dtype=str, keep_default_na=False)
    df = df.rename(columns={"date": "note_date"})
    missing = sorted(set(columns) - set(df.columns))
    if missing:
        raise ValueError(f"{file_path} is missing required columns: {missing}")
    df = df[columns]

    records = []
    seen = set()
    for row in df.itertuples(index=False, name=None):
        record = dict(zip(columns, row))
        key = tuple(record[column].strip() for column in key_columns)
        if any(not value for value in key):
            raise ValueError(
                f"{file_path} contains an empty source key ({', '.join(key_columns)})."
            )
        if key in seen:
            raise ValueError(f"{file_path} contains duplicate source key: {key}")
        seen.add(key)
        values = tuple(value if value != "" else None for value in row)
        records.append((key, values, build_source_hash(record)))
    return records


def ensure_ingestion_schema(connection):
    with connection.cursor() as cursor:
        cursor.execute("""
            ALTER TABLE bronze.raw_clinical_notes
                ADD COLUMN IF NOT EXISTS source_hash TEXT;
            ALTER TABLE bronze.raw_seed_vocabulary
                ADD COLUMN IF NOT EXISTS source_hash TEXT;

            CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_note_source_key
                ON bronze.raw_clinical_notes (note_id)
                WHERE note_id IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_vocabulary_source_key
                ON bronze.raw_seed_vocabulary (seed_concept_id, domain_id)
                WHERE seed_concept_id IS NOT NULL AND domain_id IS NOT NULL;
        """, prepare=False)


def sync_notes(connection, records):
    inserted = updated = unchanged = 0
    columns = ["note_id", "patient_id", "age", "note_date", "note_text"]
    with connection.cursor() as cursor:
        for key, values, source_hash in records:
            cursor.execute("""
                SELECT source_row_id, source_hash,
                       patient_id, age, note_date, note_text
                FROM bronze.raw_clinical_notes
                WHERE note_id = %s
                FOR UPDATE
            """, key)
            existing = cursor.fetchone()

            if existing is None:
                cursor.execute("""
                    INSERT INTO bronze.raw_clinical_notes
                        (note_id, patient_id, age, note_date, note_text, source_hash)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, (*values, source_hash))
                inserted += 1
                continue

            source_row_id, old_hash, *old_values = existing
            if old_hash == source_hash:
                unchanged += 1
                continue

            # Backfill hashes for records created before this feature. If
            # their stored content matches the CSV, preserve all existing
            # downstream results instead of treating the migration as a change.
            if old_hash is None:
                stored_values = tuple(
                    value if value is not None else "" for value in old_values
                )
                incoming_values = tuple(
                    value if value is not None else "" for value in values[1:]
                )
                if stored_values == incoming_values:
                    cursor.execute("""
                        UPDATE bronze.raw_clinical_notes
                        SET source_hash = %s
                        WHERE source_row_id = %s
                    """, (source_hash, source_row_id))
                    unchanged += 1
                    continue

            # Remove derived data tied to the previous note content. Preserve
            # Bronze extraction attempts as an audit history.
            cursor.execute(
                "DELETE FROM gold.concept_matches WHERE source_row_id = %s",
                (source_row_id,),
            )
            cursor.execute(
                "DELETE FROM silver.conditions WHERE source_row_id = %s",
                (source_row_id,),
            )
            cursor.execute(
                "DELETE FROM silver.medications WHERE source_row_id = %s",
                (source_row_id,),
            )
            cursor.execute(
                "DELETE FROM silver.vitals WHERE source_row_id = %s",
                (source_row_id,),
            )
            cursor.execute(
                "DELETE FROM silver.processed_notes WHERE source_row_id = %s",
                (source_row_id,),
            )
            cursor.execute("""
                UPDATE bronze.raw_clinical_notes
                SET patient_id = %s, age = %s, note_date = %s,
                    note_text = %s, source_hash = %s,
                    ingested_at = CURRENT_TIMESTAMP
                WHERE source_row_id = %s
            """, (*values[1:], source_hash, source_row_id))
            updated += 1

    return {"inserted": inserted, "updated": updated, "unchanged": unchanged}


def sync_vocabulary(connection, records):
    inserted = updated = unchanged = 0
    with connection.cursor() as cursor:
        for key, values, source_hash in records:
            cursor.execute("""
                SELECT vocabulary_row_id, source_hash,
                       concept_name, vocabulary_id
                FROM bronze.raw_seed_vocabulary
                WHERE seed_concept_id = %s AND domain_id = %s
                FOR UPDATE
            """, key)
            existing = cursor.fetchone()

            if existing is None:
                cursor.execute("""
                    INSERT INTO bronze.raw_seed_vocabulary
                        (seed_concept_id, concept_name, domain_id,
                         vocabulary_id, source_hash)
                    VALUES (%s, %s, %s, %s, %s)
                """, (*values, source_hash))
                inserted += 1
                continue

            row_id, old_hash, old_concept_name, old_vocabulary_id = existing
            if old_hash == source_hash:
                unchanged += 1
                continue

            if old_hash is None and (
                old_concept_name == values[1]
                and old_vocabulary_id == values[3]
            ):
                cursor.execute("""
                    UPDATE bronze.raw_seed_vocabulary
                    SET source_hash = %s
                    WHERE vocabulary_row_id = %s
                """, (source_hash, row_id))
                unchanged += 1
                continue

            cursor.execute("""
                UPDATE bronze.raw_seed_vocabulary
                SET concept_name = %s, vocabulary_id = %s,
                    source_hash = %s, ingested_at = CURRENT_TIMESTAMP
                WHERE vocabulary_row_id = %s
            """, (values[1], values[3], source_hash, row_id))
            updated += 1

    return {"inserted": inserted, "updated": updated, "unchanged": unchanged}


def main():
    notes_file = DATA_DIR / "sample_notes.csv"
    vocabulary_file = DATA_DIR / "seed_vocabulary.csv"
    if not notes_file.exists() or not vocabulary_file.exists():
        raise FileNotFoundError("Required CSV source file is missing.")

    note_records = prepare_records(
        notes_file,
        ["note_id", "patient_id", "age", "note_date", "note_text"],
        ["note_id"],
    )
    vocabulary_records = prepare_records(
        vocabulary_file,
        ["seed_concept_id", "concept_name", "domain_id", "vocabulary_id"],
        ["seed_concept_id", "domain_id"],
    )

    with psycopg.connect(**DB_CONFIG) as connection:
        ensure_ingestion_schema(connection)
        note_summary = sync_notes(connection, note_records)
        vocabulary_summary = sync_vocabulary(connection, vocabulary_records)

    print("\nBronze ingestion summary")
    print(f"Clinical notes: {note_summary}")
    print(f"Vocabulary: {vocabulary_summary}")
    print("Bronze ingestion completed successfully.")
    return {"notes": note_summary, "vocabulary": vocabulary_summary}


if __name__ == "__main__":
    main()
