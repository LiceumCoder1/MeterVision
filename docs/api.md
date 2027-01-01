# Контракт REST API v1

Префикс /api/v1. JSON UTF-8, фото — multipart/form-data. Даты ISO 8601 с зоной, показания и проценты — десятичные строки, id — строки целых чисел для точности в JS. Списки возвращают items и next_cursor, limit 1…100, по умолчанию 25. Даты фильтра from включительно, to исключительно. Ответ по умолчанию 200.

После входа сервер выдаёт случайную HttpOnly SameSite=Lax cookie с Secure под HTTPS. Изменения требуют CSRF-токен из сессии и проверку Origin. У публичных форм проверять Origin и ограничивать частоту. При блокировке или смене роли отозвать сессии. Внешний доступ только через HTTPS. Для каждого вложенного объекта проверять цепочку владельца. Администратор управляет всеми приборами, подтверждение доступно владельцу. Публичная регистрация не принимает role.

|Метод и путь|Вход → результат|Доступ|
|---|---|---|
|POST /users|login,password, необязательный одноразовый invite первого администратора → 201 id,role|публично|
|POST /sessions|login,password → id,role,csrf и cookie|публично|
|DELETE /sessions/current|204|вход|
|GET /admin/users|поиск q → id,login,role,blocked|админ|
|PATCH /admin/users/{id}|role и/или blocked → пользователь, нельзя лишить доступа последнего админа|админ|
|GET /meters|q, archived, owner_id для админа → список Meter|свои или админ|
|POST /meters|Meter без id и revision, owner_id по умолчанию текущий → 201 Meter|свои или админ|
|GET /meters/{id}|Meter|свои или админ|
|PATCH /meters/{id}|revision и изменяемые поля без owner_id → Meter|свои или админ|
|DELETE /meters/{id}|If-Match с revision → архив, 204|свои или админ|
|POST /meters/{id}/photos|files[] и соответствующие taken_at[] → 202 список photo_id,status либо ошибки элемента|владелец|
|GET /photos/{id}|status,raw_text,candidate,confidence,error_code,taken_at|владелец|
|POST /meters/{id}/readings|photo_id,taken_at,value,revision → 201 Reading и события|владелец|
|GET /meters/{id}/readings|from,to → Reading по времени, расход и события, состояние анализа|свои или админ|
|GET /meters/{id}/export|format=csv либо xlsx, from,to → вложение|свои или админ|
|GET /admin/policy|версия и параметры|админ|
|PUT /admin/policy|growth_percent,min_seconds,max_seconds → 202 версия и состояние пересчёта|админ|
|GET /admin/reports|from,to,owner_id,kind,format=json либо csv → по прибору число записей, начало и конец, расход, числа событий по видам|админ|
|GET /health/ready|204 либо 503 без внутренних деталей|проверка запуска|

Meter содержит id,owner_id,kind,serial,location,digits,scale,revision,archived_at. Reading содержит id,meter_id,taken_at,raw_text,candidate,value,corrected,consumption. Единицы water — м³, electricity — кВт·ч. Повтор идентичного подтверждения по photo_id возвращает имеющуюся запись, иное тело даёт 409. Пустая сводка содержит ноль строк. При незавершённом анализе сводка возвращает 202 с Retry-After.

Ошибка имеет вид `{"code":"reading_decreased","message":"Проверьте значение и дату","field":"value","request_id":"…"}`. 401 — нет сессии, 403 — роль/CSRF, 404 — неизвестный или чужой объект, 409 — конфликт состояния, 413 — размер, 415 — формат, 422 — поля или снижение относительно хронологических соседей, 429 — лимит, 503 — занятость или зависимость недоступна, 507 — нет места. Не возвращать трассировку. Ошибка фонового OCR видна в статусе фото.

## Уточнения работающего API

Описания ниже дополняют таблицу. Доступ по cookie mv_session, срок 12 часов. POST /users и /sessions принимают login длиной 3–64 символа (буквы, цифры, точка, дефис, подчёркивание) и password длиной 10–128 символов. Публичный вход и регистрация имеют общий предел 20 запросов за 60 секунд на IP в одном процессе. Роль через публичный API не принимается. Только предъявление локально выданного одноразового invite позволяет завести первого администратора. Изменение доступа отзывает все сессии затронутого пользователя. Заголовок X-CSRF-Token обязателен для авторизованных изменений. При наличии Origin сервер проверяет его точное совпадение с MV_ORIGIN.

|Метод|Назначение|
|---|---|
|GET /sessions/current|Текущая учётная запись|
|GET /admin/audit|Журнал по actor_id и action, новые записи первыми|
|GET /photos/{id}/content|Байты исходного файла для владельца|
|PATCH /meters/{id}/readings/{reading_id}|Коррекция подтверждённого значения владельцем, обязательны revision прибора и value, можно изменить taken_at|
|GET /notifications|Личные уведомления|
|PATCH /notifications/{id}|Отметка прочтения, 204|

