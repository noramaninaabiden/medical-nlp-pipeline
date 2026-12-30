import tempfile
import unittest
from pathlib import Path

from load_bronze import build_source_hash, prepare_records


class BronzeIngestionPreparationTests(unittest.TestCase):
    def write_csv(self, content):
        handle = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".csv", delete=False
        )
        handle.write(content)
        handle.close()
        path = Path(handle.name)
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def test_hash_is_stable(self):
        record = {"note_id": "N-1", "note_text": "Synthetic note"}
        self.assertEqual(build_source_hash(record), build_source_hash(record))

    def test_hash_changes_when_content_changes(self):
        self.assertNotEqual(
            build_source_hash({"note_id": "N-1", "note_text": "Old"}),
            build_source_hash({"note_id": "N-1", "note_text": "New"}),
        )

    def test_prepares_rows_and_maps_empty_values_to_null(self):
        path = self.write_csv(
            "note_id,patient_id,age,date,note_text\n"
            "N-1,P-1,42,2026-01-01,Synthetic note\n"
        )
        rows = prepare_records(
            path, ["note_id", "patient_id", "age", "note_date", "note_text"],
            ["note_id"],
        )
        self.assertEqual(rows[0][0], ("N-1",))
        self.assertEqual(rows[0][1], ("N-1", "P-1", "42", "2026-01-01", "Synthetic note"))
        self.assertEqual(len(rows[0][2]), 64)

    def test_rejects_missing_source_key(self):
        path = self.write_csv(
            "note_id,patient_id,age,date,note_text\n"
            ",P-1,42,2026-01-01,Synthetic note\n"
        )
        with self.assertRaisesRegex(ValueError, "empty source key"):
            prepare_records(
                path, ["note_id", "patient_id", "age", "note_date", "note_text"],
                ["note_id"],
            )

    def test_rejects_duplicate_source_keys(self):
        path = self.write_csv(
            "note_id,patient_id,age,date,note_text\n"
            "N-1,P-1,42,2026-01-01,First\n"
            "N-1,P-1,42,2026-01-02,Second\n"
        )
        with self.assertRaisesRegex(ValueError, "duplicate source key"):
            prepare_records(
                path, ["note_id", "patient_id", "age", "note_date", "note_text"],
                ["note_id"],
            )


if __name__ == "__main__":
    unittest.main()
