import { $, api, busy, show, esc, date } from "./common.js";
const path = "/admin/integrations",
  states = {
    pending: "В очереди",
    retry: "Повтор",
    sending: "Отправка",
    sent: "Доставлено",
    failed: "Ошибка",
  };
let cursor = 0;
async function load(offset = cursor) {
  const {
    items,
    counts: c,
    health,
    last,
    error,
    next_cursor,
  } = await api(path + "?limit=15&cursor=" + offset);
  cursor = offset;
  $("#health").textContent = health;
  $("#health").className = health === "Доступен" ? "pill ok" : "pill";
  $("#counts").innerHTML = [
    ["Доставлено", c.sent],
    ["Ожидают", (c.pending || 0) + (c.retry || 0) + (c.sending || 0)],
    ["Ошибки", c.failed],
  ]
    .map(
      ([k, v]) =>
        "<article><small>" + k + "</small><h2>" + (v || 0) + "</h2></article>",
    )
    .join("");
  $("#last").textContent =
    "Последняя передача · " + (last ? date(last) : "нет данных");
  $("#failure").textContent = error
    ? "Последняя нерешённая ошибка · " + error
    : "";
  $("tbody").innerHTML = items
    .map((j, i) => {
      const p = j.payload;
      return `<tr>${[j.id, esc(p.serial), esc(p.value), date(j.created), '<span class="pill ' + (j.status === "sent" ? "ok" : j.error ? "danger" : "") + '">' + states[j.status] + "</span>", j.attempts, esc(j.error), '<button data-open="' + i + '">Детали</button>'].map((v, k) => '<td data-label="' + document.querySelectorAll("th")[k].textContent + '">' + v + "</td>").join("")}</tr>`;
    })
    .join("");
  document.querySelectorAll("[data-open]").forEach(
    (b) =>
      (b.onclick = () => {
        const j = items[b.dataset.open],
          p = j.payload;
        $("#body").innerHTML = [
          ["Идентификатор", p.event_id],
          ["Источник", p.source],
          ["Показание", p.reading_id],
          ["Версия", p.revision],
          ["Измерено", p.taken_at && date(p.taken_at)],
          ["Доставлено", j.delivered && date(j.delivered)],
          [
            "Ответ",
            j.receipt
              ? JSON.parse(j.receipt).status === "accepted"
                ? "Принято"
                : "Уже получено"
              : null,
          ],
          ["Ошибка", j.error],
        ]
          .map(([k, v]) => `<div class="row">${k}<b>${esc(v)}</b></div>`)
          .join("");
        if (p.event_id && ["retry", "failed"].includes(j.status)) {
          const button = document.createElement("button");
          button.textContent = "Повторить отправку";
          $("#body").append(button);
          button.onclick = () =>
            busy(button, async () => {
              $("#receipt").close();
              await api(path + "/" + j.id, "PATCH");
              await load();
            });
        }
        $("#receipt").showModal();
      }),
  );
  $("#prev").disabled = !cursor;
  $("#next").disabled = !next_cursor;
}
for (const [id, diff] of [
  ["prev", -15],
  ["next", 15],
  ["refresh", 0],
])
  $("#" + id).onclick = (e) => busy(e.currentTarget, () => load(cursor + diff));
load().catch((e) => show(e));
