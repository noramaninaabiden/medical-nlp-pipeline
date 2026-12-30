
import pandas as pd
import psycopg
from pathlib import Path

from config import DB_CONFIG


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def load_csv_to_table(connection, file_path, table_name, columns):
    df = pd.read_csv(file_path, dtype=str, keep_default_na=False)
    df = df.rename(columns={"date": "note_date"})
    df = df[columns]

    records = [
        tuple(None if value == "" else value for value in row)
        for row in df.itertuples(index=False, name=None)
    ]

    placeholders = ", ".join(["%s"] * len(columns))
    column_names = ", ".join(columns)

    query = f"""
        INSERT INTO {table_name} ({column_names})
        VALUES ({placeholders})
    """

    with connection.cursor() as cursor:
        cursor.executemany(query, records)

    print(f"Loaded {len(records)} rows into {table_name}")


def main():
    notes_file = DATA_DIR / "sample_notes.csv"
    vocabulary_file = DATA_DIR / "seed_vocabulary.csv"

    if not notes_file.exists() or not vocabulary_file.exists():
        raise FileNotFoundError("Required CSV source file is missing.")

    with psycopg.connect(**DB_CONFIG) as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    (SELECT COUNT(*) FROM bronze.raw_clinical_notes),
                    (SELECT COUNT(*) FROM bronze.raw_seed_vocabulary);
            """)

            notes_count, vocabulary_count = cursor.fetchone()

        if notes_count > 0 and vocabulary_count > 0:
            print("Bronze source tables already contain data.")
            print("Skipping ingestion to preserve existing records.")
            return

        if notes_count > 0 or vocabulary_count > 0:
            raise RuntimeError(
                "Inconsistent Bronze state: only one source table "
                "contains data. Manual investigation is required."
            )

        load_csv_to_table(
            connection,
            notes_file,
            "bronze.raw_clinical_notes",
            ["note_id", "patient_id", "age", "note_date", "note_text"]
        )

        load_csv_to_table(
            connection,
            vocabulary_file,
            "bronze.raw_seed_vocabulary",
            [
                "seed_concept_id",
                "concept_name",
                "domain_id",
                "vocabulary_id"
            ]
        )

    print("Bronze ingestion completed successfully.")


if __name__ == "__main__":
    main()
