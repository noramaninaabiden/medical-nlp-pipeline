import re

def normalize_mentions(data):
    for field in ["conditions", "medications"]:
        normalized = []

        for item in data[field]:
            if isinstance(item, str):
                normalized.append(item)
                continue

            if not isinstance(item, dict):
                raise ValueError(f"Invalid item in {field}: {item}")

            if field == "conditions":
                name = (
                    item.get("diagnosis")
                    or item.get("diagnosis_name")
                    or item.get("condition")
                    or item.get("condition_name")
                    or item.get("name")
                    or item.get("description")
                    or item.get("text")
                    or item.get("value")
                )

                if not name:
                    raise ValueError(f"Cannot identify condition name: {item}")

                normalized.append(str(name))

            else:
                name = item.get("name") or item.get("medication")

                if not name:
                    raise ValueError(f"Cannot identify medication name: {item}")

                details = item.get("details")

                if not details:
                    details = " ".join(
                        str(item[key])
                        for key in ["dosage", "route", "frequency"]
                        if item.get(key)
                    )

                medication = str(name)

                if details:
                    medication += " " + str(details)

                status = item.get("status")

                if status:
                    medication += f" ({status})"

                normalized.append(medication)

        data[field] = normalized

    return data


def extract_vitals(note):
    patterns = {
        "systolic_bp": r"\bBP\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:/|over)\s*\d+(?:\.\d+)?",
        "diastolic_bp": r"\bBP\s*[:=]?\s*\d+(?:\.\d+)?\s*(?:/|over)\s*(\d+(?:\.\d+)?)",
        "heart_rate": r"\b(?:HR|heart rate|pulse)\s*[:=]?\s*(\d+(?:\.\d+)?)",
        "resp_rate": r"\b(?:RR|resp(?:iratory)?(?:\s+rate)?)\s*[:=]?\s*(\d+(?:\.\d+)?)",
        "spo2": r"\b(?:SpO2|O2\s*sat(?:uration)?)\s*[:=]?\s*(\d+(?:\.\d+)?)"
    }

    vitals = {}

    for field, pattern in patterns.items():
        match = re.search(pattern, note, re.IGNORECASE)

        if match:
            vitals[field] = float(match.group(1))
        else:
            vitals[field] = None

        # Extract temperature and standardise to Celsius.
        temp_match = re.search(
            r"\b(?:Temp(?:erature)?|T)\s*[:=]?\s*"
            r"(\d+(?:\.\d+)?)\s*°?\s*([CF])\b",
            note,
            re.IGNORECASE
        )

        if temp_match:
            temperature = float(temp_match.group(1))
            unit = temp_match.group(2).upper()

            if unit == "F":
                temperature = (temperature - 32) * 5 / 9

            vitals["temp_c"] = round(temperature, 1)
        else:
            vitals["temp_c"] = None

    return vitals


def validate_extraction(data):
    if not isinstance(data, dict):
        raise ValueError("Extraction result must be a JSON object.")

    required_keys = {"conditions", "medications", "vitals"}

    if not required_keys.issubset(data.keys()):
        raise ValueError("Missing required extraction fields.")

    for field in ["conditions", "medications"]:
        value = data[field]

        if not isinstance(value, list):
            raise ValueError(f"{field} must be a list.")

        if not all(isinstance(item, str) for item in value):
            raise ValueError(f"Every item in {field} must be a string.")

    vital_fields = {
        "systolic_bp",
        "diastolic_bp",
        "heart_rate",
        "resp_rate",
        "temp_c",
        "spo2"
    }

    if not isinstance(data["vitals"], dict):
        raise ValueError("Vitals must be a JSON object.")

    if not vital_fields.issubset(data["vitals"].keys()):
        raise ValueError("Missing required vital sign fields.")

    return True


def validate_vitals(vitals):
    # Illustrative plausibility ranges, not diagnostic thresholds.
    ranges = {
        "systolic_bp": (50, 300),
        "diastolic_bp": (30, 200),
        "heart_rate": (20, 300),
        "resp_rate": (4, 80),
        "temp_c": (25, 45),
        "spo2": (0, 100)
    }

    validated = {}

    for field, (minimum, maximum) in ranges.items():
        value = vitals.get(field)

        if value is None:
            validated[field] = None
            continue

        try:
            numeric_value = float(value)
        except (ValueError, TypeError):
            validated[field] = None
            print(f"WARNING: Invalid {field}: {value}")
            continue

        if not minimum <= numeric_value <= maximum:
            validated[field] = None
            print(f"WARNING: Invalid {field}: {value}")
        elif numeric_value.is_integer():
            validated[field] = int(numeric_value)
        else:
            validated[field] = numeric_value

    return validated

def remove_allergy_medications(medications, note):
    import re

    allergy_match = re.search(
        r"ALLERGIES?\s*:\s*(.*?)(?=\n|A/P:|$)",
        note,
        re.IGNORECASE
    )

    if not allergy_match:
        return medications

    allergy_text = allergy_match.group(1).lower()

    filtered = []

    for medication in medications:
        medication_name = medication.split()[0].lower()

        if medication_name in allergy_text:
            print(f"WARNING: Excluded allergy-listed medication: {medication}")
            continue

        filtered.append(medication)

    return filtered