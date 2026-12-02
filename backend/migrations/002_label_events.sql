CREATE TABLE label_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    actor_id uuid REFERENCES users(id),
    kind text NOT NULL CHECK (kind IN ('correction','checkout','release','approval','handoff')),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    confirmed_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX label_events_run ON label_events (run_id, confirmed_at, id);
CREATE INDEX label_events_kind ON label_events (run_id, kind, confirmed_at, id);
