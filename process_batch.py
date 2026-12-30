
import psycopg

from extract_note import extract_note, MODEL_NAME
from config import DB_CONFIG
import os

BATCH_LIMIT = int(os.getenv("BATCH_LIMIT", "0")) or None


def get_pending_notes(connection):
    query = """
        SELECT
            n.source_row_id,
            n.note_id,
            n.patient_id,
            n.note_text
        FROM bronze.raw_clinical_notes AS n
        WHERE NOT EXISTS (
            SELECT 1
            FROM silver.processed_notes AS p
            WHERE p.source_row_id = n.source_row_id
              AND p.processing_status IN ('success', 'skipped')
        )
        -- Process never-attempted notes before failed retries when a batch
        -- limit is configured, preventing repeated failures from starving
        -- later source notes.
        ORDER BY
            CASE
                WHEN EXISTS (
                    SELECT 1
                    FROM silver.processed_notes AS failed
                    WHERE failed.source_row_id = n.source_row_id
                      AND failed.processing_status = 'failed'
                ) THEN 1
                ELSE 0
            END,
            n.source_row_id
    """

    if BATCH_LIMIT is not None:
        query += " LIMIT %s"

        with connection.cursor() as cursor:
            cursor.execute(query, (BATCH_LIMIT,))
            return cursor.fetchall()

    with connection.cursor() as cursor:
        cursor.execute(query)
        return cursor.fetchall()


def save_success(connection, source_row_id, note_id, patient_id,
                 extracted, raw_output):

    with connection.cursor() as cursor:

        # Remove stale downstream results before rebuilding this note's
        # successful output. Gold rows reference Silver mention IDs, so
        # delete Gold first. Bronze extraction results remain an attempt log.
        cursor.execute(
            """
            DELETE FROM gold.concept_matches
            WHERE source_row_id = %s
            """,
            (source_row_id,)
        )
        cursor.execute(
            """
            DELETE FROM silver.conditions
            WHERE source_row_id = %s
            """,
            (source_row_id,)
        )
        cursor.execute(
            """
            DELETE FROM silver.medications
            WHERE source_row_id = %s
            """,
            (source_row_id,)
        )
        cursor.execute(
            """
            DELETE FROM silver.vitals
            WHERE source_row_id = %s
            """,
            (source_row_id,)
        )

        # Preserve the original model response.
        cursor.execute(
            """
            INSERT INTO bronze.raw_extraction_results
                (source_row_id, note_id, model_name,
                 raw_response, extraction_status)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (source_row_id, note_id, MODEL_NAME, raw_output, "success")
        )

        # Save extracted conditions.
        for condition in extracted["conditions"]:
            cursor.execute(
                """
                INSERT INTO silver.conditions
                    (source_row_id, note_id, condition_name)
                VALUES (%s, %s, %s)
                """,
                (source_row_id, note_id, condition)
            )

        # Save extracted medications.
        for medication in extracted["medications"]:
            cursor.execute(
                """
                INSERT INTO silver.medications
                    (source_row_id, note_id, medication_name)
                VALUES (%s, %s, %s)
                """,
                (source_row_id, note_id, medication)
            )

        # Save the validated vital signs.
        vitals = extracted["vitals"]

        cursor.execute(
            """
            INSERT INTO silver.vitals (
                source_row_id,
                note_id,
                systolic_bp,
                diastolic_bp,
                heart_rate,
                resp_rate,
                temp_c,
                spo2
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                source_row_id,
                note_id,
                vitals["systolic_bp"],
                vitals["diastolic_bp"],
                vitals["heart_rate"],
                vitals["resp_rate"],
                vitals["temp_c"],
                vitals["spo2"]
            )
        )

        # Mark the note as successfully processed.
        cursor.execute(
            """
            INSERT INTO silver.processed_notes
                (source_row_id, note_id, patient_id, processing_status)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (source_row_id) DO UPDATE SET
                note_id = EXCLUDED.note_id,
                patient_id = EXCLUDED.patient_id,
                processing_status = EXCLUDED.processing_status,
                error_message = NULL,
                processed_at = CURRENT_TIMESTAMP
            """,
            (source_row_id, note_id, patient_id, "success")
        )


