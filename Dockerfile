FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY config.py load_bronze.py embed_vocabulary.py extract_note.py .
COPY validate_data.py process_batch.py match_concepts.py run_pipeline.py ./
COPY database/ ./database/

CMD ["python", "run_pipeline.py"]
