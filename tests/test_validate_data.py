import unittest

from validate_data import (
    extract_vitals,
    normalize_mentions,
    remove_allergy_medications,
    validate_extraction,
    validate_vitals,
)


class ValidationTests(unittest.TestCase):
    def test_fahrenheit_is_converted_to_celsius(self):
        vitals = extract_vitals("Temp 98.6 F")
        self.assertAlmostEqual(vitals["temp_c"], 37.0, places=1)

    def test_missing_vitals_are_none(self):
        vitals = extract_vitals("No observations documented.")
        self.assertIsNone(vitals["heart_rate"])
        self.assertIsNone(vitals["temp_c"])

    def test_implausible_vital_is_null(self):
        result = validate_vitals({
            "systolic_bp": 999,
            "diastolic_bp": 80,
            "heart_rate": 70,
            "resp_rate": 16,
            "temp_c": 37,
            "spo2": 98,
        })
        self.assertIsNone(result["systolic_bp"])
        self.assertEqual(result["diastolic_bp"], 80)

    def test_allergy_listed_medication_is_removed(self):
        medications = ["loratadine 10 mg", "penicillin 500 mg"]
        note = "ALLERGIES: penicillin (rash)\nAssessment: allergic rhinitis"
        self.assertEqual(
            remove_allergy_medications(medications, note),
            ["loratadine 10 mg"],
        )

    def test_dict_mentions_are_normalised(self):
        payload = {
            "conditions": [{"diagnosis": "Hypertension"}],
            "medications": [{"name": "Lisinopril", "dosage": "10 mg"}],
        }
        normalised = normalize_mentions(payload)
        self.assertEqual(normalised["conditions"], ["Hypertension"])
        self.assertEqual(normalised["medications"], ["Lisinopril 10 mg"])

    def test_extraction_schema_validation(self):
        payload = {
            "conditions": [],
            "medications": [],
            "vitals": {
                "systolic_bp": None,
                "diastolic_bp": None,
                "heart_rate": None,
                "resp_rate": None,
                "temp_c": None,
                "spo2": None,
            },
        }
        self.assertTrue(validate_extraction(payload))


if __name__ == "__main__":
    unittest.main()
