# MeterVision

Московская предпрофессиональная олимпиада школьников 2026/2027, «Информационные технологии». Кейс «Оцифровка показаний аналоговых счётчиков».

Сервер MeterVision ведёт учёт воды и электроэнергии, принимает фотографии, сохраняет исходные результаты OCR, подтверждения и правки, рассчитывает расход и управляет правами доступа.

**Доступны сервер и экспериментальный локальный OCR.** Проверяйте показание перед подтверждением. Полноценный веб-клиент и install.sh пока не готовы. Три компонента создаст OpenCode при установке. Перед разработкой прочитайте [правила](AGENTS.md).

## Локальный запуск API

Нужны Python 3.12 или 3.13 с venv и доступ к PyPI и Hugging Face на этапе загрузки весов. Из корня репозитория выполните команды ниже. При первом запуске команда invite печатает одноразовый секрет для регистрации первого администратора. Храните его отдельно, не публикуйте и не повторяйте команду при перезапуске.

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python models/fetch.py
python models/wheels.py
alembic upgrade head
python -m app.manage invite
uvicorn app.main:app --host 127.0.0.1 --port 8000
~~~

[Swagger UI](http://127.0.0.1:8000/docs) и [OpenAPI](http://127.0.0.1:8000/openapi.json) доступны после запуска. Для регистрации через POST /api/v1/users передайте login и password. Для первого администратора добавьте invite. При POST /api/v1/sessions браузер получает cookie и поле csrf. Для последующих изменений передавайте это значение в заголовке X-CSRF-Token. [Пример клиента](docs/api.md).

Для тестового окружения команда `python -m app.manage seed` создаёт demo, три прибора и девять показаний. Команда один раз печатает случайный пароль. Запускайте её после миграций на отдельной базе. Для этого до всех команд задайте `export MV_DB=var/demo.sqlite3`. По умолчанию используется var/meter.sqlite3. Для другого адреса настройте MV_ORIGIN с точной схемой, хостом и портом. Снаружи нужен HTTPS.

Для проверок установите requirements-dev.txt и системный пакет poppler-utils, затем выполните `python -m pytest -q`. Подробнее в [плане испытаний](docs/testing.md).

[Исходный код](https://github.com/LiceumCoder1/MeterVision) · [Задание](TASK.pdf) · [Матрица](docs/requirements.md) · [Архитектура и схемы](docs/architecture.md) · [БД](docs/database.md) · [REST API](docs/api.md) · [Установка и ресурсы](docs/installation.md) · [Испытания и видео](docs/testing.md)

Контракты OpenCode охватывают [аномалии](docs/contracts/anomalies.md), [экспорт](docs/contracts/export.md) и [справочник](docs/contracts/meter-directory.md).

~~~text
app/
  api/          HTTP и проверка прав
  domain/       сущности и ограничения
  services/     сценарии и транзакции
  ports/        прочие порты ядра
  storage/      SQLAlchemy, SQLite и хранение фотографий
  vision/       подготовка фото и OCR
  web/          templates/ и static/ общего интерфейса
migrations/versions/   ревизии Alembic
models/                загрузка и проверка контрольных сумм ONNX
ml/                    разметка, обучение и измерения
installation/prompts/  задания CLI
.opencode/skills/      навыки CLI
scripts/               оркестратор генерации
app/contracts/         независимые порты компонентов
tests/                 unit/ contracts/ integration/ e2e/ fixtures/
docs/contracts/        границы генерации
~~~

Вне поставки установщик создаст runtime/releases/<id>/generated/ и отдельный var/ для данных. Пустые каталоги сохранены через .gitkeep.

## Машинное зрение

[Устройство OCR и лицензии](docs/vision.md) · [Результаты испытаний](docs/vision-results.md) · [Подготовка выборки и замеры](ml/README.md)

Сервер запускается одним процессом. Новое фото обрабатывается автоматически. Опрос статуса и повтор по области описаны в docs/api.md. Кадры хранятся локально. Веса загружаются отдельно и в Git не входят.

## Эксперимент OpenCode

[Результаты, зависимости и порядок запуска](docs/opencode-experiments.md). Скрипт scripts/generate_modules.sh проверяет генерацию изолированно. По умолчанию временные результаты удаляются. Доступ к моделям требуется во время запуска.
