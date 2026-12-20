-- Версия 1. Проверяем только прямую ссылку, даже если у родителя нет своей связи.
CREATE VIEW pending AS
SELECT child.id,
       'Не найдено событие ' || ref.kind || ' с ID ' || child.parent AS reason
FROM events child
CROSS JOIN LATERAL (
    SELECT CASE child.kind
               WHEN 'lead' THEN 'visit'
               WHEN 'booking' THEN 'lead'
               WHEN 'payment' THEN 'booking'
               WHEN 'cancel' THEN 'booking'
           END AS kind
) ref
WHERE child.parent IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM events p
      WHERE p.source = child.source AND p.account = child.account
        AND p.kind = ref.kind AND p.external_id = child.parent
  );

-- Одна строка на бронь, связанную с заявкой. Сначала сокращаем каждую связь 1:N.
CREATE VIEW sales AS
WITH first_payment AS (
    SELECT DISTINCT ON (source, account, parent)
           source, account, parent, id, occurred_at
    FROM events
    WHERE kind = 'payment'
    ORDER BY source, account, parent, occurred_at, external_id
), first_cancel AS (
    SELECT source, account, parent, min(occurred_at) AS canceled_at
    FROM events
    WHERE kind = 'cancel'
    GROUP BY source, account, parent
), linked AS (
    SELECT b.id AS booking_id, l.id AS lead_id, p.id AS payment_id,
           p.occurred_at AS paid_at, c.canceled_at,
           p.id IS NOT NULL AND
               (c.canceled_at IS NULL OR c.canceled_at > p.occurred_at) AS sold,
           b.source, b.account, b.occurred_at AS booked_at, b.nights
    FROM events b
    JOIN events l ON l.source = b.source AND l.account = b.account
                 AND l.kind = 'lead' AND l.external_id = b.parent
    LEFT JOIN first_payment p ON p.source = b.source AND p.account = b.account
                             AND p.parent = b.external_id
    LEFT JOIN first_cancel c ON c.source = b.source AND c.account = b.account
                            AND c.parent = b.external_id
    WHERE b.kind = 'booking'
)
SELECT booking_id, lead_id, payment_id, paid_at, canceled_at, sold,
       CASE
           WHEN sold AND canceled_at IS NOT NULL THEN 'Продажа сохранена после оплаты и отмены'
           WHEN sold THEN 'Продажа по первой оплате'
           WHEN canceled_at IS NOT NULL THEN 'Исключена по отмене до оплаты или в момент оплаты'
           ELSE 'Нет оплаты'
       END AS reason,
       source, account, booked_at, nights
FROM linked;
