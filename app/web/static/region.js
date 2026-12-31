// Храним углы в пикселях ориентированного оригинала. Позиции CSS относительные.
const clamp = (v, max) => Math.min(max, Math.max(0, Math.round(v)));
export function region(frame, initial) {
  const img = frame.querySelector("img"),
    rect = frame.querySelector(".rect");
  const w = img.naturalWidth,
    h = img.naturalHeight;
  let box, drag;
  function paint(x, y, right, bottom) {
    box = [
      Math.min(x, right),
      Math.min(y, bottom),
      Math.abs(right - x),
      Math.abs(bottom - y),
    ];
    const [a, b, c, d] = box;
    rect.hidden = false;
    Object.assign(rect.style, {
      left: (a / w) * 100 + "%",
      top: (b / h) * 100 + "%",
      width: (c / w) * 100 + "%",
      height: (d / h) * 100 + "%",
    });
  }
  if (initial) {
    const [x, y, a, b] = initial;
    paint(x, y, x + a, y + b);
  }
  function point(e) {
    const r = img.getBoundingClientRect();
    return [
      clamp(((e.clientX - r.left) * w) / r.width, w),
      clamp(((e.clientY - r.top) * h) / r.height, h),
    ];
  }
  frame.onpointerdown = (e) => {
    if (!e.isPrimary || e.button !== 0) return;
    frame.setPointerCapture(e.pointerId);
    const [x, y] = point(e);
    drag = {
      x,
      y,
      old: box,
      mode: e.target.dataset.corner || (e.target === rect ? "move" : "new"),
    };
  };
  frame.onpointermove = (e) => {
    if (!drag || !frame.hasPointerCapture(e.pointerId)) return;
    const [x, y] = point(e);
    const { mode, old } = drag;
    if (mode === "new") return paint(drag.x, drag.y, x, y);
    const [a, b, c, d] = old;
    if (mode === "move") {
      const left = clamp(a + x - drag.x, w - c),
        top = clamp(b + y - drag.y, h - d);
      paint(left, top, left + c, top + d);
    } else
      paint(
        mode.includes("w") ? a + c : a,
        mode.includes("n") ? b + d : b,
        x,
        y,
      );
  };
  frame.onlostpointercapture = () => {
    drag = null;
  };
  return () => {
    if (!box || box[2] < 24 || box[3] < 10)
      throw Error("Выделите область не меньше 24 × 10 пикселей");
    const [x, y, width, height] = box;
    return { x, y, width, height };
  };
}
