# MeterVision

Московская предпрофессиональная олимпиада школьников 2026/2027, «Информационные технологии». Кейс «Оцифровка показаний аналоговых счётчиков».

Планируемое веб-приложение распознаёт показания воды и электроэнергии по фото, сохраняет исправления, показывает историю и расход, выявляет аномалии и формирует отчёты.

**Стадия проектирования.** В репозитории есть каркас и спецификации. Запускаемого приложения, весов и install.sh пока нет. Три компонента создаст OpenCode при установке. Перед разработкой прочитайте [правила](AGENTS.md).

[Исходный код](https://github.com/LiceumCoder1/MeterVision) · [Задание](TASK.pdf) · [Матрица](docs/requirements.md) · [Архитектура и схемы](docs/architecture.md) · [БД](docs/database.md) · [REST API](docs/api.md) · [Установка и ресурсы](docs/installation.md) · [Испытания и видео](docs/testing.md)

Контракты OpenCode охватывают [аномалии](docs/contracts/anomalies.md), [экспорт](docs/contracts/export.md) и [справочник](docs/contracts/meter-directory.md).

~~~text
app/
  api/          HTTP и проверка прав
  domain/       сущности и ограничения
  services/     сценарии и транзакции
  ports/        прочие порты ядра
  storage/      SQLAlchemy и файловое хранилище
  vision/       подготовка фото и OCR
  web/          templates/ и static/ общего интерфейса
migrations/versions/   ревизии Alembic
models/                будущий манифест весов и лицензий
installation/prompts/  задания CLI
.opencode/skills/      навыки CLI
scripts/               оркестратор генерации
app/contracts/         независимые порты компонентов
tests/                 unit/ contracts/ integration/ e2e/ fixtures/
docs/contracts/        границы генерации
~~~

Вне поставки установщик создаст runtime/releases/<id>/generated/ и отдельный var/ для данных. Пустые каталоги сохранены через .gitkeep.

## Эксперимент OpenCode

[Результаты, зависимости и порядок запуска](docs/opencode-experiments.md). Скрипт scripts/generate_modules.sh проверяет генерацию изолированно. По умолчанию временные результаты удаляются. Доступ к моделям требуется во время запуска.
