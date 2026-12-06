(function () {
  "use strict";
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem("fin-theme");
    if (saved === "light" || saved === "dark") root.setAttribute("data-theme", saved);
    else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) root.setAttribute("data-theme", "light");
  } catch (e) {}

  var form = document.getElementById("login-form");
  var email = document.getElementById("email");
  var password = document.getElementById("password");
  var error = document.getElementById("login-error");
  var submit = document.getElementById("login-submit");
  var passwordToggle = document.getElementById("password-toggle");
  if (passwordToggle && password) {
    passwordToggle.addEventListener("click", function (event) {
      event.preventDefault();
      var show = password.type === "password";
      password.type = show ? "text" : "password";
      passwordToggle.textContent = show ? "Скрыть" : "Показать";
      passwordToggle.setAttribute("aria-label", show ? "Скрыть пароль" : "Показать пароль");
      passwordToggle.setAttribute("aria-pressed", show ? "true" : "false");
      password.focus();
    });
  }
  try {
    if (new URLSearchParams(window.location.search).get("invited") === "1") {
      var note = document.querySelector(".login-note");
      if (note) note.textContent = "Доступ создан. Войдите с новым паролем.";
    }
  } catch (e) {}

  function showError(text) {
    error.textContent = text || "Не удалось войти";
    error.classList.add("show");
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    error.classList.remove("show");
    submit.disabled = true;
    submit.textContent = "Проверяем…";
    try {
      var response = await fetch("/api/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.value.trim(), password: password.value })
      });
      var data = null;
      try { data = await response.json(); } catch (e) {}
      if (!response.ok) {
        showError((data && data.detail) || "Неверный email или пароль");
        password.value = "";
        password.focus();
        return;
      }
      window.location.href = "/";
    } catch (e) {
      showError("Сервер недоступен. Проверьте соединение.");
    } finally {
      submit.disabled = false;
      submit.textContent = "Войти";
    }
  });
})();
