import os
import json
import time
from typing import Optional

from fastapi import FastAPI
import threading
import signal
import sys

CONSUMER_VERSION = "0.1.0"
_app: Optional[FastAPI] = None

# Environment configuration
KAFKA_BROKER = os.getenv("KAFKA_BROKER", "redpanda:9092")
KAFKA_TOPIC = os.getenv("INGEST_TOPIC", "signals.raw")

PG_HOST = os.getenv("POSTGRES_HOST", "postgres")
PG_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
PG_DB = os.getenv("POSTGRES_DB", "omnilens")
PG_USER = os.getenv("POSTGRES_USER", "omnidev")
PG_PASSWORD = os.getenv("POSTGRES_PASSWORD", "omnidev")

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS raw_signals (
    id BIGSERIAL PRIMARY KEY,
    source TEXT,
    type TEXT,
    timestamp BIGINT,
    coords JSONB,
    payload JSONB NOT NULL,
    ingested_at TIMESTAMPTZ DEFAULT NOW()
);
"""

INSERT_SQL = """
INSERT INTO raw_signals (source, type, timestamp, coords, payload)
VALUES (%s, %s, %s, %s, %s);
"""

def _pg_connect():
    import psycopg2
    return psycopg2.connect(
        host=PG_HOST,
        port=PG_PORT,
        dbname=PG_DB,
        user=PG_USER,
        password=PG_PASSWORD,
    )

def _ensure_table():
    try:
        conn = _pg_connect()
        cur = conn.cursor()
        cur.execute(TABLE_SQL)
        conn.commit()
        cur.close()
        conn.close()
        return True
    except Exception:
        return False

def _consume_once(max_messages: int = 100, from_beginning: bool = False, group_id: Optional[str] = None) -> int:
    """Pull a batch from Kafka and write to Postgres; returns count persisted.
    If from_beginning is True, use a fresh consumer group and start at earliest offsets.
    """
    try:
        from kafka import KafkaConsumer
    except Exception:
        return 0

    # Determine offsets & group behavior
    auto_offset = "earliest" if from_beginning else "latest"
    effective_group = group_id or (f"omnilens-consumer-{int(time.time())}" if from_beginning else "omnilens-consumer")

    consumer = KafkaConsumer(
        KAFKA_TOPIC,
        bootstrap_servers=KAFKA_BROKER,
        auto_offset_reset=auto_offset,
        enable_auto_commit=True,
        group_id=effective_group,
        value_deserializer=lambda v: json.loads(v.decode("utf-8")),
        consumer_timeout_ms=5000,
    )

    count = 0
    conn = None
    cur = None
    try:
        conn = _pg_connect()
        cur = conn.cursor()
        for msg in consumer:
            payload = msg.value if isinstance(msg.value, dict) else {}
            source = payload.get("source")
            typ = payload.get("type")
            ts = payload.get("timestamp")
            coords = payload.get("coords")
            cur.execute(INSERT_SQL, (source, typ, ts, json.dumps(coords) if coords else None, json.dumps(payload)))
            count += 1
            if count >= max_messages:
                break
        conn.commit()
    except Exception:
        if conn:
            conn.rollback()
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()
        consumer.close()
    return count

def create_app() -> FastAPI:
    global _app
    if _app is not None:
        return _app

    app = FastAPI(title="OmniLens Signals Consumer", version=CONSUMER_VERSION)

    # Background consumer control
    stop_event = threading.Event()
    bg_thread: Optional[threading.Thread] = None

    def _consume_loop():
        # Ensure table exists before consuming
        _ensure_table()
        # Continuous loop; read latest offsets by default
        while not stop_event.is_set():
            try:
                _consume_once(max_messages=500, from_beginning=False)
            except Exception:
                pass
            # Small sleep to avoid tight loop
            stop_event.wait(1.0)

    @app.on_event("startup")
    def on_startup():
        nonlocal bg_thread
        if bg_thread is None or not bg_thread.is_alive():
            bg_thread = threading.Thread(target=_consume_loop, name="consumer-loop", daemon=True)
            bg_thread.start()

    @app.on_event("shutdown")
    def on_shutdown():
        stop_event.set()
        if bg_thread and bg_thread.is_alive():
            bg_thread.join(timeout=5.0)

    @app.get("/health", tags=["system"])
    def health():
        ok = _ensure_table()
        return {"status": "ok" if ok else "degraded", "version": CONSUMER_VERSION, "time": time.time()}

    @app.post("/consume", tags=["consumer"])
    def consume(max_messages: int = 100, from_beginning: bool = False, group_id: Optional[str] = None):
        _ensure_table()
        written = _consume_once(max_messages=max_messages, from_beginning=from_beginning, group_id=group_id)
        return {"written": written}

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "omnilens-consumer", "version": CONSUMER_VERSION}

    _app = app
    return app

app = create_app()
