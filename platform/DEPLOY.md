# Постоянный доступ и автозапуск

Сейчас приложение запускается вручную (`run.command`) и работает, пока
жив процесс и Mac не спит. Для сотрудников это нормально на время пилота,
но для постоянного доступа нужен один из вариантов ниже.

## Вариант A. Только офисная сеть (самый простой)

- Mac с приложением включён, `run.command` запущен.
- Сотрудники открывают `http://<IP-Мака>:8000/`.
- IP может меняться; надёжнее закрепить его в роутере или использовать
  `http://<hostname>.local:8000/` (mDNS; работает на macOS/iOS, на Windows
  может потребоваться Bonjour).
- PWA-установка на iPhone/Android требует HTTPS; в LAN по HTTP браузер
  поставит только ярлык-закладку. Для полноценной установки — вариант B.

## Вариант B. Постоянная HTTPS-ссылка (рекомендуется)

Нужен домен (например, `finance.example.ru`) и аккаунт Cloudflare.

1. Установите `cloudflared`.
2. Создайте именованный туннель:

   ```bash
   cloudflared tunnel login
   cloudflared tunnel create finresultat
   cloudflared tunnel route dns finresultat finance.example.ru
   ```

3. Конфиг `~/.cloudflared/config.yml`:

   ```yaml
   tunnel: <UUID-туннеля>
   credentials-file: /Users/<user>/.cloudflared/<UUID>.json
   ingress:
     - hostname: finance.example.ru
       service: http://127.0.0.1:8000
     - service: http_status:404
   ```

4. Запуск как сервис:

   ```bash
   sudo cloudflared service install
   ```

5. В `app/.env`:

   ```env
   COOKIE_SECURE=1
   TRUST_PROXY=1
   ENABLE_HSTS=1
   TRUSTED_HOSTS=finance.example.ru
   PUBLIC_BASE_URL=https://finance.example.ru
   ```

   Перезапустите приложение. Теперь вход и PWA работают по HTTPS.

Альтернатива без Cloudflare — VPS с Caddy/Nginx и Let's Encrypt, но
приложение должно быть на том же сервере, а сбор данных из Контура —
на машине с живой сессией. Для 152-ФЗ финансовые/персональные данные
лучше держать на российском хостинге.

## Автозапуск на macOS (launchd)

Файл `~/Library/LaunchAgents/com.finresultat.app.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.finresultat.app</string>
  <key>ProgramArguments</key>
  <array>
    <string><HOME>/Library/Application Support/FinResultat/venv/bin/python</string>
    <string>-m</string><string>uvicorn</string>
    <string>app.main:app</string>
    <string>--host</string><string>0.0.0.0</string>
    <string>--port</string><string>8000</string>
  </array>
  <key>WorkingDirectory</key>
  <string><PROJECT_DIR>/ /Дашборд</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key>
  <string><PROJECT_DIR>/ /Дашборд/app/data/server.log</string>
  <key>StandardErrorPath</key>
  <string><PROJECT_DIR>/ /Дашборд/app/data/server.log</string>
</dict>
</plist>
```

Загрузить:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.finresultat.app.plist
```

Проверить: `launchctl print gui/$(id -u)/com.finresultat.app`.
Остановить/удалить: `launchctl bootout gui/$(id -u)/com.finresultat.app`.

Перед этим создайте окружение один раз через `run.command` или:

```bash
/usr/bin/python3 -m venv "$HOME/Library/Application Support/FinResultat/venv"
"$HOME/Library/Application Support/FinResultat/venv/bin/pip" install -r requirements.txt
```

## Резервные копии

Минимум раз в день:

```bash
sqlite3 app/data/app.db ".backup 'backup/app-$(date +%F).db'"
cp -R data/live "backup/live-$(date +%F)"
```

Хранить копии вне iCloud, с ограниченным доступом. Проверять
восстановление на тестовой копии.

## Мобильное приложение

- **PWA** уже работает: HTTPS → «На экран «Домой»» на iPhone, «Установить
  приложение» на Android. Иконка, полноэкранный режим, офлайн-оболочка.
- **App Store / Google Play** — отдельная нативная обёртка (Capacitor или
  WebView) + аккаунты разработчика + ревью. Для внутреннего использования
  PWA достаточно и дешевле.

## Что ещё нужно для «идеала»

1. Именованный туннель/домен вместо временного quick tunnel.
2. `COOKIE_SECURE=1`, HTTPS, HSTS на прокси.
3. 2FA для владельца (TOTP) и журнал входов.
4. Автосинхронизация ОСВ/банка/актов каждые 15 минут (launchd/cron).
5. Коннекторы: анализ 60/62, акты из Диадока, Экстерн, НДС+, ВТБ.
6. Резервные копии и мониторинг.
