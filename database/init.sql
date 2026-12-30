CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;

CREATE TABLE IF NOT EXISTS bronze.raw_clinical_notes (
    note_id TEXT,
    patient_id TEXT,
    age TEXT,
    note_date TEXT,
    note_text TEXT,
    source_hash TEXT,
    ingested_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bronze.raw_seed_vocabulary (
    seed_concept_id TEXT,
    concept_name TEXT,
    domain_id TEXT,
    vocabulary_id TEXT,
    source_hash TEXT,
    ingested_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

-- Give every original source row a stable internal identifier.
ALTER TABLE bronze.raw_clinical_notes
ADD COLUMN IF NOT EXISTS source_row_id BIGSERIAL;

ALTER TABLE bronze.raw_seed_vocabulary
ADD COLUMN IF NOT EXISTS vocabulary_row_id BIGSERIAL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_raw_notes_source_row
ON bronze.raw_clinical_notes (source_row_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_raw_vocabulary_row
ON bronze.raw_seed_vocabulary (vocabulary_row_id);


-- Preserve the original LLM response and processing outcome.
CREATE TABLE IF NOT EXISTS bronze.raw_extraction_results (
    extraction_id BIGSERIAL PRIMARY KEY,
    source_row_id BIGINT NOT NULL,
    note_id TEXT,
    model_name TEXT,
    raw_response TEXT,
    extraction_status TEXT NOT NULL,
    error_message TEXT,
    processed_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);


-- Silver: track processing status for each source note.
CREATE TABLE IF NOT EXISTS silver.processed_notes (
    source_row_id BIGINT PRIMARY KEY,
    note_id TEXT,
    patient_id TEXT,
    processing_status TEXT NOT NULL,
    error_message TEXT,
    processed_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);


-- Silver: extracted conditions.
CREATE TABLE IF NOT EXISTS silver.conditions (
    condition_id BIGSERIAL PRIMARY KEY,
    source_row_id BIGINT NOT NULL,
    note_id TEXT,
    condition_name TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);


-- Silver: extracted medications.
CREATE TABLE IF NOT EXISTS silver.medications (
    medication_id BIGSERIAL PRIMARY KEY,
    source_row_id BIGINT NOT NULL,
    note_id TEXT,
    medication_name TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);


-- Silver: validated vital signs.
CREATE TABLE IF NOT EXISTS silver.vitals (
    source_row_id BIGINT PRIMARY KEY,
    note_id TEXT,
    systolic_bp NUMERIC,
    diastolic_bp NUMERIC,
    heart_rate NUMERIC,
    resp_rate NUMERIC,
    temp_c NUMERIC,
    spo2 NUMERIC,
    validated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);


-- Silver: cleaned seed vocabulary.
CREATE TABLE IF NOT EXISTS silver.seed_vocabulary (
    vocabulary_row_id BIGINT PRIMARY KEY,
    seed_concept_id TEXT,
    concept_name TEXT,
    normalized_name TEXT,
    domain_id TEXT,
    vocabulary_id TEXT,
    embedding VECTOR(768),
    embedding_model TEXT,
    embedded_at TIMESTAMPTZ
);

-- Indexes to support traceability and later queries.
CREATE INDEX IF NOT EXISTS idx_silver_conditions_source
ON silver.conditions (source_row_id);

CREATE INDEX IF NOT EXISTS idx_silver_medications_source
ON silver.medications (source_row_id);

CREATE INDEX IF NOT EXISTS idx_bronze_extractions_source
ON bronze.raw_extraction_results (source_row_id);

CREATE TABLE IF NOT EXISTS gold.concept_matches (
    match_id BIGSERIAL PRIMARY KEY,

    -- Link to the original extracted mention
    condition_id BIGINT REFERENCES silver.conditions(condition_id),
    medication_id BIGINT REFERENCES silver.medications(medication_id),

    source_row_id BIGINT NOT NULL,
    note_id TEXT,
    mention_type TEXT NOT NULL
        CHECK (mention_type IN ('Condition', 'Drug')),

    -- Original mention and text used for matching
    lexical_variant TEXT NOT NULL,
    matching_text TEXT NOT NULL,

    -- Matching result
    matched_concept_id TEXT NOT NULL DEFAULT '0',
    concept_name TEXT,
    match_status TEXT NOT NULL
        CHECK (match_status IN ('MATCHED', 'UNMATCHED', 'REVIEW')),

    -- Similarity measurements
    similarity_score NUMERIC(8, 6),
    top2_similarity NUMERIC(8, 6),
    similarity_margin NUMERIC(8, 6),
    confidence_score NUMERIC(8, 6),

    embedding_model TEXT NOT NULL,
    matching_method TEXT NOT NULL DEFAULT 'embedding',
    matched_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,

    -- Exactly one source mention must be linked
    CONSTRAINT exactly_one_source_mention CHECK (
        (condition_id IS NOT NULL AND medication_id IS NULL)
        OR
        (condition_id IS NULL AND medication_id IS NOT NULL)
    ),

    -- Accepted matches must have a real concept ID
    CONSTRAINT valid_match_result CHECK (
        (match_status = 'MATCHED' AND matched_concept_id <> '0'
            AND concept_name IS NOT NULL)
        OR
        (match_status IN ('UNMATCHED', 'REVIEW')
            AND matched_concept_id = '0')
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_gold_condition_match
    ON gold.concept_matches(condition_id)
    WHERE condition_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_gold_medication_match
    ON gold.concept_matches(medication_id)
    WHERE medication_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_gold_matches_source_row
    ON gold.concept_matches(source_row_id);

CREATE INDEX IF NOT EXISTS idx_gold_matches_concept
    ON gold.concept_matches(matched_concept_id);

CREATE INDEX IF NOT EXISTS idx_gold_matches_status
    ON gold.concept_matches(match_status);

-- Track immutable source versions for repeatable CSV ingestion.
CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_note_version
ON bronze.raw_clinical_notes (note_id, source_hash)
WHERE note_id IS NOT NULL AND source_hash IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_vocabulary_version
ON bronze.raw_seed_vocabulary
    (seed_concept_id, domain_id, source_hash)
WHERE seed_concept_id IS NOT NULL
  AND domain_id IS NOT NULL
  AND source_hash IS NOT NULL;


-- Stable logical source keys for repeatable CSV ingestion.
CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_note_source_key
ON bronze.raw_clinical_notes (note_id)
WHERE note_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_bronze_vocabulary_source_key
ON bronze.raw_seed_vocabulary (seed_concept_id, domain_id)
WHERE seed_concept_id IS NOT NULL AND domain_id IS NOT NULL;
