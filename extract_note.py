
import json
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

    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL_NAME,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "format": "json"
        },
        timeout=180
    )

    response.raise_for_status()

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
