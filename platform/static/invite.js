(function () {
  "use strict";
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem("fin-theme");
    if (saved === "light" || saved === "dark") root.setAttribute("data-theme", saved);
    else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) root.setAttribute("data-theme", "light");
  } catch (e) {}

  var token = (location.hash || "").replace(/^#/, "");
  var form = document.getElementById("invite-form");
  var email = document.getElementById("invite-email");
  var name = document.getElementById("invite-name");
  var password = document.getElementById("invite-password");
  var password2 = document.getElementById("invite-password2");
  var error = document.getElementById("invite-error");
  var note = document.getElementById("invite-note");
  var submit = document.getElementById("invite-submit");

  function showError(text) {
    error.textContent = text || "Не удалось активировать приглашение";
    error.classList.add("show");
  }
  function disable(text) {
    submit.disabled = true;
    form.querySelectorAll("input").forEach(function (i) { i.disabled = true; });
    note.textContent = text;
  }

  fetch("/api/invite/info", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: token })
  })
    .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
    .then(function (res) {
      if (!res.ok) {
        disable("Приглашение недействительно или истекло. Попросите администратора новую ссылку.");
        showError((res.data && res.data.detail) || "Ссылка недействительна");
        return;
      }
      var inv = res.data.invite || {};
      email.value = inv.email || "";
      name.value = inv.name || "";
      name.focus();
    })
    .catch(function () {
      disable("Нет связи с сервером. Обновите страницу позже.");
      showError("Сервер недоступен");
    });

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    error.classList.remove("show");
    if (!name.value.trim()) { showError("Напишите имя"); name.focus(); return; }
    if (password.value.length < 10) { showError("Пароль должен быть не короче 10 символов"); password.focus(); return; }
    if (password.value !== password2.value) { showError("Пароли не совпадают"); password2.focus(); return; }
    submit.disabled = true;
    submit.textContent = "Создаём…";
    fetch("/api/invite/accept", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: token, name: name.value.trim(), password: password.value })
    }).then(function (r) {
      return r.json().then(function (d) { return { ok: r.ok, data: d }; });
    }).then(function (res) {
      if (!res.ok) {
        showError((res.data && res.data.detail) || "Не удалось создать доступ");
        submit.disabled = false;
        submit.textContent = "Создать доступ";
        return;
      }
      window.location.href = "/login?invited=1";
    }).catch(function () {
      showError("Сервер недоступен. Попробуйте ещё раз.");
      submit.disabled = false;
      submit.textContent = "Создать доступ";
    });
  });
})();
