import os

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "5434")),
    "dbname": os.getenv("DB_NAME", "medical_nlp"),
    "user": os.getenv("DB_USER", "medical_nlp"),
    "password": os.getenv("DB_PASSWORD", "change-me"),
}

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
EXTRACTION_MODEL = os.getenv("EXTRACTION_MODEL", "qwen3.5:4b")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
