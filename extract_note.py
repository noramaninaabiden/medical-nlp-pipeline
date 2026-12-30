import json
import time

import requests

from validate_data import (
    extract_vitals,
    normalize_mentions,
    validate_extraction,
    validate_vitals,
    remove_allergy_medications,
)

from config import OLLAMA_BASE_URL, EXTRACTION_MODEL

OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/chat"
MODEL_NAME = EXTRACTION_MODEL

# Retry only transient transport/server failures. Invalid model output and
# client-side HTTP errors should fail immediately rather than be repeated.
MAX_ATTEMPTS = 3
RETRY_BASE_DELAY = 2
RETRY_MAX_DELAY = 8
REQUEST_TIMEOUT = 180


def post_with_retries(url, *, json_payload, timeout=REQUEST_TIMEOUT):
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.post(
                url, json=json_payload, timeout=timeout
            )
            response.raise_for_status()
            return response
        except requests.RequestException as error:
            status_code = (
                error.response.status_code
                if isinstance(error, requests.HTTPError)
                and error.response is not None
                else None
            )
            retryable = (
                status_code == 429
                or (status_code is not None and 500 <= status_code < 600)
                or status_code is None
            )

            if not retryable or attempt == MAX_ATTEMPTS:
                raise

            delay = min(
                RETRY_BASE_DELAY * (2 ** (attempt - 1)),
                RETRY_MAX_DELAY,
            )
            print(
                f"Temporary Ollama request failure "
                f"({attempt}/{MAX_ATTEMPTS}): {error}. "
                f"Retrying in {delay} seconds."
            )
            time.sleep(delay)


def extract_note(note):
    """
    Extract conditions and medications using Ollama.
    Extract and validate vital signs using Python.
    Returns (extracted_data, raw_model_response).
    """

    prompt = f"""
Extract structured clinical information from this note.

Rules:

CONDITION EXTRACTION:
- Extract only explicitly documented diagnoses or conditions.
- Prioritise diagnoses documented in the Assessment and Plan (A&P).
- Do not convert symptoms into diagnoses or medical synonyms.
- Do not extract symptoms, complaints, examination findings, or suspected conditions.
- Exclude ruled-out diagnoses, negated conditions, and family history.
- Do not invent diagnoses based on clinical context.
- If no qualifying diagnosis exists, return an empty list.
- Preserve the documented diagnosis name.

MEDICATION EXTRACTION:
- Extract explicitly mentioned medications, including prescribed,
  existing, temporarily held, and discontinued medications.
- Preserve the medication's correct name, dosage, route, and frequency.
- Do not miss medications explicitly documented in the note.
- Do not invent or guess medication names.
- Do not include non-medication treatments.
- Never extract medications listed under ALLERGIES.
- Allergies and their reactions are separate clinical information.
- Return medication entries as strings.

VITAL SIGNS:
- Copy vital sign numbers exactly as they appear.
- Never correct, truncate, round, or reinterpret numerical values.
- Return null for missing vital signs.
- Return valid JSON only.

Use this exact structure:
{{
  "conditions": [],
  "medications": [],
  "vitals": {{
    "systolic_bp": null,
    "diastolic_bp": null,
    "heart_rate": null,
    "resp_rate": null,
    "temp_f": null,
    "spo2": null
  }}
}}

Clinical note:
{note}
"""

    response = post_with_retries(
        OLLAMA_URL,
        json_payload={
            "model": MODEL_NAME,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "format": "json"
        },
    )

    result = response.json()
    raw_output = result["message"]["content"]

    extracted = json.loads(raw_output)
    extracted = normalize_mentions(extracted)

    raw_vitals = extract_vitals(str(note))
    extracted["vitals"] = validate_vitals(raw_vitals)
    extracted["medications"] = remove_allergy_medications(
        extracted["medications"], str(note)
    )

    validate_extraction(extracted)

    return extracted, raw_output


if __name__ == "__main__":
    pass
