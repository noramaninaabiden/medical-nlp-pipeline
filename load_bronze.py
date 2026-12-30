import hashlib
import json
from pathlib import Path

import pandas as pd
import psycopg

from config import DB_CONFIG


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def build_source_hash(record):
    """Return a stable SHA-256 hash for a source record's content."""
    payload = json.dumps(
        record,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def prepare_records(file_path, columns, key_columns):
    """Read, validate and hash CSV rows before writing anything to Bronze."""
    df = pd.read_csv(file_path, dtype=str, keep_default_na=False)
    df = df.rename(columns={"date": "note_date"})

    missing_columns = sorted(set(columns) - set(df.columns))
    if missing_columns:
        raise ValueError(
            f"{file_path} is missing required columns: {missing_columns}"
        )

    df = df[columns]
    records = []
    seen_keys = set()

    for row in df.itertuples(index=False, name=None):
        record = dict(zip(columns, row))
        key_values = tuple(record[column].strip() for column in key_columns)

        if any(not value for value in key_values):
            raise ValueError(
                f"{file_path} contains a row with an empty source key "
                f"({', '.join(key_columns)})."
            )

        if key_values in seen_keys:
            raise ValueError(
                f"{file_path} contains duplicate source key: {key_values}"
            )
        seen_keys.add(key_values)

        # Preserve the original source values, while treating empty CSV
        # fields as SQL NULL in Bronze.
        values = tuple(value if value != "" else None for value in row)
        source_hash = build_source_hash(record)
        records.append((*values, source_hash))

    return records


def ensure_ingestion_schema(connection):
    """Apply the small, backwards-compatible schema change if needed."""
    with connection.cursor() as cursor:
        cursor.execute("""
            ALTER TABLE bronze.raw_clinical_notes
            ADD COLUMN IF NOT EXISTS source_hash TEXT;

            ALTER TABLE bronze.raw_seed_vocabulary
            ADD COLUMN IF NOT EXISTS source_hash TEXT;

            CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_note_version
            ON bronze.raw_clinical_notes (note_id, source_hash)
            WHERE note_id IS NOT NULL AND source_hash IS NOT NULL;

            CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_vocabulary_version
            ON bronze.raw_seed_vocabulary
                (seed_concept_id, domain_id, source_hash)
            WHERE seed_concept_id IS NOT NULL
              AND domain_id IS NOT NULL
              AND source_hash IS NOT NULL;
        """, prepare=False)


def load_csv_to_table(connection, file_path, table_name, columns,
                      key_columns):
    records = prepare_records(file_path, columns, key_columns)

    column_names = ", ".join(columns)
    placeholders = ", ".join(["%s"] * (len(columns) + 1))
    conflict_columns = ", ".join([*key_columns, "source_hash"])

    query = f"""
        INSERT INTO {table_name} ({column_names}, source_hash)
        VALUES ({placeholders})
        ON CONFLICT ({conflict_columns})
        WHERE {" AND ".join(f"{column} IS NOT NULL" for column in
                            [*key_columns, "source_hash"])}
        DO NOTHING
    """

    with connection.cursor() as cursor:
        if records:
            cursor.executemany(query, records)
            inserted = cursor.rowcount
        else:
            inserted = 0

    print(
        f"{file_path.name}: {inserted} new source version(s); "
        f"{len(records) - inserted} unchanged record(s) already present."
    )
    return {"read": len(records), "inserted": inserted,
            "unchanged": len(records) - inserted}


def main():
    notes_file = DATA_DIR / "sample_notes.csv"
    vocabulary_file = DATA_DIR / "seed_vocabulary.csv"

    if not notes_file.exists() or not vocabulary_file.exists():
        raise FileNotFoundError("Required CSV source file is missing.")

    with psycopg.connect(**DB_CONFIG) as connection:
        # Both files are validated before database writes, and both loads
        # commit or roll back together.
        notes = prepare_records(
            notes_file,
            ["note_id", "patient_id", "age", "note_date", "note_text"],
            ["note_id"],
        )
        vocabulary = prepare_records(
            vocabulary_file,
            ["seed_concept_id", "concept_name", "domain_id", "vocabulary_id"],
            ["seed_concept_id", "domain_id"],
        )

        ensure_ingestion_schema(connection)

        note_summary = load_prepared_records(
            connection, notes_file, notes,
            ["note_id", "patient_id", "age", "note_date", "note_text"],
            ["note_id"],
            "bronze.raw_clinical_notes",
        )
        vocabulary_summary = load_prepared_records(
            connection, vocabulary_file, vocabulary,
            ["seed_concept_id", "concept_name", "domain_id", "vocabulary_id"],
            ["seed_concept_id", "domain_id"],
            "bronze.raw_seed_vocabulary",
        )

    print("\nBronze ingestion summary")
    print(f"Clinical notes inserted: {note_summary['inserted']}")
    print(f"Vocabulary rows inserted: {vocabulary_summary['inserted']}")
    print("Bronze ingestion completed successfully.")


def load_prepared_records(connection, file_path, records, columns,
                          key_columns, table_name):
    column_names = ", ".join(columns)
    placeholders = ", ".join(["%s"] * (len(columns) + 1))
    conflict_columns = ", ".join([*key_columns, "source_hash"])
    conflict_predicate = " AND ".join(
        f"{column} IS NOT NULL" for column in [*key_columns, "source_hash"]
    )
    query = f"""
        INSERT INTO {table_name} ({column_names}, source_hash)
        VALUES ({placeholders})
        ON CONFLICT ({conflict_columns})
        WHERE {conflict_predicate}
        DO NOTHING
    """

    with connection.cursor() as cursor:
        if records:
            cursor.executemany(query, records)
            inserted = cursor.rowcount
        else:
            inserted = 0

    total = len(records)
    print(
        f"{file_path.name}: {inserted} new source version(s); "
        f"{total - inserted} unchanged record(s) already present."
    )
    return {"read": total, "inserted": inserted,
            "unchanged": total - inserted}


if __name__ == "__main__":
    main()
