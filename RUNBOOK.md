# Эксплуатация демостенда

## Запуск и проверка

Из корня проекта выполните `docker compose up --build -d --wait`, затем `docker compose ps`. Приложение выполняет `alembic upgrade head` перед запуском. Проверка готовности - `curl -fsS http://127.0.0.1:8501/_stcore/health`. При ошибке смотрите `docker compose logs db app`. На Linux init.sql должен читаться контейнером, в том числе при rootless Docker (`chmod 644 init.sql`). Если сеть требует свой центр сертификации, подключите доверенный PEM как BuildKit secret с ID ca через локальное переопределение Compose.

Команды ниже выполняются внутри `docker compose exec app sh`. Скопировать файл с хоста можно через `docker compose cp ./batch.jsonl app:/tmp/batch.jsonl`. Журнал, позиции и данные остаются в томе pgdata после `docker compose down`. Файлы внутри контейнера приложения исчезают при его замене. Чтобы сохранить результат, выполните на хосте `docker compose cp app:/tmp/report.csv ./report.csv`.

## Повтор и восстановление

```bash
python -m app import /tmp/batch.jsonl --dry-run
python -m app import /tmp/batch.jsonl --batch-size 5000
python -m app import /tmp/batch.jsonl --resume
python -m app import /tmp/batch.jsonl --start 2026-12-19 --end 2026-12-20
python -m app report --start 2026-12-19 --end 2026-12-20 --grouping account --csv /tmp/report.csv
python -m app reconcile
```

* Без resume файл проходит целиком. Повтор увеличивает число доставок. Отчет по прежним фактам остается прежним.
* При остановке запустите тот же файл с теми же границами периода и resume. Позиция - число уже обработанных строк. При завершенном файле новых доставок не будет. Смена содержимого или границ создает другой набор. Новые строки при дописывании обнаружатся при полном чтении.
* Для догрузки задавайте период события по Москве. Вне периода валидные строки записываются как skipped. Если не хватает зависимостей, догрузите смежные дни. Проверьте и дату старой продажи, и дату более раннего платежа.
* При ошибках данных процесс завершает файл. Проверяйте invalid, conflict и pending даже при коде возврата 0. Исправленную некорректную строку отправьте новым файлом. Конфликт не замещает факт. Сравните обе версии в «Качестве данных» и согласуйте авторитетную версию с поставщиком. Автокоррекции принятой версии нет.
* После сбоя сессии PostgreSQL снимает блокировку при разрыве соединения. До следующего импорта статус может оставаться running. Раздел «Импорт» показывает попытки и контрольные точки. Для проверки восстановления на чистом стенде выберите «Сценарии → Сбой и восстановление». После 5 строк следующий пакет откатывается, затем повторяется с 6-й строки.

## Сверка

```bash
python -m app reconcile --expected data/expected.json
python -m app generate --leads 1000 --seed 42 --output /tmp/set
python -m app import /tmp/set/duplicates.jsonl
python -m app reconcile --expected /tmp/set/expected.json
```

Первую команду применяйте к исходному сценарию. Для следующих трех используйте отдельную пустую базу. Эталон - массив строк общей сводки без разрезов за все дни периода подряд. Сравниваются все семь числовых полей. Код 1 означает расхождение или ошибку команды. Без эталона differences равно null. Счетчики накопительные за всю историю, включая прерванные попытки, а сравнение касается только дат эталона. Число received равно сумме accepted, duplicate, conflict, invalid, skipped. Категория pending пересекается с accepted.

Для проверки конкретной продажи на хосте откройте `docker compose exec db psql -U importer -d hospitality`.

```sql
SELECT l.source, l.account, l.external_id AS lead, b.external_id AS booking,
       p.external_id AS payment, s.paid_at, s.sold, s.nights, s.reason
FROM sales s JOIN events l ON l.id=s.lead_id
JOIN events b ON b.id=s.booking_id
LEFT JOIN events p ON p.id=s.payment_id;

SELECT run_id,line,outcome,error,encode(payload,'escape')
FROM deliveries WHERE outcome IN ('invalid','conflict') ORDER BY received_at DESC LIMIT 20;

SELECT e.source,e.account,e.external_id,p.reason FROM pending p JOIN events e USING(id);
```

## Границы безопасности

Это локальный синтетический стенд. Интерфейс не имеет аутентификации. PostgreSQL слушает только Unix-сокет в общем томе с локальным trust. Роль importer не является защитой при компрометации контейнера. Не публикуйте стенд в сети, не подключайте боевые базы и не загружайте персональные данные. Вся строка сохраняется в журнале. Режим DEMO_MODE=1 включает очистку всех данных проекта с подтверждением и демонстрацию сбоя. Для отключения установите DEMO_MODE=0 в .env и пересоздайте app. Обычный импорт остается доступен.
