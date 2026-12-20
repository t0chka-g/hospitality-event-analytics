INSERT INTO sources SELECT DISTINCT source FROM stage WHERE outcome IS NULL
ON CONFLICT DO NOTHING;
INSERT INTO accounts SELECT DISTINCT source, account FROM stage WHERE outcome IS NULL
ON CONFLICT DO NOTHING;

INSERT INTO events(source,account,kind,external_id,parent,nights,occurred_at,received_at,run_id,line)
SELECT DISTINCT ON (source,account,kind,external_id)
    source,account,kind,external_id,parent,nights,occurred_at,received_at,run_id,line
FROM stage WHERE outcome IS NULL
ORDER BY source,account,kind,external_id,line
ON CONFLICT DO NOTHING;

INSERT INTO deliveries(run_id,line,event_id,payload,received_at,outcome,error)
SELECT s.run_id,s.line,e.id,s.payload,s.received_at,
 CASE WHEN s.outcome IS NOT NULL THEN s.outcome
      WHEN (s.run_id,s.line)=(e.run_id,e.line) THEN 'accepted'
      WHEN (s.occurred_at,s.parent,s.nights) IS DISTINCT FROM
           (e.occurred_at,e.parent,e.nights) THEN 'conflict'
      ELSE 'duplicate' END, s.error
FROM stage s LEFT JOIN events e USING(source,account,kind,external_id);
