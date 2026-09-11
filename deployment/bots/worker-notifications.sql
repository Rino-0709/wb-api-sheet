BEGIN;
CREATE TABLE IF NOT EXISTS worker_notification (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    message_text TEXT NOT NULL,
    parse_mode TEXT NOT NULL DEFAULT 'HTML',
    silent BOOLEAN NOT NULL DEFAULT FALSE,
    due_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS worker_notification_pending
    ON worker_notification (due_at, id) WHERE sent_at IS NULL;
ALTER TABLE worker_notification OWNER TO wbstatistic_app;
REVOKE ALL ON worker_notification FROM PUBLIC;
GRANT SELECT, UPDATE ON worker_notification TO wb_bot_client;
COMMIT;
