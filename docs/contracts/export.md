# G2. История прибора

Только OpenCode во время установки создаёт generated/export.py. Порт версии 1 из app.contracts.export. Сигнатура write_history(meta: MeterMeta, rows: Iterable[HistoryRow], format: Literal["csv","xlsx"], target: BinaryIO) -> None.

Ядро проверяет доступ, выбирает один прибор и период, передаёт одноразовый поток по времени и открытый перематываемый временный файл. MeterMeta содержит serial, kind, unit (str), digits, scale (int). HistoryRow содержит taken_at (datetime UTC), raw_text (str), value (Decimal), corrected (bool), consumption (Decimal либо None). Агент отвечает за оба формата и представление полей. Запрещены обращения к БД и сети, изменение входа и закрытие target. Допустима заранее установленная openpyxl.

Колонки по порядку — Номер, Тип, Единица, Дата UTC, Исходное, Значение, Исправлено, Расход. Дата ISO 8601, признак да/нет, пропущенный расход пустой. CSV в UTF-8 с BOM, разделитель точка с запятой, дробная точка. XLSX с листом «История», текстовыми номерами и исходными строками, числовыми значениями. Сохранить начальные нули и кириллицу. Исключить исполнение пользовательских строк как формул.

При пустой истории нужны заголовки. Проверить чтение независимым парсером, кавычки, переводы строк, опасные префиксы, точность, большой поток и ошибку записи. Исключение ExportError из порта, исходная причина в закрытом журнале. Ядро удаляет частичный файл, отдаёт только завершённый результат с Content-Disposition attachment, именем по id и MIME text/csv или application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.

Подключение — generated.export.write_history, тип HistoryWriter. Вид прибора записывать как water/electricity, время с суффиксом +00:00. В CSV для опасных текстовых полей (первый значимый символ =, +, -, @) добавить начальный апостроф. В XLSX хранить как явный текст без изменения. При неизвестном формате или сбое записи вызвать ExportError из контракта. Путь и жизненный цикл файла контролирует ядро.

Разрешённые импорты — app.contracts.export, __future__, typing, collections, datetime, decimal, math, dataclasses, itertools, re, operator, enum, contextlib, csv, io, openpyxl, codecs, zipfile.
