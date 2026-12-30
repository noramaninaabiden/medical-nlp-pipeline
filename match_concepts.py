
import re
import time
import requests
import psycopg2

from config import DB_CONFIG, OLLAMA_BASE_URL, EMBEDDING_MODEL

# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/embed"

SIMILARITY_THRESHOLD = 0.56
BATCH_COMMIT_SIZE = 100

# Explicitly ambiguous abbreviations found during evaluation.
# These are sent for review rather than guessed.
AMBIGUOUS_TERMS = {
    "Condition": {"cp"},
    "Drug": {"levo"},
}

CONDITION_ALIASES = {
    "htn": "hypertension",
    "gad": "generalized anxiety disorder",
    "bppv": "benign paroxysmal positional vertigo",
    "viral uri": "viral upper respiratory infection",
    "flu b": "influenza b",
}

DRUG_ALIASES = {
    "pepcid": "famotidine",
    "zoloft": "sertraline",
    "amoxil": "amoxicillin",
    "lipitor": "atorvastatin",
    "augmentin": "amoxicillin-clavulanate",
}

# Additional condition aliases.
CONDITION_ALIASES.update({
    "gord": "gastroesophageal reflux disease",
    "uri": "upper respiratory infection",
    "hay fever": "allergic rhinitis",

    # Anxiety without a specified subtype.
    "anxiety": "anxiety disorder, unspecified",
    "anxiety d/o": "anxiety disorder, unspecified",

    # Common abbreviation.
    "mdd": "major depressive disorder",
})

# Additional medication aliases.
DRUG_ALIASES.update({
    "claritin": "loratadine",
    "glucophage": "metformin",
    "salbutamol": "albuterol",
    "tylenol": "acetaminophen",
    "certaline": "sertraline",
})


# Decisions for mentions where embedding similarity alone
# should not determine the outcome.
#
# Format:
# (domain, matching_text): (status, concept_id, concept_name)

CURATED_DECISIONS = {
    # Conditions absent from the vocabulary.
    ("Condition", "worsening anxiety"):
        ("REVIEW", "0", None),

    ("Condition", "bursitis"):
        ("UNMATCHED", "0", None),

    ("Condition", "sleep apnea"):
        ("UNMATCHED", "0", None),

    # Conditions requiring human review.
    ("Condition", "migraine"):
        ("REVIEW", "0", None),

    ("Condition", "gas pharyngitis"):
        ("REVIEW", "0", None),

    ("Condition", "likely vestibular"):
        ("REVIEW", "0", None),

    ("Condition", "vestibular disorder"):
        ("REVIEW", "0", None),

    ("Condition", "vestibular dysfunction"):
        ("REVIEW", "0", None),

    ("Condition", "vestibular neuritis"):
        ("UNMATCHED", "0", None),

    ("Condition", "mood disorder (mdd)"):
        ("REVIEW", "0", None),

    # Generic drug categories.
    ("Drug", "analgesics"):
        ("UNMATCHED", "0", None),

    # Drug not present in the vocabulary.
    ("Drug", "gabapentin"):
        ("UNMATCHED", "0", None),
}

# ---------------------------------------------------------
# TEXT PREPARATION
# ---------------------------------------------------------


def prepare_matching_text(mention, domain):
    """
    Prepare a mention for semantic matching.

    The original extracted mention remains unchanged.
    Known aliases are normalised to their vocabulary
    concept names before embedding.
    """

    text = str(mention).strip().lower()
    text = re.sub(r"\s+", " ", text)
    
    if domain == "Drug":
        if re.search(r"\banalgesics?\b", text):
            return "analgesics"   

    if domain == "Condition":
        text = CONDITION_ALIASES.get(text, text)

    elif domain == "Drug":

        # Recognise known medication aliases even when
        # strength, route, frequency or instructions follow.
        for alias, canonical_name in DRUG_ALIASES.items():
            if re.search(
                rf"\b{re.escape(alias)}\b",
                text,
                flags=re.IGNORECASE,
            ):
                text = canonical_name
                break

        # Remove dosage strengths.
        text = re.sub(
            r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|µg|μg|g|ml|mL|units?)\b",
            " ",
            text,
            flags=re.IGNORECASE,
        )

        # Remove common administration routes.
        text = re.sub(
            r"\b(?:po|oral|iv|im|sc|sq|topical|inhaled)\b",
            " ",
            text,
            flags=re.IGNORECASE,
        )

        # Remove common frequencies.
        text = re.sub(
            r"\b(?:qd|qhs|bid|tid|qid|prn|daily|"
            r"twice daily|once daily|three times daily)\b",
            " ",
            text,
            flags=re.IGNORECASE,
        )

    text = re.sub(r"\s+", " ", text).strip()

    return text


