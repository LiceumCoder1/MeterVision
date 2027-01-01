import {
  $,
  api,
  all,
  activity,
  show,
  busy,
  esc,
  icon,
  state,
  date,
  local,
  iso,
  label,
  amount,
} from "./common.js";

const home = state.page === "home",
  water = "#2485fa",
  power = "#f5a414";
const kind = (m) => (m.kind === "water" ? "Вода" : "Электроэнергия");
const badge = (m) =>
  `<i class="${m.kind}">${icon(m.kind === "water" ? "droplet" : "zap")}</i>`;
const empty = (text) => `<div class="empty">${text}</div>`;
const events = (r) =>
  r.events.length
    ? `<span class="error">${r.events.map((e) => esc(e.message)).join(" · ")}</span>`
    : r.analysis_status === "pending"
      ? '<span class="pill">Ожидает анализа</span>'
      : '<span class="pill ok">Без аномалий</span>';
const fmt = (s) => (s == null ? "—" : String(s).replace(".", ","));
const day = (s) => local(new Date(s)).slice(0, 10);
const nextDay = (s) => {
  const d = new Date(s + "T00:00");
  d.setDate(d.getDate() + 1);
  return d;
};
const actions = {
  "reading.confirm": "Показание подтверждено",
  "reading.edit": "Показание изменено",
  "photo.retry": "Повторное распознавание",
  "meter.create": "Прибор добавлен",
  "meter.update": "Прибор изменён",
  "meter.archive": "Прибор в архиве",
  "admin.bootstrap": "Администратор зарегистрирован",
  "user.access": "Права изменены",
  "policy.update": "Настройки изменены",
};
let meters = [],
  historyRows = [],
  offset = 0,
  chart;
