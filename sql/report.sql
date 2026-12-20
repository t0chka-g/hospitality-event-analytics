-- :start и :end включительно, :grouping = all | source | account.
-- :source и :account необязательны; кабинет задается только вместе с источником.
WITH bookings AS (
    SELECT lead_id, source, account, booked_at, sold, paid_at, canceled_at, nights
    FROM sales
    WHERE (CAST(:source AS text) IS NULL OR source = :source)
      AND (CAST(:account AS text) IS NULL OR account = :account)
), converted_leads AS (
    SELECT DISTINCT lead_id FROM bookings WHERE sold
), facts (ts, source, account, leads, bookings, prepayments, nights, cancellations, converted) AS (
    -- Считаем заявку один раз, даже если оплачено несколько броней.
    SELECT l.occurred_at, l.source, l.account, 1, 0, 0, 0, 0,
           CASE WHEN c.lead_id IS NULL THEN 0 ELSE 1 END
    FROM events l LEFT JOIN converted_leads c ON c.lead_id = l.id
    WHERE l.kind = 'lead'
      AND (CAST(:source AS text) IS NULL OR l.source = :source)
      AND (CAST(:account AS text) IS NULL OR l.account = :account)
    UNION ALL
    SELECT booked_at, source, account, 0, 1, 0, 0, 0, 0 FROM bookings
    UNION ALL
    SELECT paid_at, source, account, 0, 0, 1, nights, 0, 0 FROM bookings WHERE sold
    UNION ALL
    SELECT canceled_at, source, account, 0, 0, 0, 0, 1, 0 FROM bookings
    WHERE NOT sold AND canceled_at IS NOT NULL
), daily AS (
    SELECT (ts AT TIME ZONE 'Europe/Moscow')::date AS day,
           CASE WHEN :grouping <> 'all' THEN source END AS source,
           CASE WHEN :grouping = 'account' THEN account END AS account,
           sum(leads) AS leads, sum(bookings) AS bookings,
           sum(prepayments) AS prepayments, sum(nights) AS nights,
           sum(cancellations) AS cancellations, sum(converted) AS converted
    FROM facts
    GROUP BY 1, 2, 3
), dimensions AS (
    SELECT source, account FROM daily
    UNION
    SELECT NULL, NULL WHERE :grouping = 'all'
), calendar AS (
    SELECT CAST(:start AS date) + i AS day
    FROM generate_series(0, CAST(:end AS date) - CAST(:start AS date)) AS i
)
SELECT c.day, g.source, g.account,
       coalesce(d.leads, 0) AS leads, coalesce(d.bookings, 0) AS bookings,
       coalesce(d.prepayments, 0) AS prepayments, coalesce(d.nights, 0) AS nights,
       coalesce(d.cancellations, 0) AS cancellations, coalesce(d.converted, 0) AS converted,
       coalesce(round(100.0 * d.converted / nullif(d.leads, 0), 2), 0) AS conversion
FROM calendar c CROSS JOIN dimensions g
LEFT JOIN daily d ON d.day = c.day
                 AND coalesce(d.source, '') = coalesce(g.source, '')
                 AND coalesce(d.account, '') = coalesce(g.account, '')
ORDER BY c.day, g.source, g.account;
