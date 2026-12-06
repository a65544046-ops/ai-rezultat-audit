#!/usr/bin/env bash
# Настройка доступа к Yandex Search API для проекта «AI результат».
#
# Что делает:
#   1. при необходимости проводит авторизацию yc (одна ссылка + вставка токена);
#   2. создаёт сервисный аккаунт dsh-search и выдаёт ему роль search-api.webSearch.user;
#   3. выпускает API-ключ и кладёт его в ~/.config/yandex-search/credentials.json (права 600);
#   4. сразу проверяет поиск на живом запросе.
#
# Секрет нигде не печатается и не уходит в переписку.
#
# Запуск:  bash tools/setup_yandex_cloud.sh

set -euo pipefail

YC="$HOME/yandex-cloud/bin/yc"
SA_NAME="dsh-search"
ROLE="search-api.webSearch.user"
CRED_DIR="$HOME/.config/yandex-search"
CRED="$CRED_DIR/credentials.json"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()  { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn(){ printf '  \033[33m!\033[0m %s\n' "$*"; }

if [[ ! -x "$YC" ]]; then
  echo "Не найден yc в $YC — сначала установите Yandex Cloud CLI." >&2
  exit 1
fi

# --- 1. Авторизация -----------------------------------------------------------
if ! "$YC" config get folder-id >/dev/null 2>&1; then
  say "Шаг 1. Авторизация в Yandex Cloud"
  echo "Сейчас откроется страница Яндекса. Нажмите «Разрешить» и вставьте токен в терминал."
  "$YC" init
else
  ok "yc уже настроен"
fi

FOLDER_ID="$("$YC" config get folder-id)"
[[ -n "$FOLDER_ID" ]] || { echo "Не удалось определить folder-id. Запустите 'yc init' вручную." >&2; exit 1; }
ok "каталог: $FOLDER_ID"

# --- 2. Сервисный аккаунт -----------------------------------------------------
say "Шаг 2. Сервисный аккаунт $SA_NAME"
SA_ID="$("$YC" iam service-account get --name "$SA_NAME" --format json 2>/dev/null \
          | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' 2>/dev/null || true)"

if [[ -n "$SA_ID" ]]; then
  ok "уже существует: $SA_ID"
else
  SA_ID="$("$YC" iam service-account create --name "$SA_NAME" --format json \
            | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
  ok "создан: $SA_ID"
fi

# --- 3. Роль ------------------------------------------------------------------
say "Шаг 3. Роль $ROLE на каталог"
if "$YC" resource-manager folder add-access-binding "$FOLDER_ID" \
      --role "$ROLE" --service-account-id "$SA_ID" 2>/dev/null; then
  ok "роль выдана"
else
  warn "роль уже была выдана (или выдаётся через группу) — продолжаю"
fi

# --- 4. API-ключ --------------------------------------------------------------
say "Шаг 4. API-ключ"
mkdir -p "$CRED_DIR"; chmod 700 "$CRED_DIR"
SECRET="$("$YC" iam api-key create --service-account-id "$SA_ID" --format json \
          | python3 -c 'import json,sys; print(json.load(sys.stdin)["secret"])')"

printf '{"api_key":"%s","folder_id":"%s"}\n' "$SECRET" > "$CRED"
chmod 600 "$CRED"
ok "ключ сохранён в $CRED (права 600, вне iCloud)"

# --- 5. Проверка --------------------------------------------------------------
say "Шаг 5. Проверка поиска"
cd "$PROJECT_DIR"
if python3 tools/yandex_search.py "изменения НДС 2026" --limit 3; then
  say "Готово. Поиск по рунету работает."
else
  warn "Поиск не сработал. Частые причины:"
  echo "     • в облаке не активирован платёжный аккаунт (Search API платный);"
  echo "     • роль выдаётся с задержкой до пары минут — повторите позже;"
  echo "     • изменился формат запроса — пришлите вывод с флагом --json."
fi