# ---------------------------------------------------------
# EMBEDDING GENERATION
# ---------------------------------------------------------

def generate_embedding(text, session):
    response = session.post(
        OLLAMA_URL,
        json={
            "model": EMBEDDING_MODEL,
            "input": text,
        },
        timeout=120,
    )

    response.raise_for_status()

    data = response.json()
    embedding = data["embeddings"][0]

    # Convert to pgvector-compatible text.
    return "[" + ",".join(
        str(float(value)) for value in embedding
    ) + "]"


# ---------------------------------------------------------
# CONCEPT CANDIDATE SEARCH
# ---------------------------------------------------------

def get_top_candidates(cursor, embedding, domain):
    query = """
        WITH canonical_concepts AS (
            SELECT DISTINCT ON (seed_concept_id, domain_id)
                seed_concept_id,
                concept_name,
                embedding
            FROM silver.seed_vocabulary
            WHERE domain_id = %s
              AND embedding IS NOT NULL
              AND seed_concept_id IS NOT NULL
            ORDER BY
                seed_concept_id,
                domain_id,
                vocabulary_row_id
        )
        SELECT
            seed_concept_id,
            concept_name,
            1 - (embedding <=> %s::vector) AS similarity
        FROM canonical_concepts
        ORDER BY embedding <=> %s::vector
        LIMIT 5;
    """

    cursor.execute(
        query,
        (domain, embedding, embedding),
    )

    return cursor.fetchall()


# ---------------------------------------------------------
# GOLD TABLE INSERTS
# ---------------------------------------------------------

CONDITION_INSERT = """
    INSERT INTO gold.concept_matches (
        condition_id,
        medication_id,
        source_row_id,
        note_id,
        mention_type,
        lexical_variant,
        matching_text,
        matched_concept_id,
        concept_name,
        match_status,
        similarity_score,
        top2_similarity,
        similarity_margin,
        confidence_score,
        embedding_model,
        matching_method
    )
    VALUES (
        %s, NULL, %s, %s, 'Condition',
        %s, %s, %s, %s, %s,
        %s, %s, %s, %s, %s, %s
    )
    ON CONFLICT (condition_id)
    WHERE condition_id IS NOT NULL
    DO UPDATE SET
        source_row_id = EXCLUDED.source_row_id,
        note_id = EXCLUDED.note_id,
        lexical_variant = EXCLUDED.lexical_variant,
        matching_text = EXCLUDED.matching_text,
        matched_concept_id = EXCLUDED.matched_concept_id,
        concept_name = EXCLUDED.concept_name,
        match_status = EXCLUDED.match_status,
        similarity_score = EXCLUDED.similarity_score,
        top2_similarity = EXCLUDED.top2_similarity,
        similarity_margin = EXCLUDED.similarity_margin,
        confidence_score = EXCLUDED.confidence_score,
        embedding_model = EXCLUDED.embedding_model,
        matching_method = EXCLUDED.matching_method,
        matched_at = CURRENT_TIMESTAMP;
"""


MEDICATION_INSERT = """
    INSERT INTO gold.concept_matches (
        condition_id,
        medication_id,
        source_row_id,
        note_id,
        mention_type,
        lexical_variant,
        matching_text,
        matched_concept_id,
        concept_name,
        match_status,
        similarity_score,
        top2_similarity,
        similarity_margin,
        confidence_score,
        embedding_model,
        matching_method
    )
    VALUES (
        NULL, %s, %s, %s, 'Drug',
        %s, %s, %s, %s, %s,
        %s, %s, %s, %s, %s, %s
    )
    ON CONFLICT (medication_id)
    WHERE medication_id IS NOT NULL
    DO UPDATE SET
        source_row_id = EXCLUDED.source_row_id,
        note_id = EXCLUDED.note_id,
        lexical_variant = EXCLUDED.lexical_variant,
        matching_text = EXCLUDED.matching_text,
        matched_concept_id = EXCLUDED.matched_concept_id,
        concept_name = EXCLUDED.concept_name,
        match_status = EXCLUDED.match_status,
        similarity_score = EXCLUDED.similarity_score,
        top2_similarity = EXCLUDED.top2_similarity,
        similarity_margin = EXCLUDED.similarity_margin,
        confidence_score = EXCLUDED.confidence_score,
        embedding_model = EXCLUDED.embedding_model,
        matching_method = EXCLUDED.matching_method,
        matched_at = CURRENT_TIMESTAMP;
"""


# ---------------------------------------------------------
# MATCHING DECISION
# ---------------------------------------------------------


