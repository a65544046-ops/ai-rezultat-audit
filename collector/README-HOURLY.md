# Ежечасное обновление

На Mac установлен LaunchAgent:

- label: `com.finresultat.hourly`
- интервал: 3600 секунд
- запуск при загрузке: да
- runtime: `~/Library/Application Support/FinResultat/runtime/Дашборд`
- данные: `~/Library/Application Support/FinResultat/data`
- лог: `~/Library/Logs/FinResultat/hourly.log`
- ошибки: `~/Library/Logs/FinResultat/launchd.err.log`

Проверить:

```bash
launchctl print "gui/$(id -u)/com.finresultat.hourly" | head -20
tail -30 "$HOME/Library/Logs/FinResultat/hourly.log"
```

Запустить вручную:

```bash
launchctl kickstart -k "gui/$(id -u)/com.finresultat.hourly"
```

Остановить:

```bash
launchctl bootout "gui/$(id -u)/com.finresultat.hourly"
```

Условия: Mac включён, Chrome запущен с `--remote-debugging-port=9224`,
сессия Контура активна. Собираются ОСВ и банк; остальные разделы — отдельно.
