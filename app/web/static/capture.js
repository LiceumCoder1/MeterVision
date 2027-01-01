import { calibration } from "./calibrate.js";
import {
  $,
  all,
  api,
  busy,
  show,
  esc,
  icon,
  label,
  local,
  date,
  iso,
  amount,
  state,
} from "./common.js";
import { region } from "./region.js";
let meters = [],
  files = [],
  stream,
  leaving = false;
const jobs = new Map();
function stop() {
  stream?.getTracks().forEach((t) => t.stop());
  stream = null;
}
window.addEventListener("pagehide", () => {
  leaving = true;
  stop();
});
$("#live").onclose = stop;
$("#cancel").onclick = () => $("#live").close();
$("#camera").onclick = async () => {
  if (!navigator.mediaDevices?.getUserMedia) {
    show(
      "Для прямой съёмки требуется HTTPS и разрешение камеры. Можно выбрать файл.",
    );
    $("#snap").click();
    return;
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 } },
    });
    if (leaving) return stop();
    $("video").srcObject = stream;
    $("#live").showModal();
  } catch {
    stop();
    show(
      "Нет доступа к камере. Разрешите съёмку или выберите файл из галереи.",
    );
  }
};
$("#shoot").onclick = () => {
  const v = $("video"),
    canvas = document.createElement("canvas");
  if (!v.videoWidth) return;
  canvas.width = v.videoWidth;
  canvas.height = v.videoHeight;
  canvas.getContext("2d").drawImage(v, 0, 0);
  canvas.toBlob(
    (b) =>
      b
        ? add([new File([b], "Снимок.jpg", { type: b.type })])
        : show("Не удалось получить снимок"),
    "image/jpeg",
    0.94,
  );
  $("#live").close();
};
$("#gallery").onclick = () => $("#files").click();
for (const input of [$("#files"), $("#snap")])
  input.onchange = () => {
    add(input.files);
    input.value = "";
  };
const drop = $("#drop");
drop.ondragover = (e) => {
  e.preventDefault();
  drop.classList.add("over");
};
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = (e) => {
  e.preventDefault();
  drop.ondragleave();
  add(e.dataTransfer.files);
};
const stamp = $("#stamp");
stamp.value = local(new Date());
stamp.onchange = () => {
  for (const f of files) f.stamp = stamp.value;
  preview();
};
function add(list) {
  show(null);
  for (const file of list) {
    if (files.length === 8) {
      show("В пакете не больше 8 фотографий");
      break;
    }
    const error =
      file.size > 10000000
        ? "Больше 10 МБ"
        : !["image/jpeg", "image/png"].includes(file.type)
          ? "Нужен JPEG или PNG"
          : "";
    files.push({
      file,
      invalid: !!error,
      error,
      src: error ? "" : URL.createObjectURL(file),
      stamp: stamp.value,
    });
  }
  preview();
}
const grouped = () => $("#batch").value === "group";
$("#batch").onchange = preview;
$("#meter").onchange = () => {
  for (const f of files) f.meter = null;
  preview();
};
function progress() {
  const cards = [...document.querySelectorAll("#results article")];
  const total = cards.reduce((n, c) => n + c.size, 0) + files.length;
  const success = cards.reduce((n, c) => n + (c.success || 0), 0);
  const errors =
    cards.reduce((n, c) => n + (c.errors || 0), 0) +
    files.filter((f) => f.error).length;
  $("#progress").textContent = total
    ? "Обработано " +
      (success + errors) +
      " из " +
      total +
      " · Распознано " +
      success +
      " · Ошибок " +
      errors +
      " · Ожидают " +
      (total - success - errors)
    : "";
  $("#accept").hidden = !document.querySelector(".review:checked");
}
$("#accept").onclick = (e) =>
  busy(e.currentTarget, async () => {
    for (const card of [...jobs.values()]) {
      if (
        card.querySelector(".review:checked") &&
        !card.inert &&
        card.querySelector("form").reportValidity()
      )
        await card.approve();
    }
  });
