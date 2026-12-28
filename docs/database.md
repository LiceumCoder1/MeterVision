# Хранение данных

SQLite не требует службы, сетевых учётных данных или отдельного буфера сервера. Для локального диска и небольшой команды подходит WAL с параллельными чтениями и одним писателем. Включать foreign_keys для каждого соединения, busy_timeout 3 с, короткие транзакции. При устойчивой конкуренции записей пересмотреть выбор в пользу PostgreSQL.

~~~mermaid
erDiagram
  USERS ||--o{ SESSIONS : has
  USERS ||--o{ METERS : owns
  USERS ||--o{ PHOTOS : uploads
  METERS ||--o{ PHOTOS : receives
  PHOTOS ||--o| READINGS : confirms
  METERS ||--o{ READINGS : records
  USERS ||--o{ READINGS : edits
  USERS ||--o{ POLICIES : sets
  POLICIES ||--o{ ANALYSES : governs
  METERS ||--o{ ANALYSES : scopes
  ANALYSES ||--o{ EVENTS : contains
  READINGS ||--o{ EVENTS : triggers
~~~

## Словарь

По умолчанию id INTEGER PK, обязательные поля NOT NULL, суффикс _id обозначает внешний ключ, ? допускает NULL. Время — INTEGER в секундах UTC, на входе обязателен часовой пояс. Перечисления защищены CHECK.

|Таблица|Поля и ограничения|
|---|---|
|users|login_norm UNIQUE, password_hash (Argon2id), role user/admin, blocked, created_at|
|sessions|user_id, token_hash UNIQUE, expires_at, csrf_hash. Индекс user_id|
|bootstrap|единственная строка id=1, invite_hash, used_at?. Погашение атомарно с регистрацией первого администратора|
|meters|owner_id → users, kind water/electricity, serial TEXT, location, digits 1…15, scale 0…digits−1, archived_at?, revision. Уникальны owner_id, kind, serial среди активных|
|photos|meter_id, uploader_id → users, path UNIQUE, digest, captured_at, status queued/running/ready/review/failed, attempts, raw_text?, ocr_units?, confidence?, model_version?, error_code?. Индекс status,id и UNIQUE(id,meter_id)|
|readings|meter_id, photo_id UNIQUE, taken_at, value_units, corrected BOOL, editor_id → users, confirmed_at. UNIQUE(meter_id,taken_at), FK(photo_id,meter_id) → photos(id,meter_id)|
|policies|growth_percent_bp, min_seconds, max_seconds, author_id → users, created_at. Неотрицательные границы, min ≤ max, каждая версия неизменна|
|analyses|meter_id, policy_id, revision, created_at, UNIQUE(meter_id,policy_id,revision). Фиксирует и успешный анализ без событий|
|events|analysis_id, reading_id, kind growth/interval, message, UNIQUE(analysis_id,reading_id,kind). Индекс reading_id|

digits — общее число цифр, scale — дробных. Значения хранятся как INTEGER в минимальных единицах, например 0012.30 → 1230 при scale=2. Сохранять исходную строку OCR и кандидата в photos неизменными после завершения. Признак правки вычисляет сервер по отличию от кандидата. При полном отказе нужна новая фотография. После первого фото фиксировать тип и формат шкалы. Диапазон проверять до записи. 100 базисных пунктов равны 1%.

## Согласованность

Подтверждение резервирует идентификатор будущей записи (случайный положительный 63-битный INTEGER, повтор при коллизии). Передать порту полную последовательность с новой записью, включая вставки задним числом. До фиксации перепроверить права, revision и активную версию политики. В одной транзакции записать показание, увеличить revision, сохранить анализ и события того же прибора. Конфликт возвращает 409. Текущий отчёт выбирает только последнюю ревизию и действующую политику, исключая дубли. При смене политики создавать новую версию, пересчитывать по приборам фоново, показывать ожидание до готовности. Не считать отсутствие анализа отсутствием событий. Сохранять только актуальный анализ на прибор после успешной замены для ограничения роста БД.

Файлы именовать случайными ключами. Запись через временный файл и атомарное переименование, удаление сирот после сверки с БД и выдержки времени. Перед миграцией остановить запись, сделать SQLite online backup и согласованную копию фото, проверить восстановление и foreign_key_check. Запретить каскадное удаление истории.
