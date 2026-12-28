# G3. Интерфейс справочника

Только OpenCode при установке создаёт generated/directory/index.html, directory.css и directory.js. Ядро монтирует GET /meters после входа, Jinja2 с автоэкранированием и общим base.html (блоки head, content, scripts), статические файлы по /generated/directory/. Контекст содержит viewer.id, viewer.role, csrf_token и api_base=/api/v1. Сценарии подключаются отдельным файлом, заголовок X-CSRF-Token обязателен для изменений.

Агенту поручен весь адаптивный интерфейс просмотра, создания, изменения и удаления с подтверждением. Поля и разрешения определяет [API](../api.md). Пользователь работает со своими записями. Администратор видит владельцев, выбирает пользователя при создании и управляет всеми приборами. Переход на страницу показаний ядра по /meters/{id}/history.

Приёмка проверяет пустое состояние, пагинацию, оба типа приборов, сохранение нулей номера, проверку разрядности, ошибки полей, отмену удаления, конфликт версии, потерю сессии, отказ сети и повторную загрузку. Проверить клавиатуру, подписи полей, ширину 360 px и экранирование места установки. Запрещены CDN, внешние запросы, секреты, обход API и изменение общих шаблонов. Отсутствие любого ресурса блокирует приёмку.

## Интерфейс v1

Точка подключения ядра — render_directory(viewer, csrf_token: str, api_base: str) → HTML через Jinja2 index.html с extends base.html. Viewer содержит id: str и role: user либо admin. Входные URL имеют тот же origin. CSS и JS подключать абсолютными путями /generated/directory/directory.css и /generated/directory/directory.js. Инициализация при загрузке страницы, без встроенного JS. Для обеих ролей запросить GET /api/v1/meters. Ответ списка содержит items: Meter[] и next_cursor: str|null. Параметр cursor загружает продолжение. Пример Meter представлен ниже.

~~~json
{"id":"7","owner_id":"42","kind":"water","serial":"0012","location":"Кухня","digits":6,"scale":2,"revision":3,"archived_at":null}
~~~

POST принимает kind, serial, location, digits и scale, для администратора также owner_id из GET /api/v1/admin/users (items с id и login). PATCH /api/v1/meters/{id} принимает изменённые поля и revision. DELETE по тому же адресу требует If-Match со строкой номера версии и window.confirm. Ответ на POST — 201 Meter, PATCH — 200 Meter, DELETE — 204 без тела. Обновить список после успеха. Для ошибок JSON содержит code, message, field и request_id. При 401 сообщить о необходимости входа, 403 о запрете, 409 предложить перечитать запись, 422 показать ошибку поля, при сбое сети дать повтор. Сохранять ввод при отказе. Не вставлять пользовательский HTML.

Для браузерных тестов применять data-testid со значениями add, save, error, empty, next и row-<id>, edit-<id>, delete-<id>. В форме использовать name по ключам DTO, select для kind (water/electricity) и owner_id, input для остальных полей. Значения digits и scale отправлять числами. Номер оставлять строкой. Разрядность 1…15, дробных знаков от 0 до digits−1.

Серверный API также возвращает name, integer_digits, unit, mechanism, installed_on, status и created_at. Исходный формат digits/scale поддерживается. При PATCH передавать только изменённые разрешённые поля и числовой revision. Эти расширения не меняют перечень разрешённых файлов G3.