function preview() {
  $("#previews").innerHTML = files
    .map(
      (f) => `<div class="preview">
 ${f.src ? `<img src="${f.src}" alt="Предпросмотр">` : ""}
 <label>${esc(f.file.name)}<span class="error">${esc(f.error)}</span>
 <select aria-label="Прибор для фото" ${grouped() ? "hidden" : ""}></select>
 <input ${grouped() ? "disabled hidden" : ""} aria-label="Дата снимка" type="datetime-local" required step="1" value="${esc(f.stamp)}"></label>
 <button type="button" aria-label="Убрать фото">${icon("trash-2")}</button></div>`,
    )
    .join("");
  document.querySelectorAll(".preview").forEach((el, i) => {
    const select = el.querySelector("select");
    for (const m of meters) select.add(new Option(label(m), m.id));
    select.value = files[i].meter || $("#meter").value;
    select.onchange = () => (files[i].meter = select.value);
    el.querySelector("input").onchange = (e) => {
      files[i].stamp = e.target.value;
    };
    el.querySelector("button").onclick = () => {
      URL.revokeObjectURL(files[i].src);
      files.splice(i, 1);
      preview();
    };
  });
  $("#send").disabled = !files.some((f) => !f.invalid);
  progress();
}
function remember() {
  const q = new URLSearchParams();
  for (const id of jobs.keys()) q.append("photo", id);
  history.replaceState(null, "", "/capture" + (q.size ? "?" + q : ""));
}
$("#upload").onsubmit = async (e) => {
  e.preventDefault();
  const form = e.target;
  const groups = new Map();
  for (const f of files) {
    if (f.invalid) continue;
    const key = (!grouped() && f.meter) || $("#meter").value;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(f);
  }
  form.inert = true;
  await busy($("#send"), async () => {
    for (const [mid, batch] of groups) {
      const data = new FormData();
      data.append("group", grouped());
      if (grouped()) data.append("taken_at", iso(stamp.value));
      for (const f of batch) {
        data.append("files", f.file);
        if (!grouped()) data.append("taken_at", iso(f.stamp));
      }
      try {
        const { items } = await api("/meters/" + mid + "/photos", "POST", data);
        const seen = new Set();
        items.forEach((item, i) => {
          const f = batch[i];
          if (item.error) {
            f.error = item.error.message;
            return;
          }
          files.splice(files.indexOf(f), 1);
          URL.revokeObjectURL(f.src);
          if (seen.has(item.reading_id)) return;
          seen.add(item.reading_id);
          const card = document.createElement("article");
          card.className = "card stack";
          $("#results").prepend(card);
          card.size = items.filter(
            (v) => v.reading_id === item.reading_id,
          ).length;
          track(card, item.photo_id);
        });
        remember();
      } catch (err) {
        for (const f of batch) f.error = err.message;
      }
    }
    if (!files.length) $("#results").scrollIntoView();
  });
  form.inert = false;
  preview();
};
async function track(card, id, measurement) {
  card.size = card.size || 1;
  card.errors = card.success = 0;
  card.updateRevision = null;
  jobs.set(id, card);
  const path = "/photos/" + id;
  const el = (s) => card.querySelector(s);
  try {
    let data;
    while (!leaving) {
      card.innerHTML = `<div class="loading">${data?.processing ? "Идёт распознавание" : "Ожидание в очереди"} · Фото № ${id}</div>`;
      await new Promise((resolve) => setTimeout(resolve, 600));
      if (leaving) return;
      data = await api(path);
      if (data.status !== "queued") break;
      if (data.progress) {
        card.size = data.progress.total;
        card.success = data.progress.ready;
        card.errors = data.progress.failed;
        progress();
      }
    }
    if (leaving) return;
    const frames = data.ocr?.frames || [];
    card.size = frames.length || 1;
    card.success = frames.length
      ? frames.filter((f) => f.status === "ready").length
      : Number(data.status === "ready");
    card.errors = card.size - card.success;
    progress();
    if (data.status === "confirmed") {
      card.innerHTML = '<span class="ok">Показание подтверждено</span>';
      jobs.delete(id);
      remember();
      return;
    }
    const m = await api("/meters/" + data.meter_id);
    let previous;
    const taken = measurement || data.taken_at;
    let selected = data.ocr?.photo_id || id;
    const dial = ["dial", "mixed"].includes(m.mechanism);
    const read = data.status === "ready";
    card.innerHTML = `<div class="row"><h2>${esc(label(m))}</h2><span class="pill ${read ? "ok" : "danger"}">${read ? "Распознавание завершено" : "Ошибка распознавания"}</span></div>
   <div class="fields"><div>
    <div class="frame"><img draggable="false" alt="Исходная фотография" src="/api/v1/photos/${selected}/content">
    <div class="rect" hidden>${["nw", "ne", "sw", "se"].map((c) => `<b data-corner="${c}"></b>`).join("")}</div></div>
    <p class="muted">Обведите цифры на фото. Перетащите рамку или её углы для уточнения.</p>
    <div class="row"><button class="clear">Сбросить рамку</button><button class="retry">${icon("scan-line")}Повторить OCR</button></div>
   </div><form class="stack">
    <div>Строка OCR · <b class="raw">${esc(data.raw_text)}</b><br>Распознано · ${esc(data.candidate)} ${m.unit}</div>
    ${read ? `<div>Уверенность · ${Math.round(Number(data.confidence) * 100)} %<small>Оценка модели, не гарантия точности</small></div>` : ""}
    <div class="warning">${read && Number(data.confidence) < 0.8 ? "Низкая уверенность. Проверьте цифры. " : ""}${esc(data.ocr?.message || data.ocr?.warnings?.join(". ") || "")}</div>
    <label>Дата измерения<input class="measured" type="datetime-local" step="1" required value="${local(new Date(taken))}"></label>
    <div class="previous"></div>
    <label>Итоговое значение, ${m.unit}<input name="value" required inputmode="decimal" value="${esc(data.candidate ?? "")}" placeholder="Введите вручную"></label>
    <div class="delta"></div>
    <label class="checked"><input type="checkbox" class="review">Проверено для пакетного подтверждения</label>
    <button class="primary confirm">${icon("check")}Подтвердить показание</button>
   </form></div><div role="alert" class="error" hidden></div>`;
    const error = el(".error"),
      field = el("[name=value]"),
      measured = el(".measured");
    function delta() {
      el(".delta").textContent = "";
      if (!field.value) return;
      try {
        const value = amount(field, m);
        if (!previous) return;
        const diff =
          BigInt(
            value.includes(".")
              ? value.replace(".", "").padEnd(value.indexOf(".") + m.scale, "0")
              : value + "0".repeat(m.scale),
          ) - BigInt(previous.value.replace(".", ""));
        const s = String(diff).padStart(m.scale + 1, "0");
        el(".delta").textContent =
          diff < 0
            ? "Показание меньше предыдущего"
            : "Ожидаемый расход · " +
              (m.scale ? s.slice(0, -m.scale) + "," + s.slice(-m.scale) : s) +
              " " +
              m.unit;
      } catch (e) {
        el(".delta").textContent = e.message;
      }
    }
    let sequence = 0;
    async function updatePrevious() {
      const request = ++sequence;
      previous = null;
      delta();
      el(".previous").textContent = "";
      if (!measured.value) return;
      try {
        const result = await api(
          "/meters/" +
            m.id +
            "/readings?direction=desc&limit=1&to=" +
            encodeURIComponent(iso(measured.value)),
        );
        if (request !== sequence || !card.contains(measured)) return;
        previous = result.items[0];
        el(".previous").textContent =
          "Предыдущее · " +
          (previous
            ? previous.value + " " + m.unit + " · " + date(previous.taken_at)
            : "нет");
        delta();
      } catch (e) {
        if (request === sequence) show(e, error);
      }
    }
    measured.onchange = updatePrevious;
    updatePrevious();
    if (dial)
      el(".muted").textContent =
        "Для новой калибровки обведите шкалу. Повтор OCR использует сохранённую схему целого кадра.";
    el(".review").onchange = progress;
    el("form").oninput = (e) => {
      if (!e.target.matches(".review")) el(".review").checked = false;
      progress();
    };
    field.oninput = delta;
    delta();
    await el("img").decode();
    let getBox = region(el(".frame"), dial ? undefined : data.ocr?.box);
    function bump(rev) {
      for (const sibling of jobs.values())
        if (sibling !== card) sibling.updateRevision?.(m.id, m.revision, rev);
      m.revision = rev;
    }
    function setup() {
      el("details")?.remove();
      if (dial) calibration(card, m, selected, () => getBox(), bump);
    }
    setup();
    if (frames.length > 1) {
      const chosen = document.createElement("small");
      chosen.textContent =
        "Предложение OCR по фото № " +
        selected +
        ". Выберите снимок для просмотра или повтора.";
      el(".frame").parentElement.append(chosen);
      for (const f of frames) {
        const b = document.createElement("button");
        b.innerHTML = `<img class="shot" loading="lazy" src="/api/v1/photos/${f.photo_id}/content" alt="">Фото ${f.photo_id} · ${f.status === "ready" ? esc(f.value) + " · " + Math.round(+f.confidence * 100) + "% · " + esc(f.warnings.join(". ")) : esc(f.message)}`;
        b.onclick = async () => {
          selected = f.photo_id;
          el(".frame img").src = "/api/v1/photos/" + selected + "/content";
          await el(".frame img").decode();
          el(".rect").hidden = true;
          getBox = region(el(".frame"), dial ? undefined : f.box);
          setup();
        };
        el(".frame").parentElement.append(b);
      }
    }
    el(".clear").onclick = () => {
      el(".rect").hidden = true;
      getBox = region(el(".frame"));
    };
    el(".retry").onclick = async (e) => {
      card.inert = true;
      await busy(
        e.currentTarget,
        async () => {
          const img = el(".frame img");
          const result = await api(
            "/photos/" + selected + "/retry",
            "POST",
            dial
              ? {
                  x: 0,
                  y: 0,
                  width: img.naturalWidth,
                  height: img.naturalHeight,
                }
              : getBox(),
          );

          jobs.delete(id);
          track(
            card,
            result.photo_id,
            measured.value ? iso(measured.value) : undefined,
          );
          remember();
        },
        error,
      );
      card.inert = false;
    };
    el("form").onsubmit = async (e) => {
      e.preventDefault();
      await card.approve();
    };
    card.approve = async () => {
      card.inert = true;
      await busy(
        el(".confirm"),
        async () => {
          const saved = await api("/meters/" + m.id + "/readings", "POST", {
            photo_id: id,
            revision: m.revision,
            taken_at: iso(measured.value),
            value: amount(field, m),
          });
          jobs.delete(id);
          remember();
          card.innerHTML = `<div class="row"><b class="ok">Показание подтверждено · ${saved.value} ${m.unit}</b><a href="/meters/${m.id}/history">История прибора ${icon("arrow-right")}</a></div>`;
          for (const sibling of jobs.values())
            if (sibling !== card && sibling.updateRevision)
              sibling.updateRevision(m.id, m.revision, saved.revision);
        },
        error,
      );
      card.inert = false;
      progress();
    };
    card.updateRevision = (mid, old, revision) => {
      if (mid !== m.id || old !== m.revision) return;
      m.revision = revision;
      updatePrevious();
    };
  } catch (e) {
    card.innerHTML = `<div class="error">${esc(e.message)}</div><button>Повторить запрос</button>`;
    el("button").onclick = () => track(card, id);
  }
}
async function init() {
  meters = await all("/meters?status=active&owner_id=" + state.user);
  for (const m of meters) $("#meter").add(new Option(label(m), m.id));
  if (!meters.length)
    $("#hint").textContent = "Нет активных приборов для съёмки.";
  for (const id of new Set(
    new URLSearchParams(location.search).getAll("photo").slice(0, 8),
  )) {
    if (!/^\d+$/.test(id)) continue;
    const card = document.createElement("article");
    card.className = "card stack";
    $("#results").append(card);
    track(card, id);
  }
}
init().catch((e) => show(e));
