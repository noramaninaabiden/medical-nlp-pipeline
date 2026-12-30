
import requests
import psycopg

from config import DB_CONFIG, OLLAMA_BASE_URL, EMBEDDING_MODEL


OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/embed"
MODEL_NAME = EMBEDDING_MODEL
EXPECTED_DIMENSIONS = 768


def get_pending_vocabulary(conn):
    with conn.cursor() as cur:
        cur.execute("""
            WITH canonical_vocabulary AS (
                SELECT DISTINCT ON (seed_concept_id, domain_id)
                    vocabulary_row_id,
                    seed_concept_id,
                    normalized_name,
                    domain_id,
                    embedding,
                    embedding_model
                FROM silver.seed_vocabulary
                WHERE domain_id IN (
                    'Condition',
                    'Drug',
                    'Measurement'
                )
                  AND seed_concept_id IS NOT NULL
                  AND normalized_name IS NOT NULL
                  AND normalized_name <> ''
                ORDER BY
                    seed_concept_id,
                    domain_id,
                    vocabulary_row_id
            )
            SELECT
                vocabulary_row_id,
                seed_concept_id,
                normalized_name,
                domain_id
            FROM canonical_vocabulary
            WHERE embedding IS NULL
               OR embedding_model IS DISTINCT FROM %s
            ORDER BY
                seed_concept_id,
                domain_id;
        """, (MODEL_NAME,))

        return cur.fetchall()


def generate_embedding(text):
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL_NAME,
            "input": text
        },
        timeout=120
    )

    response.raise_for_status()

    result = response.json()
    embedding = result["embeddings"][0]

    if len(embedding) != EXPECTED_DIMENSIONS:
        raise ValueError(
            f"Expected {EXPECTED_DIMENSIONS} dimensions, "
            f"received {len(embedding)}."
        )

    return embedding



def save_embedding(conn, vocabulary_row_id, embedding):
    # Convert every value to float and serialize as pgvector text.
    embedding_text = "[" + ",".join(
        str(float(value)) for value in embedding
    ) + "]"

    with conn.cursor() as cur:
        cur.execute("""
            UPDATE silver.seed_vocabulary
            SET
                embedding = %s::vector,
                embedding_model = %s,
                embedded_at = CURRENT_TIMESTAMP
            WHERE vocabulary_row_id = %s;
        """, (
            embedding_text,
            MODEL_NAME,
            vocabulary_row_id
        ))

    conn.commit()


def main():
    conn = psycopg.connect(**DB_CONFIG)

    try:
        vocabulary = get_pending_vocabulary(conn)

        print(f"Found {len(vocabulary)} concepts to embed.")

        success_count = 0
        failed_count = 0

        for row in vocabulary:
            row_id, concept_id, concept_name, domain = row

            print(
                f"Embedding {concept_id}: "
                f"{concept_name} ({domain})"
            )

            try:
                embedding = generate_embedding(concept_name)

                save_embedding(
                    conn,
                    row_id,
                    embedding
                )

                success_count += 1

            except Exception as error:
                conn.rollback()
                failed_count += 1

                print(f"FAILED: {error}")

        print("\nEmbedding summary")
        print("-----------------")
        print(f"Successful: {success_count}")
        print(f"Failed:     {failed_count}")

        return {
            "total": len(vocabulary),
            "success": success_count,
            "failed": failed_count,
        }

    finally:
        conn.close()


if __name__ == "__main__":
    main()
