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
      error,
      src: error ? "" : URL.createObjectURL(file),
      stamp: stamp.value,
    });
  }
  preview();
}
function preview() {
  $("#previews").innerHTML = files
    .map(
      (f) => `<div class="preview">
 ${f.src ? `<img src="${f.src}" alt="Предпросмотр">` : ""}
 <label>${esc(f.file.name)}<span class="error">${esc(f.error)}</span>
 <input aria-label="Дата снимка" type="datetime-local" required step="1" value="${esc(f.stamp)}"></label>
 <button type="button" aria-label="Убрать фото">${icon("trash-2")}</button></div>`,
    )
    .join("");
  document.querySelectorAll(".preview").forEach((el, i) => {
    el.querySelector("input").onchange = (e) => {
      files[i].stamp = e.target.value;
    };
    el.querySelector("button").onclick = () => {
      URL.revokeObjectURL(files[i].src);
      files.splice(i, 1);
      preview();
    };
  });
  $("#send").disabled = !files.length || files.some((f) => f.error);
}
function remember() {
  const q = new URLSearchParams();
  for (const id of jobs.keys()) q.append("photo", id);
  history.replaceState(null, "", "/capture" + (q.size ? "?" + q : ""));
}
$("#upload").onsubmit = async (e) => {
  e.preventDefault();
  const form = e.target,
    m = meters.find((m) => m.id === $("#meter").value);
  const data = new FormData();
  for (const f of files) {
    data.append("files", f.file);
    data.append("taken_at", iso(f.stamp));
  }
  form.inert = true;
  await busy($("#send"), async () => {
    const { items } = await api("/meters/" + m.id + "/photos", "POST", data);
    files = files.filter((f, i) => {
      const item = items[i];
      if (item.error) {
        f.error = item.error.message;
        return true;
      }
      URL.revokeObjectURL(f.src);
      const card = document.createElement("article");
      card.className = "card stack";
      $("#results").prepend(card);
      track(card, item.photo_id);
      return false;
    });
    remember();
    if (!files.length) $("#results").scrollIntoView();
  });
  form.inert = false;
  preview();
};
async function track(card, id, measurement) {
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
    }
    if (leaving) return;
    if (data.status === "confirmed") {
      card.innerHTML = '<span class="ok">Показание подтверждено</span>';
      jobs.delete(id);
      remember();
      return;
    }
    const m = await api("/meters/" + data.meter_id);
    let previous;
    const taken = measurement || data.taken_at;
    const read = data.status === "ready";
    card.innerHTML = `<div class="row"><h2>${esc(label(m))}</h2><span class="pill ${read ? "ok" : "danger"}">${read ? "Распознавание завершено" : "Ошибка распознавания"}</span></div>
   <div class="fields"><div>
    <div class="frame"><img draggable="false" alt="Исходная фотография" src="/api/v1${path}/content">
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
    field.oninput = delta;
    delta();
    await el("img").decode();
    let getBox = region(el(".frame"), data.ocr?.box);
    el(".clear").onclick = () => {
      el(".rect").hidden = true;
      getBox = region(el(".frame"));
    };
    el(".retry").onclick = async (e) => {
      card.inert = true;
      await busy(
        e.currentTarget,
        async () => {
          const result = await api(path + "/retry", "POST", getBox());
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
      card.inert = true;
      await busy(
        e.submitter,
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
