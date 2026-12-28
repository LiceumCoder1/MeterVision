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
