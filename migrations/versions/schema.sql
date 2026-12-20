CREATE TABLE sources (source text PRIMARY KEY CHECK(source <> ''));
CREATE TABLE accounts (
 source text REFERENCES sources, account text CHECK(account <> ''),
 PRIMARY KEY(source, account)
);
CREATE TABLE runs (
 id uuid PRIMARY KEY, dataset text NOT NULL, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 finished_at timestamptz, status text NOT NULL CHECK(status IN ('running','done','failed','interrupted')),
 start_line bigint NOT NULL, filename text NOT NULL
);
CREATE TABLE checkpoints (
 dataset text PRIMARY KEY, position bigint NOT NULL CHECK(position>=0), run_id uuid NOT NULL REFERENCES runs
);
CREATE TABLE events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source text NOT NULL, account text NOT NULL, kind text NOT NULL,
 external_id text NOT NULL CHECK(external_id <> ''), parent text CHECK(parent <> ''),
 occurred_at timestamptz NOT NULL, received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 nights integer, run_id uuid NOT NULL REFERENCES runs, line bigint NOT NULL,
 FOREIGN KEY(source, account) REFERENCES accounts,
 UNIQUE(source, account, kind, external_id),
 CHECK((kind='booking' AND nights IS NOT NULL AND nights>0) OR (kind<>'booking' AND nights IS NULL)),
 CHECK(kind='lead' OR (kind='visit' AND parent IS NULL) OR
       (kind IN ('booking','payment','cancel') AND parent IS NOT NULL))
);
CREATE INDEX children ON events(kind, source, account, parent, occurred_at, external_id);
CREATE TABLE deliveries (
 run_id uuid REFERENCES runs, line bigint CHECK(line>0), event_id bigint REFERENCES events,
 received_at timestamptz NOT NULL DEFAULT clock_timestamp(), payload bytea NOT NULL,
 outcome text NOT NULL CHECK(outcome IN ('accepted','duplicate','conflict','invalid','skipped')),
 error text, PRIMARY KEY(run_id,line),
 CHECK((event_id IS NULL)=(outcome IN ('invalid','skipped')))
);
CREATE INDEX by_event ON deliveries(event_id);