Для списков используйте limit и cursor (смещение, полученное в next_cursor). Направление direction принимает asc или desc. Фильтры и сортировку сохраняйте при переходе к следующей странице.

* Пользователи — q по логину, role и blocked. Сортировка по id, login, created_at.
* Приборы — q по названию, месту и номеру, kind, owner_id, status. По умолчанию архив исключён, archived=true включает его, status=archived выбирает только архив. Сортировка по id, name, serial, location, installed_on или created_at.
* Подтверждённая история — q по тексту OCR, corrected, from и to. Сортировка по taken_at, uploaded_at или value. Время с точностью до секунды, например 2026-04-04T09:00:00+03:00. В URL знак плюса нужно кодировать как %2B.

При создании прибора передайте kind, serial, location, integer_digits и scale. Совместимый вариант для справочника — digits (общее число цифр) вместо integer_digits. По умолчанию scale=0. Дополнительные поля name (по умолчанию номер), mechanism (analog, dial, roller, mixed), installed_on (ГГГГ-ММ-ДД), status (active либо inactive). Единица unit вычисляется из kind, при явном вводе проверяется. Архивируется только через DELETE. Все изменения прибора и подтверждённых записей увеличивают revision. При 409 перечитайте прибор.

Для фото повторяйте multipart-поля files и taken_at без квадратных скобок. При group=true все фотографии относятся к одному черновику, нужна одна дата. Принимаются 1–8 JPEG или PNG до 10 МБ и 16 Мп каждый. Повтор того же содержимого на тот же прибор и дату отклоняется. Ответ items содержит photo_id, reading_id, status и результат либо ошибку элемента. Для одного некорректного файла возвращается HTTP-ошибка. До 8 ожидающих черновиков на пользователя.

После загрузки фоновый поток автоматически переводит queued в ready либо failed. GET /photos/{id} возвращает candidate (точная десятичная строка), raw_text (с ведущими нулями), confidence, error_code и объект ocr. При успехе в ocr есть photo_id выбранного кадра, model, elapsed_ms, warnings и box вида [x,y,width,height] после EXIF в пикселях исходного размера. При неудаче есть message и нет числового результата. При failed можно передать photo_id вместе с введённым вручную value и другими полями подтверждения. В истории сохраняются фото, код ошибки, corrected=true и null для raw_text, candidate и confidence.

POST /photos/{id}/retry доступен владельцу после ready или failed до подтверждения. Пример тела запроса ниже.

~~~json
{"x":100,"y":70,"width":200,"height":46}
~~~

Выделите только строку цифр с небольшим полем по краям. Сервер проверяет границы после EXIF. Возвращается 202 с новым photo_id. Используйте именно его при опросе и подтверждении. Нельзя повторно использовать старое значение после отказа нового запуска. Локальную команду ocr-result следует использовать только при остановленной очереди для импорта проверенных результатов.

POST /meters/{id}/readings принимает photo_id готового фото, revision, taken_at и value. Без photo_id это ручной ввод, кандидат и уверенность равны null, corrected=true. Для фото флаг показывает отличие текущего значения от OCR. В ответе также есть author_id, editor_id, uploaded_at, confirmed_at, status, photo_ids, confidence, revision, analysis_status и events. Показания передавайте только строкой. Дробные знаки сверх заданной точности отклоняются.

## Пример клиента

Для запуска примера нужен пакет requests на машине разработчика. Пример использует ранее созданную учётную запись demo и читает пароль из терминала.

~~~python
from getpass import getpass
import requests

api = "http://127.0.0.1:8000/api/v1"
with requests.Session() as client:
    login = client.post(api + "/sessions", json={"login": "demo", "password": getpass()})
    login.raise_for_status()
    client.headers["X-CSRF-Token"] = login.json()["csrf"]
    meter = client.get(api + "/meters").json()["items"][0]
    history = client.get(f"{api}/meters/{meter['id']}/readings")
    print(history.json())
    client.delete(api + "/sessions/current").raise_for_status()
~~~

Административная сводка агрегирует подтверждённые записи по прибору. В ядре без анализа она возвращает 202 по приборам с ожидающим анализом, а не нулевое число аномалий. CSV сводки не содержит строк истории. Страница справочника /meters находится вне префикса API. При отсутствии комплекта OpenCode страница, экспорт истории и проверка готовности отвечают 503.

## Дополнения для веб-клиента