function sum(rows) {
  if (!rows.length) return null;
  const scale = Math.max(...rows.map((r) => r.m.scale));
  const total = rows.reduce(
    (n, r) =>
      n +
      BigInt(r.consumption.replace(".", "")) * 10n ** BigInt(scale - r.m.scale),
    0n,
  );
  const s = String(total).padStart(scale + 1, "0");
  return scale ? s.slice(0, -scale) + "." + s.slice(-scale) : s;
}
function draw(labels, series, bar = false) {
  chart?.destroy();
  const plot = $(".plot");
  if (!series.some((s) => s.data.some((v) => v != null))) {
    plot.innerHTML = empty(
      home
        ? "Пока нет данных о расходе"
        : $("#meter").value
          ? "Недостаточно измерений"
          : "Выберите прибор для построения графика",
    );
    return;
  }
  plot.innerHTML = '<canvas aria-label="График измерений"></canvas>';
  const ctx = $("canvas").getContext("2d");
  const scales = {
    x: {
      grid: { display: false },
      ticks: { maxRotation: 0, maxTicksLimit: innerWidth < 600 ? 4 : 9 },
    },
  };
  const datasets = series.map(({ title, data, color, alerts = [] }, i) => {
    const grad = ctx.createLinearGradient(0, 0, 0, 240);
    grad.addColorStop(0, color + "40");
    grad.addColorStop(1, color + "03");
    const colors = data.map((_, j) => (alerts[j] ? "#e34251" : color));
    scales["y" + i] = {
      position: i ? "right" : "left",
      beginAtZero: bar || home,
      border: { display: false },
      grid: { display: !i, color: "#eaf0f6" },
      ticks: { maxTicksLimit: 6 },
    };
    return {
      label: title,
      data,
      yAxisID: "y" + i,
      borderColor: color,
      backgroundColor: bar ? colors : grad,
      pointBackgroundColor: colors,
      pointBorderColor: "#fff",
      pointBorderWidth: 1.5,
      pointRadius: data.map((_, j) =>
        alerts[j] ? 6 : data.length > 32 ? 2 : 4,
      ),
      pointHitRadius: 12,
      borderWidth: bar ? 0 : 2.6,
      borderRadius: 5,
      maxBarThickness: 50,
      fill: !bar,
      cubicInterpolationMode: "monotone",
      spanGaps: true,
    };
  });
  chart = new Chart(ctx, {
    type: bar ? "bar" : "line",
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      locale: "ru-RU",
      scales,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: !home },
        tooltip: {
          callbacks: {
            afterLabel: (c) =>
              series[c.datasetIndex].alerts?.[c.dataIndex]
                ? "Есть аномалия"
                : "",
          },
        },
      },
    },
  });
}
async function overview() {
  $("#today").textContent = new Date().toLocaleDateString("ru-RU", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  const a = await activity;
  const start = new Date();
  start.setHours(0, 0, 0, 0);
  start.setDate(start.getDate() + 1 - Number($("#period").value));
  const rows = historyRows.filter(
    (r) => new Date(r.taken_at) >= start && new Date(r.taken_at) <= new Date(),
  );
  const active = meters.filter((m) => m.status === "active");
  const n = active.filter((m) => m.kind === "water").length;
  const dates = [
    ...new Set(
      rows.filter((r) => r.consumption != null).map((r) => day(r.taken_at)),
    ),
  ].sort();
  const metrics = (type, symbol, title, value, unit, foot) =>
    `<article class="card ${type}"><div class="metric-title"><i>${icon(symbol)}</i>${title}</div><strong>${value} <small>${unit}</small></strong><div class="muted">${foot}</div></article>`;
  let cards = metrics(
    "blue",
    "gauge",
    "Активные приборы",
    active.length,
    "",
    `Вода · ${n} &nbsp; Электричество · ${active.length - n}`,
  );
  const series = ["water", "electricity"].map((type, i) => {
    const selected = rows.filter(
      (r) => r.m.kind === type && r.consumption != null,
    );
    const title = i ? "Электроэнергия" : "Вода",
      unit = i ? "кВт·ч" : "м³";
    const buckets = new Map();
    for (const r of selected) {
      const key = day(r.taken_at);
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(r);
    }
    cards += metrics(
      type,
      i ? "zap" : "droplet",
      title,
      fmt(sum(selected)),
      unit,
      selected.length ? "Расход за период" : "Нет данных о расходе",
    );
    return {
      title: title + ", " + unit,
      color: i ? power : water,
      data: dates.map((d) => sum(buckets.get(d) || [])),
      alerts: dates.map((d) => buckets.get(d)?.some((r) => r.events.length)),
    };
  });
  const pending =
    state.analysis === "0" || rows.some((r) => r.analysis_status === "pending");
  const count = rows.reduce((n, r) => n + r.events.length, 0);
  $("#metrics").innerHTML =
    cards +
    metrics(
      count ? "danger" : "neutral",
      "triangle-alert",
      "Аномалии",
      pending && !count ? "—" : count,
      "",
      state.analysis === "0"
        ? "Модуль не установлен"
        : pending
          ? "Ожидается анализ"
          : "За выбранный период",
    );
  draw(
    dates.map((d) =>
      new Date(d + "T00:00").toLocaleDateString("ru-RU", {
        day: "numeric",
        month: "short",
      }),
    ),
    series,
  );
  if (a)
    $("#actions").innerHTML =
      a.actions
        .slice(0, 4)
        .map(
          (x) =>
            `<div class="item"><i class="ok">${icon(x.action === "reading.confirm" ? "circle-check" : "activity")}</i><div>${actions[x.action] || "Действие в системе"}<small>${date(x.created_at)}</small></div></div>`,
        )
        .join("") +
      `<a class="queue" href="/capture">${icon("images")}Фото в очереди <b>${a.queued}</b></a>`;
  table(historyRows.slice(0, 5));
}
function selected() {
  const mid = $("#meter").value,
    type = $("#kind").value;
  const q = $("#search").value.toLowerCase().trim().replace(",", ".");
  const from = $("#start").value,
    to = $("#end").value;
  if (from && to && from > to) throw Error("Дата начала позже даты окончания");
  return historyRows.filter(
    (r) =>
      (!mid || r.meter_id === mid) &&
      (!type || r.m.kind === type) &&
      (!from || day(r.taken_at) >= from) &&
      (!to || day(r.taken_at) <= to) &&
      [r.m.name, r.m.serial, r.raw_text, r.value, r.candidate].some((x) =>
        x?.toLowerCase().includes(q),
      ),
  );
}
function compareValue(a, b) {
  const key = (s) => {
    const [whole, fraction = ""] = s.split(".");
    return whole.padStart(15, "0") + fraction.padEnd(14, "0");
  };
  return key(a).localeCompare(key(b));
}
function render() {
  show(null);
  let rows;
  try {
    rows = selected();
  } catch (e) {
    show(e);
    rows = [];
  }
  const mode = $("#mode").value,
    m = meters.find((m) => m.id === $("#meter").value);
  const points = m ? [...rows].reverse() : [];
  draw(
    points.map((p) => date(p.taken_at)),
    [
      {
        title:
          $("#mode").selectedOptions[0].text +
          ", " +
          (m?.unit || "") +
          (mode === "daily" ? "/сут" : ""),
        data: points.map((p) => (mode === "daily" ? p.daily : p[mode])),
        alerts: points.map((p) => p.events.length),
        color: m?.kind === "water" ? water : power,
      },
    ],
    mode !== "value",
  );
  if ($("#sort").value === "asc") rows.reverse();
  if ($("#sort").value === "value")
    rows.sort((a, b) => compareValue(a.value, b.value));
  table(rows);
}
function table(rows) {
  const titles = home
    ? ["Прибор", "Дата измерения", "Показание", "Расход", "Анализ", ""]
    : [
        "Прибор",
        "Дата измерения",
        "OCR",
        "Подтверждено",
        "Расход",
        "Правка",
        "Анализ",
        "",
      ];
  const slice = rows.slice(offset, offset + 10);
  $("#rows").innerHTML = rows.length
    ? `<table><thead><tr>${titles.map((t) => `<th>${t}</th>`).join("")}</tr></thead><tbody>${slice
        .map((r) => {
          const m = r.m;
          const cells = [
            `<a class="device" href="/meters/${m.id}/history">${badge(m)}<div>${esc(m.name)}<small>${kind(m)} · № ${esc(m.serial)}</small></div></a>`,
            date(r.taken_at),
            ...(home ? [] : [fmt(r.candidate)]),
            `<b>${fmt(r.value)} ${m.unit}</b>`,
            r.consumption == null ? "—" : fmt(r.consumption) + " " + m.unit,
            ...(home ? [] : [r.corrected ? "Да" : "Нет"]),
            events(r),
            `<button data-id="${r.id}" aria-label="Детали показания">${icon("chevron-right")}</button>`,
          ];
          return `<tr>${cells.map((c, i) => `<td data-label="${titles[i]}">${c}</td>`).join("")}</tr>`;
        })
        .join("")}</tbody></table>`
    : empty("Показаний пока нет");
  if (rows.length > 10) {
    $("#rows").insertAdjacentHTML(
      "beforeend",
      `<div class="row"><button id="prev" ${offset ? "" : "disabled"}>Назад</button>${offset + 1}–${offset + slice.length} из ${rows.length}<button id="next" ${offset + 10 >= rows.length ? "disabled" : ""}>Далее</button></div>`,
    );
    $("#prev").onclick = () => {
      offset -= 10;
      render();
    };
    $("#next").onclick = () => {
      offset += 10;
      render();
    };
  }
  for (const b of document.querySelectorAll("[data-id]"))
    b.onclick = () => details(slice.find((r) => r.id === b.dataset.id));
}
function details(r) {
  const m = r.m,
    own = m.owner_id === state.user;
  $("#detail").innerHTML = `<p>${esc(label(m))} · ${date(r.taken_at)}</p>
 ${own ? r.photo_ids.map((id) => `<img loading="lazy" src="/api/v1/photos/${id}/content" alt="Фото показания">`).join("") : ""}
 <p>Строка OCR · ${esc(r.raw_text)}<br>Распознано · ${fmt(r.candidate)}<br>Подтверждено · ${fmt(r.value)} ${m.unit}<br>Ручная правка · ${r.corrected ? "Да" : "Нет"}</p>${events(r)}
 ${
   own && m.status === "active"
     ? `<form class="stack"><label>Значение, ${m.unit}<input required name="value" inputmode="decimal" value="${r.value}"></label>
 <label>Дата измерения<input type="datetime-local" step="1" name="stamp" required value="${local(new Date(r.taken_at))}"></label>
 <div role="alert" class="error" hidden></div><button class="primary">Сохранить изменения</button></form>`
     : ""
 }`;
  $("dialog").showModal();
  if ($("#detail form"))
    $("#detail form").onsubmit = (e) => {
      e.preventDefault();
      const f = e.target;
      busy(
        e.submitter,
        async () => {
          await api("/meters/" + m.id + "/readings/" + r.id, "PATCH", {
            revision: r.revision,
            value: amount(f.elements.value, m),
            taken_at: iso(f.stamp.value),
          });
          location.reload();
        },
        $("#detail .error"),
      );
    };
}
async function feed() {
  const list = home
    ? (await api("/notifications?active=true&limit=3")).items
    : await all("/notifications?" + $("#notice-filter").value);
  if (!home) {
    $("#notice-filter").onchange = () => feed().catch((e) => show(e));
    $("#read-all").onclick = (e) =>
      busy(e.currentTarget, async () => {
        await api("/notifications/read-all", "PATCH");
        await feed();
      });
    $("#unread").textContent = (await api("/activity")).unread || "";
  }
  $("#feed").innerHTML =
    list
      .map((n) => {
        const m = meters.find((m) => m.id === n.meter_id);
        return `<article class="item"><i class="danger">${icon("triangle-alert")}</i><div><b>${n.kind === "growth" ? "Рост расхода" : n.kind === "interval" ? "Интервал" : "Аномалия"} · Предупреждение</b><small>${date(n.created_at)} · ${!n.active ? "Архив" : n.read_at ? "Прочитано" : "Новое"}</small><p>${esc(n.message)}</p><a href="/meters/${n.meter_id}/history?reading=${n.reading_id}">${m ? esc(label(m)) : "К показанию"} ${icon("arrow-right")}</a></div>
  ${n.read_at ? "" : `<button data-read="${n.id}">Прочитано</button>`}</article>`;
      })
      .join("") ||
    empty(
      state.analysis === "0"
        ? "Анализ недоступен. Новых уведомлений нет."
        : "Нет уведомлений",
    );
  if (list.length && state.analysis === "0")
    $("#feed").insertAdjacentHTML(
      "afterbegin",
      '<p class="warning">Анализ недоступен. Показаны сохранённые события.</p>',
    );
  for (const b of document.querySelectorAll("[data-read]"))
    b.onclick = () =>
      busy(b, async () => {
        await api("/notifications/" + b.dataset.read, "PATCH");
        await feed();
        $("#unread").textContent = (await api("/activity")).unread || "";
      });
}
async function init() {
  meters = await all("/meters?owner_id=" + state.user);
  meters.push(...(await all("/meters?status=archived&owner_id=" + state.user)));
  if ($("#feed")) await feed();
  if (state.page === "notifications") return;
  if (state.meter && !meters.some((m) => m.id === state.meter))
    meters.push(await api("/meters/" + state.meter));
  for (const m of meters) {
    const rows = await all("/meters/" + m.id + "/readings?direction=desc");
    rows.forEach((r, i) => {
      r.m = m;
      const prev = rows[i + 1];
      if (prev && r.consumption != null)
        r.daily = +(
          (Number(r.consumption) * 86400000) /
          (Date.parse(r.taken_at) - Date.parse(prev.taken_at))
        ).toPrecision(6);
      else r.daily = null;
      historyRows.push(r);
    });
  }
  historyRows.sort((a, b) => b.taken_at.localeCompare(a.taken_at));
  if (home) {
    $("#period").onchange = overview;
    return overview();
  }
  $("#meter").add(new Option("Все приборы", ""));
  for (const m of meters) $("#meter").add(new Option(label(m), m.id));
  $("#meter").value = state.meter;
  $("#filters").onsubmit = (e) => e.preventDefault();
  for (const s of document.querySelectorAll("input,select"))
    s.oninput = () => {
      offset = 0;
      if (s.id === "kind") {
        for (const o of $("#meter").options)
          o.hidden = !!(
            s.value &&
            o.value &&
            meters.find((m) => m.id === o.value).kind !== s.value
          );
        if ($("#meter").selectedOptions[0].hidden) $("#meter").value = "";
      }
      render();
    };
  for (const b of document.querySelectorAll("[data-format]"))
    b.onclick = () =>
      busy(b, async () => {
        const id = $("#meter").value;
        if (!id) throw Error("Для экспорта выберите один прибор");
        if ($("#search").value)
          throw Error("Очистите поиск. Экспорт учитывает прибор и период.");
        const q = new URLSearchParams({ format: b.dataset.format });
        if ($("#start").value) q.set("from", iso($("#start").value + "T00:00"));
        if ($("#end").value) q.set("to", iso(nextDay($("#end").value)));
        const blob = await api(
          "/meters/" + id + "/export?" + q,
          "GET",
          null,
          true,
        );
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "meter-" + id + "." + b.dataset.format;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      });
  render();
  const r = historyRows.find(
    (r) =>
      r.id === new URLSearchParams(location.search).get("reading") &&
      r.m.id === state.meter,
  );
  if (r) details(r);
}
init().catch((e) => {
  if ($("#rows")) $("#rows").textContent = "Не удалось загрузить историю";
  show(e);
});