def decide_match(mention, matching_text, domain, candidates):
    """
    Return the match decision and supporting scores.

    Curated decisions take priority over embeddings.
    Similarity is not a calibrated probability.
    """

    # 1. Explicitly ambiguous terms.
    if matching_text in AMBIGUOUS_TERMS.get(domain, set()):
        return {
            "concept_id": "0",
            "concept_name": None,
            "status": "REVIEW",
            "similarity": None,
            "top2_similarity": None,
            "margin": None,
            "confidence": None,
            "method": "curated_ambiguity",
        }

    # 2. Explicitly curated decisions.
    curated = CURATED_DECISIONS.get((domain, matching_text))

    if curated:
        status, concept_id, concept_name = curated

        return {
            "concept_id": concept_id,
            "concept_name": concept_name,
            "status": status,
            "similarity": None,
            "top2_similarity": None,
            "margin": None,
            "confidence": None,
            "method": "curated_" + status.lower(),
        }

    # 3. No available candidates.
    if not candidates:
        return {
            "concept_id": "0",
            "concept_name": None,
            "status": "UNMATCHED",
            "similarity": None,
            "top2_similarity": None,
            "margin": None,
            "confidence": None,
            "method": "embedding",
        }

    # 4. Normal embedding-based matching.
    top_id, top_name, top_similarity = candidates[0]

    top_similarity = float(top_similarity)

    top2_similarity = (
        float(candidates[1][2])
        if len(candidates) > 1
        else None
    )

    margin = (
        top_similarity - top2_similarity
        if top2_similarity is not None
        else None
    )

    if top_similarity >= SIMILARITY_THRESHOLD:
        status = "MATCHED"
        concept_id = str(top_id)
        concept_name = top_name
    else:
        status = "UNMATCHED"
        concept_id = "0"
        concept_name = None

    return {
        "concept_id": concept_id,
        "concept_name": concept_name,
        "status": status,
        "similarity": top_similarity,
        "top2_similarity": top2_similarity,
        "margin": margin,
        "confidence": top_similarity,
        "method": "embedding",
    }


# ---------------------------------------------------------
# MAIN PROCESSING
# ---------------------------------------------------------

def main():

    started_at = time.time()

    connection = psycopg2.connect(**DB_CONFIG)
    cursor = connection.cursor()

    session = requests.Session()

    # Fetch only mentions that do not already have a
    # corresponding Gold match record.
    cursor.execute("""
        SELECT
            'Condition' AS mention_type,
            c.condition_id AS mention_id,
            c.source_row_id,
            c.note_id,
            c.condition_name AS lexical_variant
        FROM silver.conditions c
        WHERE NOT EXISTS (
            SELECT 1
            FROM gold.concept_matches g
            WHERE g.condition_id = c.condition_id
        )

        UNION ALL

        SELECT
            'Drug' AS mention_type,
            m.medication_id AS mention_id,
            m.source_row_id,
            m.note_id,
            m.medication_name AS lexical_variant
        FROM silver.medications m
        WHERE NOT EXISTS (
            SELECT 1
            FROM gold.concept_matches g
            WHERE g.medication_id = m.medication_id
        )

        ORDER BY mention_type, mention_id;
    """)

    mentions = cursor.fetchall()

    total = len(mentions)

    print("=" * 65)
    print("MEDICAL NLP CONCEPT MATCHING")
    print("=" * 65)
    print(f"Pending mentions: {total}")
    print(f"Similarity threshold: {SIMILARITY_THRESHOLD}")
    print(f"Embedding model: {EMBEDDING_MODEL}")
    print()

    # Cache embeddings for repeated mentions.
    embedding_cache = {}

    processed = 0
    matched = 0
    unmatched = 0
    review = 0
    errors = 0

    for index, row in enumerate(mentions, start=1):

        domain, mention_id, source_row_id, note_id, lexical_variant = row

        cursor.execute("SAVEPOINT mention_processing")

        try:
            matching_text = prepare_matching_text(
                lexical_variant,
                domain,
            )

            if not matching_text:
                decision = {
                    "concept_id": "0",
                    "concept_name": None,
                    "status": "UNMATCHED",
                    "similarity": None,
                    "top2_similarity": None,
                    "margin": None,
                    "confidence": None,
                    "method": "empty_matching_text",
                }

            else:
                cache_key = (domain, matching_text)

                if cache_key not in embedding_cache:
                    embedding_cache[cache_key] = generate_embedding(
                        matching_text,
                        session,
                    )

                embedding = embedding_cache[cache_key]

                candidates = get_top_candidates(
                    cursor,
                    embedding,
                    domain,
                )

                decision = decide_match(
                    lexical_variant,
                    matching_text,
                    domain,
                    candidates,
                )

            values = (
                mention_id,
                source_row_id,
                note_id,
                lexical_variant,
                matching_text,
                decision["concept_id"],
                decision["concept_name"],
                decision["status"],
                decision["similarity"],
                decision["top2_similarity"],
                decision["margin"],
                decision["confidence"],
                EMBEDDING_MODEL,
                decision["method"],
            )

            if domain == "Condition":
                cursor.execute(CONDITION_INSERT, values)
            else:
                cursor.execute(MEDICATION_INSERT, values)

            cursor.execute("RELEASE SAVEPOINT mention_processing")

            processed += 1

            if decision["status"] == "MATCHED":
                matched += 1
            elif decision["status"] == "UNMATCHED":
                unmatched += 1
            else:
                review += 1

            if processed % BATCH_COMMIT_SIZE == 0:
                connection.commit()

            if index % 100 == 0 or index == total:
                print(
                    f"Progress: {index}/{total} | "
                    f"Matched: {matched} | "
                    f"Unmatched: {unmatched} | "
                    f"Review: {review} | "
                    f"Errors: {errors}"
                )

        except Exception as error:
            cursor.execute(
                "ROLLBACK TO SAVEPOINT mention_processing"
            )
            cursor.execute(
                "RELEASE SAVEPOINT mention_processing"
            )

            errors += 1

            print(
                f"ERROR | {domain} ID {mention_id} | "
                f"{lexical_variant} | {error}"
            )

    connection.commit()

    cursor.close()
    connection.close()
    session.close()

    elapsed = time.time() - started_at

    print()
    print("=" * 65)
    print("MATCHING SUMMARY")
    print("=" * 65)
    print(f"Pending at start: {total}")
    print(f"Processed:       {processed}")
    print(f"Matched:         {matched}")
    print(f"Unmatched:       {unmatched}")
    print(f"Review:          {review}")
    print(f"Errors:          {errors}")
    print(f"Cached embeddings: {len(embedding_cache)}")
    print(f"Elapsed time:    {elapsed / 60:.2f} minutes")
    print("=" * 65)

    return {
        "total": total,
        "processed": processed,
        "matched": matched,
        "unmatched": unmatched,
        "review": review,
        "errors": errors,
        "cached_embeddings": len(embedding_cache),
        "elapsed_seconds": elapsed,
    }