* GET /api/v1/activity возвращает до пяти своих действий actions с action и created_at, число фото queued в ожидающих или обрабатываемых черновиках и число непрочитанных уведомлений unread. Содержимое административного аудита не передаётся.
* GET /api/v1/photos/{id} дополнен строковым meter_id и флагом processing. У работающего задания status остаётся queued. Конечные состояния ready, failed и confirmed прекращают опрос.
* GET /api/v1/notifications дополнен meter_id, kind=growth или interval, active и severity=warning. Для старых сообщений без типа возвращается anomaly. PATCH /api/v1/notifications/{id} без тела отмечает прочтение и отвечает 204.
* GET /login и /register публичны. Для /, /capture, /history, /meters/{id}/history, /meters, /notifications и /profile нужна сессия. Для /admin нужна роль admin. При отсутствии сессии страницы перенаправляют на вход. API сохраняет JSON и HTTP 401. /meters без G3 возвращает HTML с объяснением и HTTP 503.
* Для поиска предыдущего замера используется GET /api/v1/meters/{id}/readings с direction=desc, limit=1 и исключительной границей to. По умолчанию сервер сортирует по возрастанию.

## Администрирование с ревизии 0003

Все пути этого раздела относительно /api/v1/admin. Требуются действующая сессия администратора и для изменений X-CSRF-Token. GET /users, /readings, /anomalies, /audit и /reports?view=summary принимают limit и cursor. В интерфейсе 15 строк на страницу. Для выборок с периодом from включительно, to исключительно, формат ISO с часовым поясом. Проверка версии для старых клиентов остаётся необязательной. Новая панель всегда передаёт revision.

|Метод и путь|Параметры и результат|
|---|---|
|GET /users|q, role, blocked, sort=id/login/created_at, direction=asc/desc. У записи добавлены revision, meters с архивом и confirmed|
|PATCH /users/{id}|role и/или blocked, revision пользователя. При конфликте 409. Успех отзывает сессии изменённого аккаунта|
|GET /overview|Период. totals, series по дням UTC, available. Для диапазонов свыше 400 суток группировка по месяцам|
|GET /readings|Подтверждённые записи. Период, q, owner_id, meter_id, kind, mechanism, corrected, has_event, sort=taken_at/login/serial/uploaded_at и direction. В ответе метаданные прибора и владельца, строка OCR, кандидат, итог, расход, правка, pending и сообщения growth и interval. has_event=false исключает ожидающие анализа записи|
|GET /anomalies|Период обнаружения, q, owner_id, meter_id, kind, mechanism, event=growth/interval, sort=created_at/login/kind, direction. Возвращает действующие события с версией и параметрами, series, growth, interval, meters. pending считается по дате измерения независимо от вида события. При отсутствии порта available=false без статистики событий|
|GET /policy|Необязательный kind=water/electricity выбирает действующую политику ресурса. Без kind возвращается последняя общая. Дополнительно status и pending|
|PUT /policy|growth_percent строкой с точностью до сотых, min_seconds и max_seconds целыми от 0 до 2147483647, kind и revision из id прочитанной политики. Изменение без kind устанавливает общую политику. При устаревшей версии 409, при ошибке порта 503 с откатом, успех 202 и status=complete либо pending|
|GET /reports?view=summary|Период, owner_id, meter_id, kind, mechanism, group=meter/user, format=json/csv. JSON содержит totals, available, items и next_cursor. CSV содержит итоги и оба уровня группировки без пагинации и без строк истории|
|GET /audit|Период, actor_id, action. По убыванию id, включая login исполнителя и безопасные поля details|

В классическом режиме /reports без view сохраняется прежний ответ 202 при незавершённом анализе. Режим summary возвращает 200 и частичные итоги. growth, interval, anomalies равны null в группе с неполным анализом или без подключённого порта. Пустая ячейка CSV означает отсутствие результата. Учётные записи и очередь на обзоре отражают состояние всей системы сейчас. См. [определения метрик](admin.md).

## Калибровка, уведомления и доставка

Префикс /api/v1. Изменения требуют действующей сессии и X-CSRF-Token. Для GET доступны прежние limit и cursor в выборках.

|Маршрут|Поведение|
|---|---|
|GET, PUT /meters/{id}/calibration|Только владелец, [схема и пример](dial-calibration.md)|
|GET /photos/{id}|Для текущей группы progress содержит total, ready, failed и reading_id или null. После завершения ocr.frames содержит photo_id, status и raw, value, confidence, box, warnings либо code и message. ocr.photo_id определяет источник итогового OCR|
|POST /photos/{id}/retry|Создаёт новый черновик с группой. Для барабанов переданная рамка применяется к выбранному фото. Для стрелок применяется калибровка|
|GET /notifications|Необязательные фильтры read и active. В ответе available показывает наличие G1. Архив исключается из unread|
|PATCH /notifications/read-all|Без тела. Прочитать все собственные сообщения, ответ 204|
|GET /admin/integrations|Только admin. Статус health, счётчики counts, время last, ошибка error, items со снимком версии, квитанцией, числом попыток и состоянием, next_cursor|
|PATCH /admin/integrations/{id}|Только admin, без тела. ID строки очереди. Для retry или failed со снимком ставит pending, ответ 204. При невозможности повтора 409|

Внешний сервис имеет собственный [API](billing-api.md). Клиент MeterVision не принимает от пользователя параметры адреса или межсервисного секрета.
