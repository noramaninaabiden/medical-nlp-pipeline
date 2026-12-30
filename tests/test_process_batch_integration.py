"""Real PostgreSQL retry tests.

Opt in by setting MEDICAL_NLP_TEST_DATABASE_URL to a dedicated database URL.
For safety, the database name must be exactly "medical_nlp_test". This module
recreates the bronze/silver/gold schemas in that database only.
"""

import os
import unittest
from urllib.parse import urlparse

import psycopg

import process_batch
from process_batch import get_pending_notes, save_failure, save_success
from load_bronze import sync_notes, sync_vocabulary


DATABASE_URL = os.getenv("MEDICAL_NLP_TEST_DATABASE_URL")
EXPECTED_DATABASE = "medical_nlp_test"


@unittest.skipUnless(
    DATABASE_URL,
    "Set MEDICAL_NLP_TEST_DATABASE_URL to run isolated PostgreSQL tests",
)
class PostgreSQLRetryIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        parsed = urlparse(DATABASE_URL)
        database_name = parsed.path.lstrip("/")
        if database_name != EXPECTED_DATABASE:
            raise RuntimeError(
                "Refusing to run destructive integration setup: "
                f"database must be named {EXPECTED_DATABASE!r}, "
                f"not {database_name!r}."
            )

        cls.connection = psycopg.connect(DATABASE_URL)
        with cls.connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            actual_database = cursor.fetchone()[0]
            if actual_database != EXPECTED_DATABASE:
                raise RuntimeError(
                    f"Connected to unexpected database {actual_database!r}"
                )

            # This database is dedicated to integration tests. Recreate only
            # its project schemas so the schema always matches init.sql.
            cursor.execute(
                "DROP SCHEMA IF EXISTS gold CASCADE; "
                "DROP SCHEMA IF EXISTS silver CASCADE; "
                "DROP SCHEMA IF EXISTS bronze CASCADE;",
                prepare=False,
            )
            with open("database/init.sql", encoding="utf-8") as schema_file:
                cursor.execute(schema_file.read(), prepare=False)
        cls.connection.commit()

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def setUp(self):
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                TRUNCATE TABLE
                    gold.concept_matches,
                    silver.conditions,
                    silver.medications,
                    silver.vitals,
                    silver.processed_notes,
                    bronze.raw_extraction_results,
                    bronze.raw_clinical_notes,
                    bronze.raw_seed_vocabulary
                RESTART IDENTITY CASCADE
                """
            )
        self.connection.commit()

    def seed_existing_success(self):
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO bronze.raw_clinical_notes
                    (note_id, patient_id, note_text, source_row_id)
                VALUES ('NOTE-42', 'PATIENT-7', 'Synthetic note', 42)
                """
            )
            cursor.execute(
                """
                INSERT INTO silver.conditions
                    (source_row_id, note_id, condition_name)
                VALUES (42, 'NOTE-42', 'Old condition')
                RETURNING condition_id
                """
            )
            old_condition_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO silver.medications
                    (source_row_id, note_id, medication_name)
                VALUES (42, 'NOTE-42', 'Old medication')
                RETURNING medication_id
                """
            )
            old_medication_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO silver.vitals
                    (source_row_id, note_id, systolic_bp)
                VALUES (42, 'NOTE-42', 999)
                """
            )
            cursor.execute(
                """
                INSERT INTO silver.processed_notes
                    (source_row_id, note_id, patient_id, processing_status)
                VALUES (42, 'NOTE-42', 'PATIENT-7', 'success')
                """
            )
            cursor.execute(
                """
                INSERT INTO gold.concept_matches (
                    condition_id, source_row_id, note_id, mention_type,
                    lexical_variant, matching_text, matched_concept_id,
                    concept_name, match_status, embedding_model
                )
                VALUES (
                    %s, 42, 'NOTE-42', 'Condition', 'Old condition',
                    'old condition', '0', NULL, 'UNMATCHED', 'test-model'
                )
                """,
                (old_condition_id,),
            )
            cursor.execute(
                """
                INSERT INTO gold.concept_matches (
                    medication_id, source_row_id, note_id, mention_type,
                    lexical_variant, matching_text, matched_concept_id,
                    concept_name, match_status, embedding_model
                )
                VALUES (
                    %s, 42, 'NOTE-42', 'Drug', 'Old medication',
                    'old medication', '0', NULL, 'UNMATCHED', 'test-model'
                )
                """,
                (old_medication_id,),
            )
            cursor.execute(
                """
                INSERT INTO bronze.raw_extraction_results
                    (source_row_id, note_id, model_name, raw_response,
                     extraction_status)
                VALUES (42, 'NOTE-42', 'test-model', 'old response', 'success')
                """
            )
        self.connection.commit()

    def successful_payload(self):
        return {
            "conditions": ["Hypertension"],
            "medications": ["Metformin 500 mg"],
            "vitals": {
                "systolic_bp": 120,
                "diastolic_bp": 80,
                "heart_rate": 72,
                "resp_rate": 16,
                "temp_c": 36.8,
                "spo2": 98,
            },
        }

    def test_retry_replaces_gold_and_silver_but_preserves_bronze_history(self):
        self.seed_existing_success()

        with self.connection.transaction():
            save_success(
                self.connection, 42, "NOTE-42", "PATIENT-7",
                self.successful_payload(), '{"attempt": "new"}',
            )

        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT condition_name FROM silver.conditions
                WHERE source_row_id = 42
                """
            )
            self.assertEqual(cursor.fetchall(), [("Hypertension",)])

            cursor.execute(
                """
                SELECT medication_name FROM silver.medications
                WHERE source_row_id = 42
                """
            )
            self.assertEqual(cursor.fetchall(), [("Metformin 500 mg",)])

            cursor.execute(
                "SELECT systolic_bp FROM silver.vitals WHERE source_row_id = 42"
            )
            self.assertEqual(cursor.fetchone(), (120,))

            cursor.execute(
                "SELECT COUNT(*) FROM gold.concept_matches WHERE source_row_id = 42"
            )
            self.assertEqual(cursor.fetchone()[0], 0)

            cursor.execute(
                """
                SELECT COUNT(*) FROM bronze.raw_extraction_results
                WHERE source_row_id = 42
                """
            )
            self.assertEqual(cursor.fetchone()[0], 2)

            cursor.execute(
                """
                SELECT processing_status, error_message
                FROM silver.processed_notes WHERE source_row_id = 42
                """
            )
            self.assertEqual(cursor.fetchone(), ("success", None))

    def test_failed_note_can_be_retried_successfully(self):
        with self.connection.transaction():
            save_failure(
                self.connection, 42, "NOTE-42", "PATIENT-7",
                "Synthetic first-attempt failure", "partial response",
            )

        with self.connection.transaction():
            save_success(
                self.connection, 42, "NOTE-42", "PATIENT-7",
                self.successful_payload(), '{"attempt": "retry"}',
            )

        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT processing_status, error_message
                FROM silver.processed_notes WHERE source_row_id = 42
                """
            )
            self.assertEqual(cursor.fetchone(), ("success", None))

            cursor.execute(
                """
                SELECT extraction_status
                FROM bronze.raw_extraction_results
                WHERE source_row_id = 42
                ORDER BY extraction_id
                """
            )
            self.assertEqual(
                cursor.fetchall(),
                [("failed",), ("success",)],
            )


    def test_batch_limit_prioritises_never_attempted_notes_over_failures(self):
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO bronze.raw_clinical_notes
                    (source_row_id, note_id, patient_id, note_text)
                VALUES
                    (1, 'NOTE-1', 'PATIENT-1', 'Failed note'),
                    (2, 'NOTE-2', 'PATIENT-2', 'New note A'),
                    (3, 'NOTE-3', 'PATIENT-3', 'Skipped note'),
                    (4, 'NOTE-4', 'PATIENT-4', 'Successful note'),
                    (5, 'NOTE-5', 'PATIENT-5', 'New note B')
                """
            )
            cursor.execute(
                """
                INSERT INTO silver.processed_notes
                    (source_row_id, note_id, patient_id, processing_status)
                VALUES
                    (1, 'NOTE-1', 'PATIENT-1', 'failed'),
                    (3, 'NOTE-3', 'PATIENT-3', 'skipped'),
                    (4, 'NOTE-4', 'PATIENT-4', 'success')
                """
            )
        self.connection.commit()

        original_batch_limit = process_batch.BATCH_LIMIT
        try:
            process_batch.BATCH_LIMIT = 2
            pending = get_pending_notes(self.connection)
        finally:
            process_batch.BATCH_LIMIT = original_batch_limit

        self.assertEqual(
            [row[0] for row in pending],
            [2, 5],
            "New notes should fill the limited batch before failed notes retry.",
        )

    def test_rollback_restores_previous_downstream_records(self):
        self.seed_existing_success()

        try:
            save_success(
                self.connection, 42, "NOTE-42", "PATIENT-7",
                self.successful_payload(), '{"attempt": "rolled back"}',
            )
            self.connection.rollback()
        except Exception:
            self.connection.rollback()
            raise

        with self.connection.cursor() as cursor:
            cursor.execute(
                "SELECT condition_name FROM silver.conditions WHERE source_row_id = 42"
            )
            self.assertEqual(cursor.fetchall(), [("Old condition",)])

            cursor.execute(
                "SELECT medication_name FROM silver.medications WHERE source_row_id = 42"
            )
            self.assertEqual(cursor.fetchall(), [("Old medication",)])

            cursor.execute(
                "SELECT COUNT(*) FROM gold.concept_matches WHERE source_row_id = 42"
            )
            self.assertEqual(cursor.fetchone()[0], 2)

            cursor.execute(
                """
                SELECT COUNT(*) FROM bronze.raw_extraction_results
                WHERE source_row_id = 42
                """
            )
            self.assertEqual(cursor.fetchone()[0], 1)


    def test_note_ingestion_is_idempotent_and_updates_in_place(self):
        from pathlib import Path

        first = (
            (("NOTE-INGEST-1",),
             ("NOTE-INGEST-1", "PATIENT-1", "40", "2026-01-01", "Original note"),
             "hash-original"),
        )
        second = (
            (("NOTE-INGEST-1",),
             ("NOTE-INGEST-1", "PATIENT-1", "40", "2026-01-01", "Updated note"),
             "hash-updated"),
        )

        with self.connection.transaction():
            initial = sync_notes(self.connection, first)
        self.assertEqual(initial, {"inserted": 1, "updated": 0, "unchanged": 0})

        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT source_row_id FROM bronze.raw_clinical_notes
                WHERE note_id = 'NOTE-INGEST-1'
            """)
            original_id = cursor.fetchone()[0]

        with self.connection.transaction():
            repeated = sync_notes(self.connection, first)
        self.assertEqual(repeated, {"inserted": 0, "updated": 0, "unchanged": 1})

        with self.connection.transaction():
            changed = sync_notes(self.connection, second)
        self.assertEqual(changed, {"inserted": 0, "updated": 1, "unchanged": 0})

        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT source_row_id, note_text FROM bronze.raw_clinical_notes
                WHERE note_id = 'NOTE-INGEST-1'
            """)
            self.assertEqual(cursor.fetchone(), (original_id, "Updated note"))
            cursor.execute("""
                SELECT COUNT(*) FROM bronze.raw_clinical_notes
                WHERE note_id = 'NOTE-INGEST-1'
            """)
            self.assertEqual(cursor.fetchone()[0], 1)

    def test_changed_note_invalidates_previous_derived_results(self):
        from load_bronze import sync_notes

        with self.connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO bronze.raw_clinical_notes
                    (source_row_id, note_id, patient_id, note_text, source_hash)
                VALUES (77, 'NOTE-77', 'PATIENT-77', 'Old note', 'old-hash')
            """)
            cursor.execute("""
                INSERT INTO silver.conditions
                    (source_row_id, note_id, condition_name)
                VALUES (77, 'NOTE-77', 'Old condition')
                RETURNING condition_id
            """)
            condition_id = cursor.fetchone()[0]
            cursor.execute("""
                INSERT INTO gold.concept_matches (
                    condition_id, source_row_id, note_id, mention_type,
                    lexical_variant, matching_text, matched_concept_id,
                    concept_name, match_status, embedding_model
                )
                VALUES (%s, 77, 'NOTE-77', 'Condition', 'Old condition',
                        'old condition', '0', NULL, 'UNMATCHED', 'test-model')
            """, (condition_id,))
            cursor.execute("""
                INSERT INTO silver.processed_notes
                    (source_row_id, note_id, patient_id, processing_status)
                VALUES (77, 'NOTE-77', 'PATIENT-77', 'success')
            """)
        self.connection.commit()

        changed = (
            (("NOTE-77",),
             ("NOTE-77", "PATIENT-77", None, None, "Updated note"),
             "new-hash"),
        )
        with self.connection.transaction():
            summary = sync_notes(self.connection, changed)

        self.assertEqual(summary["updated"], 1)
        with self.connection.cursor() as cursor:
            for table in (
                "silver.conditions", "silver.medications", "silver.vitals",
                "silver.processed_notes", "gold.concept_matches",
            ):
                cursor.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE source_row_id = 77"
                )
                self.assertEqual(cursor.fetchone()[0], 0, table)

    def test_vocabulary_ingestion_updates_existing_logical_record(self):
        from load_bronze import sync_vocabulary

        first = (
            (("C-INGEST-1", "Condition"),
             ("C-INGEST-1", "Old concept", "Condition", "DEMO"),
             "vocab-old"),
        )
        second = (
            (("C-INGEST-1", "Condition"),
             ("C-INGEST-1", "Updated concept", "Condition", "DEMO"),
             "vocab-new"),
        )
        with self.connection.transaction():
            self.assertEqual(sync_vocabulary(self.connection, first)["inserted"], 1)
        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT vocabulary_row_id FROM bronze.raw_seed_vocabulary
                WHERE seed_concept_id = 'C-INGEST-1' AND domain_id = 'Condition'
            """)
            original_id = cursor.fetchone()[0]

        with self.connection.transaction():
            self.assertEqual(sync_vocabulary(self.connection, second)["updated"], 1)

        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT vocabulary_row_id, concept_name
                FROM bronze.raw_seed_vocabulary
                WHERE seed_concept_id = 'C-INGEST-1' AND domain_id = 'Condition'
            """)
            self.assertEqual(cursor.fetchone(), (original_id, "Updated concept"))



    def test_legacy_note_hash_backfill_preserves_existing_outputs(self):
        from load_bronze import build_source_hash, sync_notes

        record = {
            "note_id": "LEGACY-1", "patient_id": "PATIENT-1",
            "age": "40", "note_date": "2026-01-01",
            "note_text": "Existing unchanged note",
        }
        source_hash = build_source_hash(record)
        with self.connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO bronze.raw_clinical_notes
                    (note_id, patient_id, age, note_date, note_text, source_row_id)
                VALUES ('LEGACY-1', 'PATIENT-1', '40', '2026-01-01',
                        'Existing unchanged note', 91)
            """)
            cursor.execute("""
                INSERT INTO silver.conditions
                    (source_row_id, note_id, condition_name)
                VALUES (91, 'LEGACY-1', 'Existing diagnosis')
            """)
        self.connection.commit()

        prepared = (
            (("LEGACY-1",),
             ("LEGACY-1", "PATIENT-1", "40", "2026-01-01",
              "Existing unchanged note"),
             source_hash),
        )
        with self.connection.transaction():
            summary = sync_notes(self.connection, prepared)

        self.assertEqual(summary, {"inserted": 0, "updated": 0, "unchanged": 1})
        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT source_hash FROM bronze.raw_clinical_notes
                WHERE source_row_id = 91
            """)
            self.assertEqual(cursor.fetchone()[0], source_hash)
            cursor.execute("""
                SELECT condition_name FROM silver.conditions
                WHERE source_row_id = 91
            """)
            self.assertEqual(cursor.fetchone(), ("Existing diagnosis",))

    def test_legacy_vocabulary_hash_backfill_preserves_row(self):
        from load_bronze import build_source_hash, sync_vocabulary

        record = {
            "seed_concept_id": "LEGACY-C1", "concept_name": "Legacy concept",
            "domain_id": "Condition", "vocabulary_id": "DEMO",
        }
        source_hash = build_source_hash(record)
        with self.connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO bronze.raw_seed_vocabulary
                    (seed_concept_id, concept_name, domain_id, vocabulary_id,
                     vocabulary_row_id)
                VALUES ('LEGACY-C1', 'Legacy concept', 'Condition', 'DEMO', 92)
            """)
        self.connection.commit()

        prepared = (
            (("LEGACY-C1", "Condition"),
             ("LEGACY-C1", "Legacy concept", "Condition", "DEMO"),
             source_hash),
        )
        with self.connection.transaction():
            summary = sync_vocabulary(self.connection, prepared)

        self.assertEqual(summary, {"inserted": 0, "updated": 0, "unchanged": 1})
        with self.connection.cursor() as cursor:
            cursor.execute("""
                SELECT vocabulary_row_id, source_hash
                FROM bronze.raw_seed_vocabulary
                WHERE seed_concept_id = 'LEGACY-C1'
            """)
            self.assertEqual(cursor.fetchone(), (92, source_hash))


if __name__ == "__main__":
    unittest.main()
