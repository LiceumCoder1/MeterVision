import { api, busy, show } from "./common.js";

export function calibration(card, m, id, getBox, changed) {
  const mixed = m.mechanism === "mixed",
    count = mixed ? m.scale : m.digits;
  const image = card.querySelector(".frame img");
  const root = document.createElement("details");
  root.open = !card.querySelector(".raw").textContent.match(/[0-9]/);
  root.innerHTML = `<summary>Калибровка шкал</summary>
 <div class="stack"><p>Снимайте строго спереди в одинаковом положении. Обводите каждую шкалу по внешнему краю в порядке от старшей к младшей, с осью в центре.</p>
 ${mixed ? '<button class="roller">Запомнить рамку окна целых цифр</button>' : ""}
 <label>Угол нуля от верхней точки по часовой стрелке, °<input type="number" step="any" min="0" max="359.99" value="0" required></label>
 <label>Направление увеличения<select><option>По часовой стрелке</option><option>Против часовой стрелки</option></select></label>
 <label>Делений<input class="ticks" type="number" min="2" max="10" value="10" required></label>
 <p class="hint"></p><div class="row"><button class="add">Добавить рамку</button><button class="undo">Отменить последнюю</button></div>
 <button class="save">Сохранить калибровку и повторить OCR</button><small role="alert"></small></div>`;
  card.querySelector(".frame").parentElement.append(root);
  const el = (s) => root.querySelector(s),
    layout = {
      width: image.naturalWidth,
      height: image.naturalHeight,
      faces: [],
      roller: null,
    };
  const refresh = () => {
    const frame = image.parentElement;
    frame.querySelectorAll(".saved-box").forEach((box) => box.remove());
    function mark(b, label) {
      const box = document.createElement("span");
      box.className = "saved-box";
      box.textContent = label;
      Object.assign(box.style, {
        left: (b.x / layout.width) * 100 + "%",
        top: (b.y / layout.height) * 100 + "%",
        width: (b.width / layout.width) * 100 + "%",
        height: (b.height / layout.height) * 100 + "%",
      });
      frame.append(box);
    }
    layout.faces.forEach((face, i) =>
      mark(face, i + 1 + (face.clockwise ? " ↻" : " ↺")),
    );
    if (layout.roller) mark(layout.roller, "Окно");
    const n = layout.faces.length;
    el(".hint").textContent =
      (layout.roller ? "Окно задано. " : "") +
      "Шкал " +
      n +
      " из " +
      count +
      (n < count ? " · Следующая × " + multiplier() : "");
    el(".add").disabled = n >= count;
    el(".save").disabled = n !== count || (mixed && !layout.roller);
  };
  const multiplier = () => {
    const p = count - layout.faces.length - 1 - m.scale;
    return p < 0 ? "0." + "0".repeat(-p - 1) + "1" : "1" + "0".repeat(p);
  };
  if (mixed)
    el(".roller").onclick = () => {
      try {
        layout.roller = getBox();
        card.querySelector(".clear").click();
        refresh();
      } catch (e) {
        show(e, el("small"));
      }
    };
  el(".add").onclick = () => {
    try {
      for (const input of root.querySelectorAll("input"))
        if (!input.reportValidity()) return;
      layout.faces.push({
        ...getBox(),
        zero_deg: +el("input").value,
        divisions: +el(".ticks").value,
        clockwise: !el("select").selectedIndex,
        multiplier: multiplier(),
      });
      card.querySelector(".clear").click();
      refresh();
    } catch (e) {
      show(e, el("small"));
    }
  };
  el(".undo").onclick = () => {
    layout.faces.pop();
    refresh();
  };
  el(".save").onclick = (e) =>
    busy(
      e.currentTarget,
      async () => {
        const saved = await api("/meters/" + m.id + "/calibration", "PUT", {
          photo_id: id,
          revision: m.revision,
          layout,
        });
        changed(saved.revision);
        card.querySelector(".retry").click();
      },
      el("small"),
    );
  refresh();
}
