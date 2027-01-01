# База данных серверного ядра

Начальная схема ревизии [0001](../migrations/versions/0001_initial.py) и [ORM-моделей](../app/storage/models.py). SQLite подходит для одной машины с ограничением памяти, не требует отдельной службы и упрощает резервное копирование. WAL допускает параллельных читателей и одного писателя. При устойчивой конкуренции записей следует измерить ожидание блокировки и пересмотреть выбор в пользу PostgreSQL.

~~~mermaid
erDiagram
  USERS ||--o{ SESSIONS : has
  USERS ||--o{ METERS : owns
  USERS ||--o{ READINGS : uploads
  USERS ||--o{ READINGS : edits
  USERS ||--o{ AUDIT_LOG : performs
  USERS ||--o{ NOTIFICATIONS : receives
  USERS o|--o{ ANOMALY_SETTINGS : changes
  METERS ||--o{ READINGS : records
  READINGS ||--o{ READING_IMAGES : contains
  READINGS ||--o{ BILLING_EVENTS : queues
  READINGS ||--o{ NOTIFICATIONS : relates
  READINGS ||--o{ ANOMALIES : triggers
  ANOMALY_SETTINGS ||--o{ ANOMALIES : governs
  ANOMALY_SETTINGS o|--o{ METERS : analyzed
~~~

[Миграция 0002](../migrations/versions/0002_ocr.py) добавляет в readings два nullable JSON-текста. ocr_region хранит запрошенную область, ocr_details — результат локальной обработки, диагностические сообщения, время и модель. До подтверждения возможен новый черновик с копией фото. После ручного ввода по отказу сохраняются error_code и пустые поля OCR.

## Сущности

У каждой таблицы целочисленный первичный ключ id и created_at в секундах UTC. У прибора installed_on — календарная дата. Внешние ключи включаются на каждом соединении. Таблица bootstrap самостоятельна.

|Модель и таблица|Данные и ограничения|
|---|---|
|User · users|login и уникальный login_norm после NFKC и casefold, password_hash Argon2id, role, blocked|
|LoginSession · sessions|user_id, уникальный token_hash, csrf_hash, expires_at. Индексы по пользователю и сроку|
|Bootstrap · bootstrap|Единственная строка id=1, invite_hash, used_at. Погашение одновременно с регистрацией первого администратора|
|Meter · meters|owner_id, kind, serial, location, name, integer_digits, scale, unit, mechanism, installed_on, status, revision, archived_at, analyzed_policy_id. Уникальны владелец, ресурс и номер среди неархивных приборов|
|Reading · readings|meter_id, taken_at, created_at как дата загрузки, raw_text, ocr_units, value_units, corrected, confidence_ppm, author_id, editor_id, status, confirmed_at, error_code. Время подтверждённой записи уникально в рамках прибора|
|ReadingImage · reading_images|reading_id, digest SHA-256, mime и content BLOB. Файл загружается из БД только при запросе содержимого. Запрещены дубли хеша в одном показании|
|AnomalySettings · anomaly_settings|Версии порогов с author_id, growth_percent_bp, min_seconds и max_seconds. Начальные значения 50% и 20–28 часов выбраны для демонстрации, доступны для изменения|
|Anomaly · anomalies|reading_id, policy_id, kind и message. Один вид события на запись. Только результат порта OpenCode|
|Notification · notifications|user_id, reading_id, message и read_at. Персональное уведомление о новом событии|
|AuditLog · audit_log|actor_id, action, target_id и details в JSON. Тип целевого объекта определяется действием. В API нет методов изменения журнала|
|BillingEvent · billing_events|reading_id, revision прибора, value_units, status. Уникальная пара показания и версии. Запись в очередь без передачи во внешний биллинг|

## Точность и транзакции

Общая разрядность digits = integer_digits + scale, максимум 15. Минимум один целый разряд. Ввод — десятичная строка без знака и экспоненты. 0012.30 при scale=2 соответствует INTEGER 1230. В выдаче текст 12.30, исходная строка хранится отдельно. Неявного округления нет. Максимум 999999999999999 укладывается в SQLite INTEGER. Уверенность хранится в миллионных долях, процент в сотых долях процента. Тип хранения значений дополнительно проверен CHECK через typeof. Для неизменности raw_text, ocr_units и confidence_ppm миграция устанавливает триггер freeze_ocr.

Каждая запись проходит BEGIN IMMEDIATE до проверки сессии и версии. Лимит ожидания 3 с. Подтверждение или коррекция проверяет соседей, обновляет revision, передаёт историю подключённому порту и сохраняет результаты, аудит и событие биллинга в той же транзакции. При исключении выполняется откат. Если порта нет, ядро оставляет analyzed_policy_id пустым. Старые события тогда не показываются. При смене политики пересчёт синхронный. Для больших объёмов потребуется фоновая обработка.

Архивация не удаляет прибор, записи и файлы. История доступна по id. После первого черновика или подтверждения изменение ресурса и разрядности запрещено. Время измерения хранится с точностью до секунды. Расход считается по подтверждённым записям в хронологическом порядке до фильтрации и пагинации.

Фотографии и строки фиксируются атомарно. Цена такого решения — рост файла БД и WAL. Для копии используйте SQLite online backup, включая изображения. Перед обновлением проверьте свободное место и восстановление копии через PRAGMA integrity_check и foreign_key_check. Откат до base удаляет таблицы и предназначен для пустой тестовой базы.

## Ревизия 0003

Миграция 0003_admin добавляет users.revision с начальным значением 1 и nullable-поле anomaly_settings.kind. Старые политики общие. Для прибора выбирается самая новая версия среди общих и подходящих по ресурсу. Новая общая политика снова действует на оба ресурса. Параметры передаются прежнему порту Policy. В актуальном наборе событий пересчёт сохраняет идентификатор и время появления непрерывно существующей пары (reading_id, kind), обновляет сообщение и policy_id. Исчезнувшие события удаляются. Это снимок действующих событий, архив всех исчезнувших аномалий не ведётся.

Добавлены индексы по (status, taken_at) для readings, created_at для anomalies и audit_log, (kind, id) для anomaly_settings. При каждом подключении регистрируется агрегат exact_sum. Он приводит целочисленные дельты к общей точности 14 знаков целыми Python и отдаёт десятичную строку в масштабе самого точного прибора группы. Расход разных ресурсов суммируется отдельно.

Перед обновлением остановите запись и создайте проверенную копию SQLite. Откат 0003 удалит привязку версий к ресурсам и счётчики ревизий пользователей. Для возврата к прежним настройкам предпочтительно восстановить копию.
