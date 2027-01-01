export const $ = (s) => document.querySelector(s),
  state = document.body.dataset;
export const icon = (id) =>
  `<svg aria-hidden="true" class="icon"><use href="/static/vendor/icons.svg#${id}"></use></svg>`;
export const esc = (s) =>
  String(s ?? "—").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
export const date = (s) =>
  new Date(s).toLocaleString("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  });
export const local = (d) =>
  new Date(+d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
export const iso = (s) => new Date(s).toISOString().replace(/\.\d{3}Z$/, "Z");
export const show = (error, target = $("#notice")) => {
  target.textContent = error?.message || error || "";
  target.hidden = !error;
  if (error) target.scrollIntoView({ block: "nearest" });
};
export async function api(path, method = "GET", body, blob = false) {
  const headers = {};
  if (method !== "GET")
    headers["X-CSRF-Token"] =
      document.cookie.match(/(?:^|; )mv_csrf=([^;]+)/)?.[1] || "";
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch("/api/v1" + path, {
      method,
      headers,
      body,
      signal: AbortSignal.timeout(90000),
    });
  } catch {
    throw Error(
      "Нет связи с сервером. Проверьте подключение и повторите попытку.",
    );
  }
  if (response.status === 204) return;
  if (response.ok && blob) return response.blob();
  const result = await response.json().catch(() => {
    throw Error("Не удалось получить ответ сервера");
  });
  if (!response.ok) {
    if (state.user && ["unauthorized", "blocked", "csrf"].includes(result.code))
      location.replace("/login?expired=1");
    throw Error(
      result.message +
        (result.code === "stale" ? " Перезагрузите страницу." : ""),
    );
  }
  return result;
}
export async function all(path) {
  const items = [];
  let cursor = "0";
  do {
    const result = await api(
      path + (path.includes("?") ? "&" : "?") + "limit=100&cursor=" + cursor,
    );
    items.push(...result.items);
    cursor = result.next_cursor;
  } while (cursor);
  return items;
}
export async function busy(button, fn, target) {
  show(null, target);
  button.disabled = true;
  button.classList.add("loading");
  try {
    await fn();
  } catch (error) {
    show(error, target);
  } finally {
    button.disabled = false;
    button.classList.remove("loading");
  }
}
export const label = (m) => m.name + " · № " + m.serial;
export function amount(input, m) {
  const value = input.value.trim().replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(value))
    throw Error("Введите неотрицательное число");
  const [a, b = ""] = value.split(".");
  if (a.length > m.integer_digits || b.length > m.scale)
    throw Error(
      `Допустимо до ${m.integer_digits} цифр до запятой и ${m.scale} после`,
    );
  return value;
}
const auth = $("#auth");
if (auth) {
  if (location.search.includes("expired"))
    show("Сессия завершена. Войдите снова.", $(".error"));
  $("#show").onclick = (e) => {
    const hidden = auth.password.type === "password";
    auth.password.type = hidden ? "text" : "password";
    e.currentTarget.ariaLabel = hidden ? "Скрыть пароль" : "Показать пароль";
    e.currentTarget.innerHTML = icon(hidden ? "eye-off" : "eye");
  };
  auth.onsubmit = (e) => {
    e.preventDefault();
    busy(
      e.submitter,
      async () => {
        const data = Object.fromEntries(new FormData(auth));
        if (!/^[\p{L}\p{N}_.-]+$/u.test(data.login))
          throw Error(
            "В логине разрешены буквы, цифры, точка, дефис и подчёркивание",
          );
        if (!data.invite) delete data.invite;
        if (state.page === "register") await api("/users", "POST", data);
        delete data.invite;
        await api("/sessions", "POST", data);
        location.replace("/");
      },
      $(".error"),
    );
  };
} else {
  const toggle = () => {
    $("#shade").hidden = !$("#shade").hidden;
    $("aside").classList.toggle("open", !$("#shade").hidden);
    $("#menu").ariaExpanded = String(!$("#shade").hidden);
  };
  $("#menu").onclick = $("#shade").onclick = toggle;
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#shade").hidden) toggle();
  });
  for (const button of document.querySelectorAll("#exit,#logout"))
    button.onclick = () =>
      busy(button, async () => {
        await api("/sessions/current", "DELETE");
        location.replace("/login");
      });
  window.addEventListener("pageshow", (e) => {
    if (e.persisted) location.reload();
  });
}
export const activity = state.user && state.page!=="admin"
  ? api("/activity")
      .then((a) => {
        $("#unread").textContent = a.unread || "";
        return a;
      })
      .catch((error) => {
        show(error);
        return null;
      })
  : null;
