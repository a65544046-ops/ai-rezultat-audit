/**
 * Google Sheets: приём строк из бота «Результат».
 *
 * Установка:
 * 1. Таблица уже создана: «Учёт — Результат».
 * 2. Расширения → Apps Script → этот код.
 * 3. SECRET уже заменён на случайную строку.
 * 4. Развернуть → Новое развёртывание → тип «Веб-приложение»,
 *    «Запуск от имени: я», «Доступ: все».
 * 5. URL и секрет — в .env бота (SHEETS_WEBHOOK_URL, SHEETS_TOKEN).
 *
 * Код на ES5, чтобы работал и на старом движке Apps Script.
 */

var SECRET = 'замените-на-свой-секрет';

var HEADERS = [
  'ID', 'Создан', 'Поставщик', 'ИНН', 'Счёт №', 'Дата счёта', 'Сумма', 'НДС',
  'Проект', 'Статья', 'Статус', 'Решение', 'Когда', 'Комментарий'
];

function doPost(e) {
  try {
    var body = JSON.parse(e.postData.contents);
    if (body.secret !== SECRET) {
      return respond({ ok: false, error: 'secret' });
    }
    var name = body.sheet || 'Счета';
    var book = SpreadsheetApp.getActiveSpreadsheet();
    var sheet = book.getSheetByName(name);
    if (!sheet) {
      sheet = book.insertSheet(name);
    }
    if (sheet.getLastRow() === 0) {
      sheet.appendRow(HEADERS);
      sheet.getRange(1, 1, 1, HEADERS.length).setFontWeight('bold');
    }
    var row = body.row;
    var id = String(row[0]);
    var last = sheet.getLastRow();
    var updated = false;
    if (last > 1) {
      var ids = sheet.getRange(2, 1, last - 1, 1).getValues();
      for (var i = 0; i < ids.length; i++) {
        if (String(ids[i][0]) === id) {
          sheet.getRange(i + 2, 1, 1, row.length).setValues([row]);
          updated = true;
          break;
        }
      }
    }
    if (!updated) {
      sheet.appendRow(row);
    }
    return respond({ ok: true, updated: updated });
  } catch (error) {
    return respond({ ok: false, error: String(error) });
  }
}

function respond(data) {
  return ContentService
    .createTextOutput(JSON.stringify(data))
    .setMimeType(ContentService.MimeType.JSON);
}