def save_failure(connection, source_row_id, note_id, patient_id,
                 error_message, raw_output=None):

    with connection.cursor() as cursor:

        cursor.execute(
            """
            INSERT INTO bronze.raw_extraction_results
                (source_row_id, note_id, model_name,
                 raw_response, extraction_status, error_message)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                source_row_id,
                note_id,
                MODEL_NAME,
                raw_output,
                "failed",
                str(error_message)[:2000]
            )
        )

        cursor.execute(
            """
            INSERT INTO silver.processed_notes
                (source_row_id, note_id, patient_id,
                 processing_status, error_message)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (source_row_id) DO UPDATE SET
                note_id = EXCLUDED.note_id,
                patient_id = EXCLUDED.patient_id,
                processing_status = EXCLUDED.processing_status,
                error_message = EXCLUDED.error_message,
                processed_at = CURRENT_TIMESTAMP
            """,
            (
                source_row_id,
                note_id,
                patient_id,
                "failed",
                str(error_message)[:2000]
            )
        )

def save_skipped(connection, source_row_id, note_id, patient_id,
                 reason):

    with connection.cursor() as cursor:

        # Record why the source note was skipped.
        cursor.execute(
            """
            INSERT INTO bronze.raw_extraction_results
                (source_row_id, note_id, model_name,
                 raw_response, extraction_status, error_message)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                source_row_id,
                note_id,
                MODEL_NAME,
                None,
                "skipped",
                reason
            )
        )

        # Record the skipped status in Silver.
        cursor.execute(
            """
            INSERT INTO silver.processed_notes
                (source_row_id, note_id, patient_id,
                 processing_status, error_message)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (source_row_id) DO UPDATE SET
                note_id = EXCLUDED.note_id,
                patient_id = EXCLUDED.patient_id,
                processing_status = EXCLUDED.processing_status,
                error_message = EXCLUDED.error_message,
                processed_at = CURRENT_TIMESTAMP
            """,
            (
                source_row_id,
                note_id,
                patient_id,
                "skipped",
                reason
            )
        )

def main():

    success_count = 0
    skipped_count = 0
    failed_count = 0

    with psycopg.connect(**DB_CONFIG) as connection:

        notes = get_pending_notes(connection)

        print(f"Found {len(notes)} notes to process.")

        for source_row_id, note_id, patient_id, note_text in notes:

            print(
                f"\nProcessing source row {source_row_id} "
                f"(note_id: {note_id})"
            )

            raw_output = None

            try:
                if not note_text or not str(note_text).strip():
                    print("SKIPPED: Clinical note is empty.")

                    save_skipped(
                        connection,
                        source_row_id,
                        note_id,
                        patient_id,
                        "Empty source note; skipped before AI extraction."
                    )

                    connection.commit()
                    skipped_count += 1
                    continue

                extracted, raw_output = extract_note(note_text)

                save_success(
                    connection,
                    source_row_id,
                    note_id,
                    patient_id,
                    extracted,
                    raw_output
                )

                connection.commit()
                success_count += 1

                print("SUCCESS")
                print(f"Conditions: {len(extracted['conditions'])}")
                print(f"Medications: {len(extracted['medications'])}")

            except Exception as error:
                import traceback
                traceback.print_exc()

                connection.rollback()

                try:
                    save_failure(
                        connection,
                        source_row_id,
                        note_id,
                        patient_id,
                        error,
                        raw_output
                    )

                    connection.commit()

                except Exception:
                    connection.rollback()
                    print("DATABASE ERROR: Could not record failure.")
                    raise

                failed_count += 1
                print(f"FAILED: {error}")

    
    print("\n========== BATCH SUMMARY ==========")
    print(f"Successfully processed: {success_count}")
    print(f"Skipped (invalid source): {skipped_count}")
    print(f"Failed (processing errors): {failed_count}")
    print(
        f"Total attempted: "
        f"{success_count + skipped_count + failed_count}"
    )

    return {
        "success": success_count,
        "skipped": skipped_count,
        "failed": failed_count,
        "total": success_count + skipped_count + failed_count,
    }


if __name__ == "__main__":
    main()
