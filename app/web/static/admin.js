import { $, api, busy, show, esc as h, icon, state, date } from "./common.js";

const section = $("#admin").dataset.section,
  controls = $("#controls"),
  dialog = $("dialog");
const actions = {
  "session.login": "Вход в систему",
  "admin.bootstrap": "Регистрация администратора",
  "user.access": "Изменение прав или блокировки",
  "meter.create": "Добавление прибора",
  "meter.update": "Изменение прибора",
  "meter.archive": "Архивация прибора",
  "reading.confirm": "Подтверждение показания",
  "reading.edit": "Изменение показания",
  "policy.create": "Настройка анализа",
  "photo.retry": "Повторное распознавание",
  "meter.calibration": "Калибровка прибора",
  "billing.retry": "Повтор передачи в биллинг",
};
const role = (r) => (r === "admin" ? "Администратор" : "Пользователь");
const resource = (k) =>
  k === "water"
    ? "Вода"
    : k === "electricity"
      ? "Электроэнергия"
      : "Все ресурсы";
const eventName = (k) => (k === "growth" ? "Рост расхода" : "Интервал");
const pill = (v, cls = "") => `<span class="pill ${cls}">${h(v)}</span>`;
const str = (v, unit = "") =>
  v == null ? "—" : h(String(v).replace(".", ",")) + (unit ? " " + unit : "");
const ratio = (n, total) =>
  total
    ? ((100 * n) / total).toLocaleString("ru-RU", {
        maximumFractionDigits: 1,
      }) + " %"
    : "—";
const device = (r) =>
  `<a href="/meters/${r.meter_id}/history?reading=${r.reading_id || r.id}">${h(r.name)}</a><small>№ ${h(r.serial)} · ${resource(r.kind)}</small>`;
const unavailable = "Модуль анализа не установлен. События недоступны.";
let charts = [],
  query,
  sequence = 0;