# if __name__ == "__main__":
#     test_mentions = [
#         ("Condition", "GORD"),
#         ("Condition", "URI"),
#         ("Condition", "hay fever"),
#         ("Condition", "MDD"),
#         ("Condition", "bursitis"),
#         ("Condition", "migraine"),
#         ("Condition", "anxiety"),
#         ("Condition", "MDD"),
#         ("Condition", "Major Depressive Disorder (MDD)"),
#         ("Condition", "Mood disorder (MDD)"),
#         ("Condition", "ANXIETY"),
#         ("Condition", "worsening anxiety"),
#         ("Condition", "migraine w/o aura"),
#         ("Drug", "PO analgesics PRN"),
#         ("Drug", "analgesics 500mg PRN"),
#         ("Drug", "analgesic"),
#         ("Drug", "Claritin 10mg PO QD PRN itch"),
#         ("Drug", "cont Glucophage 1000mg PO BID"),
#         ("Drug", "salbutamol nebulized in office"),
#         ("Drug", "Tylenol 500 mg oral every 6 hours as needed"),
#         ("Drug", "gabapentin 300mg TID"),
#         ("Drug", "analgesics PRN"),
#     ]

#     connection = psycopg2.connect(**DB_CONFIG)
#     cursor = connection.cursor()
#     session = requests.Session()

#     try:
#         for domain, mention in test_mentions:
#             matching_text = prepare_matching_text(mention, domain)

#             if not matching_text:
#                 candidates = []
#             elif matching_text in AMBIGUOUS_TERMS.get(domain, set()):
#                 candidates = []
#             else:
#                 embedding = generate_embedding(matching_text, session)
#                 candidates = get_top_candidates(
#                     cursor, embedding, domain
#                 )

#             decision = decide_match(
#                 mention, matching_text, domain, candidates
#             )

#             print(
#                 f"{domain:10} | "
#                 f"{mention:45} | "
#                 f"{matching_text:35} | "
#                 f"{decision['status']:10} | "
#                 f"{decision['concept_id']:8} | "
#                 f"{decision['concept_name']}"
#             )

#     finally:
#         session.close()
#         cursor.close()
#         connection.close()

if __name__ == "__main__":
    main()
