import unittest

from process_batch import save_success, save_skipped


class RecordingCursor:
    def __init__(self, statements):
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        self.statements.append((" ".join(query.split()), params))


class RecordingConnection:
    def __init__(self):
        self.statements = []

    def cursor(self):
        return RecordingCursor(self.statements)


class ProcessingRetryTests(unittest.TestCase):
    def test_success_rebuilds_downstream_records_in_dependency_order(self):
        connection = RecordingConnection()
        extracted = {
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

        save_success(
            connection,
            source_row_id=42,
            note_id="NOTE-42",
            patient_id="PATIENT-7",
            extracted=extracted,
            raw_output='{"conditions":["Hypertension"]}',
        )

        statements = [query for query, _ in connection.statements]
        cleanup = [
            "DELETE FROM gold.concept_matches WHERE source_row_id = %s",
            "DELETE FROM silver.conditions WHERE source_row_id = %s",
            "DELETE FROM silver.medications WHERE source_row_id = %s",
            "DELETE FROM silver.vitals WHERE source_row_id = %s",
        ]
        cleanup_positions = [statements.index(query) for query in cleanup]
        self.assertEqual(cleanup_positions, sorted(cleanup_positions))

        first_insert = next(
            index for index, query in enumerate(statements)
            if query.startswith("INSERT INTO")
        )
        self.assertEqual(first_insert, len(cleanup))

        # Bronze keeps every extraction attempt for traceability.
        self.assertTrue(any(
            query.startswith("INSERT INTO bronze.raw_extraction_results")
            for query in statements
        ))
        self.assertFalse(any(
            query.startswith("DELETE FROM bronze.raw_extraction_results")
            for query in statements
        ))

        # One processing-status row is maintained per source row.
        self.assertTrue(any(
            query.startswith("INSERT INTO silver.processed_notes")
            and "ON CONFLICT (source_row_id) DO UPDATE" in query
            for query in statements
        ))

    def test_skipped_status_uses_upsert_for_existing_source_row(self):
        connection = RecordingConnection()

        save_skipped(
            connection,
            source_row_id=42,
            note_id="NOTE-42",
            patient_id="PATIENT-7",
            reason="Empty source note",
        )

        statements = [query for query, _ in connection.statements]
        status_insert = next(
            query for query in statements
            if query.startswith("INSERT INTO silver.processed_notes")
        )
        self.assertIn(
            "ON CONFLICT (source_row_id) DO UPDATE",
            status_insert,
        )


if __name__ == "__main__":
    unittest.main()