function status(message, cls = "") {
  const el = $("#status");
  el.hidden = !message;
  el.textContent = message || "";
  el.className = cls;
}
function metrics(cards) {
  const el = $("#stats");
  el.hidden = false;
  el.innerHTML = cards
    .map(
      ([title, value, foot, color = "blue", symbol = "activity"]) =>
        `<article class="card ${color}"><div class="metric-title"><i>${icon(symbol)}</i>${title}</div><strong>${value}</strong><div class="muted">${foot}</div></article>`,
    )
    .join("");
}
function graph(title, labels, values, color = "#2879ff", type = "bar") {
  const panel = $(".plots");
  panel.hidden = false;
  const box = document.createElement("section");
  box.className = "card";
  panel.append(box);
  box.innerHTML = `<h2>${title}</h2>${values.some((x) => x != null) ? '<div class="plot"><canvas></canvas></div>' : '<div class="empty">Нет данных для графика</div>'}`;
  if (!box.querySelector("canvas")) return;
  const ring = type === "doughnut";
  charts.push(
    new Chart(box.querySelector("canvas"), {
      type,
      data: {
        labels,
        datasets: [
          {
            data: values,
            label: title,
            backgroundColor: color,
            borderColor: ring ? "white" : color,
            borderRadius: type === "bar" ? 4 : 0,
            maxBarThickness: 45,
            pointRadius: 3,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        locale: "ru-RU",
        plugins: { legend: { display: ring, position: "bottom" } },
        scales: ring
          ? {}
          : {
              x: {
                ticks: { maxTicksLimit: 6, maxRotation: 0 },
                grid: { display: false },
              },
              y: { beginAtZero: true, ticks: { precision: 0 } },
            },
      },
    }),
  );
}
function totals(t, available, overview) {
  const waiting = !available
    ? unavailable
    : t.pending
      ? "Часть показаний ожидает анализа. Итоги по аномалиям пока недоступны."
      : "";
  status(waiting, waiting ? "warning" : "");
  const cards = [
    [
      "Активные приборы",
      t.active,
      `Вода · ${t.water_meters} &nbsp; Электричество · ${t.electricity_meters}`,
      "blue",
      "gauge",
    ],
    ["Расход воды", str(t.water, "м³"), "За период", "water", "droplet"],
    [
      "Электроэнергия",
      str(t.electricity, "кВт·ч"),
      "За период",
      "electricity",
      "zap",
    ],
    [
      "Аномалии",
      t.anomalies ?? "—",
      t.growth == null
        ? "Анализ не завершён"
        : `Рост · ${t.growth} &nbsp; Интервал · ${t.interval}`,
      t.growth || t.interval ? "danger" : "neutral",
      "triangle-alert",
    ],
    [
      "Подтверждено",
      t.confirmed,
      `Ожидают анализа · ${t.pending}`,
      "ok",
      "circle-check",
    ],
    [
      "Исправлено после OCR",
      ratio(t.ocr_edits, t.confirmed - t.manual),
      `${t.corrected - t.manual} из ${t.confirmed - t.manual} с кандидатом`,
      "blue",
      "pencil",
    ],
    [
      "Отказы OCR",
      ratio(t.failures, t.attempts),
      `${t.failures} из ${t.attempts} завершённых попыток`,
      "neutral",
      "scan-line",
    ],
  ];
  if (overview)
    cards.unshift([
      "Пользователи",
      t.users,
      `Активны · ${t.users - t.blocked} &nbsp; Заблокированы · ${t.blocked}`,
      "blue",
      "user-round",
    ]);
  else
    cards.push([
      "Ручной ввод и правки",
      t.corrected,
      `Без кандидата · ${t.manual}`,
      "blue",
      "pencil",
    ]);
  metrics(cards);
}
function overview({ totals: t, series, available }) {
  totals(t, available, true);
  const days = series.map((x) => x.day);
  const line = (name, key, color, type) =>
    graph(
      name,
      days,
      series.map((x) => x[key]),
      color,
      type,
    );
  line("Расход воды, м³", "water", "#198df3", "line");
  line("Электроэнергия, кВт·ч", "electricity", "#f5a414", "line");
  line("Подтверждено по датам", "confirmed");
  graph(
    "Аномалии по дате замера",
    days,
    series.map((x) => (x.growth == null ? null : x.growth + x.interval)),
    "#d94859",
  );
  graph(
    "Статусы показаний",
    ["В очереди", "Распознано", "Ошибка", "Подтверждено"],
    [t.queued, t.ready, t.failed, t.confirmed],
    ["#99a9c5", "#2287eb", "#dc4554", "#19a277"],
    "doughnut",
  );
  graph(
    "Подтверждение",
    ["Без правок", "Исправлено", "Ручной ввод"],
    [t.confirmed - t.corrected, t.corrected - t.manual, t.manual],
    ["#2185ff", "#f4ac26", "#919fc0"],
    "doughnut",
  );
  $("#list").hidden = false;
  $("#list").innerHTML =
    `<div class="row"><b>Фото в очереди сейчас · ${t.photos}</b><a href="/admin/readings">К показаниям ${icon("arrow-right")}</a></div><p class="muted">Доля исправлений отражает действия пользователей, а не точность OCR. Отказы включают неудачные попытки до ручного ввода. Даты измерений приведены в UTC.</p>`;
}
const details = (items) =>
  items
    .map(
      ([title, value]) =>
        `<div class="row"><span class="muted">${title}</span><b>${h(value)}</b></div>`,
    )
    .join("");
function open(title, html) {
  $("#caption").textContent = title;
  $("#body").innerHTML = html;
  show(null, $("dialog .error"));
  dialog.showModal();
}
$("#close").onclick = () => dialog.close();
function user(u) {
  open(
    "Аккаунт · " + u.login,
    details([
      ["ID", u.id],
      ["Роль", role(u.role)],
      ["Статус", u.blocked ? "Заблокирован" : "Активен"],
      ["Регистрация", date(u.created_at)],
      ["Приборы с архивом", u.meters],
      ["Подтверждено", u.confirmed],
    ]) +
      `<div class="row"><button id="role">${u.role === "admin" ? "Снять права администратора" : "Назначить администратором"}</button><button id="block">${u.blocked ? "Разблокировать" : "Заблокировать"}</button></div>`,
  );
  for (const [id, body] of [
    ["role", { role: u.role === "admin" ? "user" : "admin" }],
    ["block", { blocked: !u.blocked }],
  ]) {
    const btn = $("#" + id);
    btn.onclick = () => {
      if (
        !confirm(
          btn.textContent +
            " — " +
            u.login +
            "? Все сеансы пользователя будут завершены.",
        )
      )
        return;
      busy(
        btn,
        async () => {
          $("#body .row:last-child").inert = true;
          try {
            await api("/admin/users/" + u.id, "PATCH", {
              ...body,
              revision: u.revision,
            });
          } finally {
            $("#body .row:last-child").inert = false;
          }
          dialog.close();
          if (u.id === state.user) return location.replace("/login");
          await load(query);
        },
        $("dialog .error"),
      );
    };
  }
}
function reading(r) {
  open(
    "Показание № " + r.id,
    details([
      ["Владелец", r.login],
      ["Прибор", r.name],
      ["Место", r.location],
      ["Дата", date(r.taken_at)],
      ["Загрузка", date(r.uploaded_at)],
      ["Подтверждение", date(r.confirmed_at)],
      ["Строка OCR", r.raw_text],
      ["Кандидат", r.candidate],
      ["Итог", r.value + " " + r.unit],
      ["Расход", r.consumption],
      ["Ручная правка", r.corrected ? "Да" : "Нет"],
      ["Рост", r.growth],
      ["Интервал", r.interval],
    ]) + device(r),
  );
}
const fields = {
  role: "Роль",
  blocked: "Блокировка",
  login: "Логин",
  kind: "Ресурс",
  serial: "Номер",
  location: "Место",
  name: "Прибор",
  status: "Состояние",
  growth_percent: "Рост, %",
  min_seconds: "Мин., с",
  max_seconds: "Макс., с",
  scale: "Дробных знаков",
  digits: "Разрядов",
  revision: "Версия",
  mechanism: "Механизм",
  installed_on: "Установка",
  owner_id: "ID владельца",
};
function describe(v) {
  if (v == null || typeof v !== "object") return v;
  return Object.entries(fields)
    .filter(([k]) => k in v)
    .map(([k, t]) => {
      const names = {
        user: "Пользователь",
        admin: "Администратор",
        true: "Да",
        false: "Нет",
        water: "Вода",
        electricity: "Электроэнергия",
        active: "Активен",
        inactive: "Неактивен",
        archived: "Архив",
        roller: "Барабанный",
        analog: "Аналоговый",
        dial: "Стрелочный",
        mixed: "Смешанный",
      };
      const value = ["role", "kind", "blocked", "status", "mechanism"].includes(
        k,
      )
        ? names[v[k]]
        : v[k];
      return t + " · " + (value ?? "—");
    })
    .join(", ");
}
function audit(r) {
  const d = r.details;
  open(
    actions[r.action] || "Действие",
    details([
      ["Исполнитель", r.login],
      ["Время", date(r.created_at)],
      ["ID объекта", r.target_id],
      ["До", describe(d.before)],
      ["После", describe(d.after ?? d.value ?? (d.growth_percent ? d : null))],
      ...(d.before_time
        ? [
            ["Дата до", date(d.before_time)],
            ["Дата после", date(d.after_time)],
          ]
        : []),
      ...(d.previous ? [["Исходное фото", d.previous]] : []),
    ]),
  );
}
function table(data, headers, row, detail) {
  const { items, next_cursor } = data,
    cursor = Number(query.get("cursor") || 0);
  const el = $("#list");
  el.hidden = false;
  el.innerHTML = items.length
    ? `<table><thead><tr>${headers.map((x) => `<th>${x}</th>`).join("")}</tr></thead><tbody>${items
        .map(
          (item, i) =>
            `<tr>${row(item)
              .map(
                (cell, j) =>
                  `<td data-label="${headers[j]}"><div>${cell}</div></td>`,
              )
              .join(
                "",
              )}${detail ? `<td data-label=""><button data-index="${i}" aria-label="Подробнее">${icon("chevron-right")}</button></td>` : ""}</tr>`,
        )
        .join("")}</tbody></table>`
    : '<div class="empty">По выбранным условиям записей нет</div>';
  if (cursor || next_cursor)
    el.insertAdjacentHTML(
      "beforeend",
      `<div class="row"><button id="prev" ${!cursor ? "disabled" : ""}>Назад</button>Страница ${1 + cursor / 15}<button id="next" ${!next_cursor ? "disabled" : ""}>Далее</button></div>`,
    );
  for (const b of el.querySelectorAll("[data-index]"))
    b.onclick = () => detail(items[b.dataset.index]);
  for (const [btn, value] of [
    ["#prev", cursor - 15],
    ["#next", next_cursor],
  ])
    if ($(btn))
      $(btn).onclick = () => {
        const q = new URLSearchParams(query);
        q.set("cursor", value);
        load(q);
      };
}
function render(data) {
  if (section === "admin") return overview(data);
  if (section === "users")
    return table(
      data,
      ["ID", "Логин", "Роль", "Статус", "Регистрация", "Приборы", "Замеры", ""],
      (u) => [
        u.id,
        h(u.login),
        role(u.role),
        u.blocked ? pill("Заблокирован", "danger") : pill("Активен", "ok"),
        date(u.created_at),
        u.meters,
        u.confirmed,
      ],
      user,
    );
  if (section === "readings")
    return table(
      data,
      [
        "Пользователь",
        "Прибор",
        "Дата замера",
        "OCR",
        "Итог",
        "Расход",
        "Правка",
        "Анализ",
        "",
      ],
      (r) => [
        h(r.login),
        device(r) + "<small>" + h(r.location) + "</small>",
        date(r.taken_at),
        str(r.candidate),
        str(r.value, r.unit),
        str(r.consumption),
        r.corrected ? "Да" : "Нет",
        r.pending
          ? pill("Ожидание")
          : r.growth || r.interval
            ? pill([r.growth, r.interval].filter(Boolean).join(" · "), "danger")
            : pill("Завершён", "ok"),
      ],
      reading,
    );
  if (section === "anomalies") {
    if (!data.available)
      return status(
        unavailable + " Ожидают анализа · " + data.pending,
        "warning",
      );
    metrics([
      ["Рост расхода", data.growth, "События", "danger", "triangle-alert"],
      ["Интервал", data.interval, "События", "electricity", "clock-3"],
      ["Приборы", data.meters, "С аномалиями", "blue", "gauge"],
      ["Ожидают анализа", data.pending, "По дате замера", "neutral", "history"],
    ]);
    graph(
      "Обнаружено по датам, UTC",
      data.series.map((x) => x.day),
      data.series.map((x) => x.n),
      "#d94859",
    );
    return table(
      data,
      [
        "ID",
        "Обнаружение",
        "Пользователь",
        "Прибор",
        "Тип",
        "Описание",
        "Значение",
        "Параметры",
      ],
      (r) => [
        r.id,
        date(r.created_at),
        h(r.login),
        device(r),
        eventName(r.event),
        h(r.message),
        str(r.value, r.unit),
        `№ ${r.version} · ${str(r.growth_percent)} % · ${r.min_seconds}–${r.max_seconds} с`,
      ],
    );
  }
  if (section === "reports") {
    totals(data.totals, data.available, false);
    $("#csv").disabled = false;
    return table(
      data,
      [
        "Группа",
        "Активные",
        "Замеры",
        "Вода, м³",
        "Энергия, кВт·ч",
        "Рост / интервал",
        "Ожидают",
        "Правки",
        "Отказы OCR",
      ],
      (r) => [
        h(r.login) +
          (r.name ? `<small>${h(r.name)} № ${h(r.serial)}</small>` : ""),
        r.active,
        r.confirmed,
        str(r.water),
        str(r.electricity),
        str(r.growth) + " / " + str(r.interval),
        r.pending,
        r.corrected,
        r.failures,
      ],
    );
  }
  table(
    data,
    ["Дата", "Исполнитель", "Событие", "Объект", ""],
    (r) => [
      date(r.created_at),
      h(r.login),
      h(actions[r.action] || "Действие") +
        (r.details.corrected ? " · ручной ввод или правка" : ""),
      ({
        admin: "Пользователь",
        session: "Пользователь",
        user: "Пользователь",
        meter: "Прибор",
        policy: "Версия",
        reading: "Показание",
        photo: "Фото",
      }[r.action.split(".")[0]] || "Запись") +
        " № " +
        r.target_id,
    ],
    audit,
  );
}

async function load(params) {
  const seq = ++sequence;
  show(null);
  status("Загрузка…", "loading");
  for (const chart of charts) chart.destroy();
  charts = [];
  for (const key of ["#stats", ".plots", "#list"]) {
    $(key).hidden = true;
    $(key).replaceChildren();
  }
  if ($("#csv")) $("#csv").disabled = true;
  try {
    const path = section === "admin" ? "overview" : section;
    const result = await api("/admin/" + path + "?" + params);
    if (seq !== sequence) return;
    query = params;
    status("");
    render(result);
  } catch (e) {
    if (seq === sequence) {
      status("Повторите запрос кнопкой выше.");
      show(e);
    }
  }
}
const period = $("#period");
function dates() {
  const now = new Date(),
    start = new Date();
  start.setUTCDate(now.getUTCDate() - Number(period.value) + 1);
  controls.from.value = period.value ? start.toISOString().slice(0, 10) : "";
  controls.to.value = period.value ? now.toISOString().slice(0, 10) : "";
}
function filters() {
  const params = new URLSearchParams();
  for (let [key, v] of new FormData(controls)) {
    if (!v.trim()) continue;
    if (key === "from" || key === "to") {
      const d = new Date(v + "T00:00:00Z");
      if (key === "to") d.setUTCDate(d.getUTCDate() + 1);
      v = d.toISOString().replace(".000", "");
    }
    if (key.endsWith("_id")) {
      v = v.split(" · ")[0];
      if (!/^[1-9]\d*$/.test(v))
        throw Error("Выберите вариант из подсказок или укажите ID");
    }
    params.set(key, v);
  }
  if (section === "reports") params.set("view", "summary");
  params.set("limit", 15);
  return params;
}
function suggest(field) {
  const accounts = field.list.id === "accounts";
  let timer;
  field.oninput = () => {
    clearTimeout(timer);
    const value = field.value;
    timer = setTimeout(async () => {
      try {
        const response = await api(
          (accounts ? "/admin/users?" : "/meters?archived=true&") +
            "limit=12&q=" +
            encodeURIComponent(value),
        );
        if (field.value === value)
          field.list.replaceChildren(
            ...response.items.map(
              (x) =>
                new Option(
                  "",
                  x.id +
                    " · " +
                    (accounts ? x.login : x.name + " № " + x.serial),
                ),
            ),
          );
      } catch (e) {
        show(e);
      }
    }, 250);
  };
  field.onfocus = () => field.oninput();
}
function seconds(v) {
  if (/^\d+([.,]\d{1,2})?$/.test(v))
    return Math.round(Number(v.replace(",", ".")) * 3600);
  if (/^\d+:[0-5]\d:[0-5]\d$/.test(v))
    return v.split(":").reduce((n, x) => n * 60 + Number(x), 0);
  throw Error("Введите часы или время в формате ЧЧ:ММ:СС");
}
function hours(n) {
  return n % 3600
    ? [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
        .map((x) => String(x).padStart(2, "0"))
        .join(":")
    : n / 3600;
}
function settings() {
  const form = $("#policy"),
    resource = $("#resource");
  let version;
  async function current(saved = false) {
    const seq = ++sequence;
    $("#save").disabled = true;
    show(null);
    status("Загрузка…", "loading");
    try {
      const data = await api("/admin/policy?kind=" + resource.value);
      if (seq !== sequence) return;
      version = data.id;
      $("#version").textContent =
        "Версия " + version + (data.kind ? "" : " · общая");
      form.growth_percent.value = data.growth_percent;
      form.min_seconds.value = hours(data.min_seconds);
      form.max_seconds.value = hours(data.max_seconds);
      $("#save").disabled = false;
      status(
        (saved ? "Параметры сохранены. " : "") +
          (data.status === "complete"
            ? "Пересчёт завершён."
            : (state.analysis === "0" ? unavailable + " " : "") +
              "Ожидают анализа · " +
              data.pending),
        data.status === "complete" ? "ok" : "warning",
      );
    } catch (e) {
      if (seq !== sequence) return;
      status("");
      show(e);
    }
  }
  resource.onchange = $("#reload").onclick = () => current();
  form.onsubmit = async (e) => {
    e.preventDefault();
    await busy($("#save"), async () => {
      const body = {
        kind: resource.value,
        revision: version,
        growth_percent: form.growth_percent.value.replace(",", "."),
        min_seconds: seconds(form.min_seconds.value),
        max_seconds: seconds(form.max_seconds.value),
      };
      if (!/^\d{1,8}(\.\d{1,2})?$/.test(body.growth_percent))
        throw Error(
          "Проверьте процент роста. Допустимо до двух знаков после запятой.",
        );
      form.inert = true;
      status("Сохранение и пересчёт…", "loading");
      try {
        await api("/admin/policy", "PUT", body);
        await current(true);
      } catch (e) {
        status("Обновите параметры перед повтором.");
        throw e;
      } finally {
        form.inert = false;
      }
    });
  };
  current();
}
if (controls) {
  if (period) {
    period.onchange = dates;
    dates();
    controls.from.oninput = controls.to.oninput = () => (period.value = "");
  }
  for (const field of controls.querySelectorAll("input[list]")) suggest(field);
  if (section === "audit") {
    const select = controls.elements.action;
    for (const [key, title] of Object.entries(actions))
      select.add(new Option(title, key));
    select.value = new URLSearchParams(location.search).get("action") || "";
  }
  controls.onsubmit = (e) => {
    e.preventDefault();
    try {
      load(filters());
    } catch (e) {
      show(e);
    }
  };
  if ($("#csv")) {
    controls.oninput = () => ($("#csv").disabled = true);
    $("#csv").onclick = (e) =>
      busy(e.currentTarget, async () => {
        const data = await api(
          "/admin/reports?" + query + "&format=csv",
          "GET",
          null,
          true,
        );
        const a = document.createElement("a");
        a.href = URL.createObjectURL(data);
        a.download = "Сводка.csv";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      });
  }
  load(filters());
} else settings();
