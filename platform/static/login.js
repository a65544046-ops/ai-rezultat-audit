(function () {
  "use strict";
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem("fin-theme-studio2");
    if (saved === "light" || saved === "dark") root.setAttribute("data-theme", saved);
  } catch (e) {}

  var form = document.getElementById("login-form");
  var email = document.getElementById("email");
  var password = document.getElementById("password");
  var error = document.getElementById("login-error");
  var submit = document.getElementById("login-submit");
  var savePassword = document.getElementById("save-password");
  var canStore = window.isSecureContext && typeof window.PasswordCredential === "function" &&
    navigator.credentials && typeof navigator.credentials.store === "function";
  if (savePassword && !canStore) {
    var help = document.getElementById("save-help");
    savePassword.closest("label").style.display = "none";
    help.textContent = "Чтобы сохранить пароль, выберите «Сохранить» в предложении браузера после входа. На iPhone используйте автозаполнение из приложения «Пароли».";
  }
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
    if (submit.disabled) return;
    if (password.type === "text") passwordToggle.click();
    var login = { email: email.value.trim(), password: password.value };
    var trust = document.getElementById("trusted-device");
    login.trusted_device = Boolean(trust && trust.checked);
    if (trust) trust.disabled = true;
    var remember = savePassword && savePassword.checked;
    [email, password].forEach(function (field) { field.readOnly = true; });
    if (savePassword) savePassword.disabled = true;
    error.classList.remove("show");
    submit.disabled = true;
    submit.textContent = "Проверяем…";
    try {
      var response = await fetch("/api/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(login)
      });
      var data = null;
      try { data = await response.json(); } catch (e) {}
      if (!response.ok || response.redirected || !data || !data.user) {
        showError((data && data.detail) || "Неверный email или пароль");
        password.value = "";
        password.focus();
        return;
      }
      // Safari and other browsers without PasswordCredential use native form detection.
      if (remember && canStore && !data.user.must_change) {
        try {
          await navigator.credentials.store(new window.PasswordCredential({
            id: login.email, password: login.password
          }));
        } catch (ignored) {
          // Declining a browser prompt must not block a successful sign-in.
        }
      }
      window.location.href = "/";
    } catch (e) {
      showError("Сервер недоступен. Проверьте соединение.");
    } finally {
      email.readOnly = password.readOnly = false;
      if (trust) trust.disabled = false;
      if (savePassword) savePassword.disabled = false;
      submit.disabled = false;
      submit.textContent = "Войти";
    }
  });
})();
