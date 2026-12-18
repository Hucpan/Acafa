"""Язык интерфейса: иврит (справа налево), английский и русский (слева направо).

Тексты в коде пишутся на иврите — это и ключ словаря, и сам перевод на иврит.
Шаблоны с подстановками: t("קומה {floor}", floor=5) → «Этаж 5» в русском интерфейсе.

* t()   — перевод для журнала, CSV, уведомлений, заголовков окон (без служебных меток);
* tr()  — то же для надписей в окне: в иврите обёрнуто метками RLM, чтобы Tk ставил «!», «:» и скобки
  на свои места;
* msg() — «ленивый» текст события: переводится, когда его показывают. Поэтому после смены языка
  журнал на экране перестраивается на новом языке;
* label() — данные из config.toml (названия датчиков, каналов): заготовки переводятся, свои — как есть.

Язык меняется на ходу (кнопка в шапке) и хранится в ui_settings.json вместе с темой.
"""

from __future__ import annotations

import json
import logging
import re
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

LANGUAGES = {"he": "עברית", "en": "English", "ru": "Русский"}
DEFAULT_LANGUAGE = "he"
RTL_LANGUAGES = frozenset({"he"})
RLM = "‏"  # метка направления справа налево
SETTINGS_FILE = "ui_settings.json"

_current = DEFAULT_LANGUAGE

# иврит → (английский, русский)
TRANSLATIONS: dict[str, tuple[str, str]] = {
    # ---------- главное окно ----------
    "AltExFlood — מערכת ניטור ובקרת נזילות מים": (
        "AltExFlood — Water Leak Monitoring System",
        "AltExFlood — Система мониторинга протечек воды",
    ),
    " (סימולציה)": (" (simulation)", " (симуляция)"),
    "מערכת ניטור ובקרת נזילות מים": ("Water Leak Monitoring System", "Мониторинг протечек воды"),
    "נזילת מים": ("Water leak", "Протечка воды"),
    "אין תקשורת": ("No connection", "Нет связи"),
    "ממתין": ("Waiting", "Ожидание"),
    "אין בקר בקומה": ("No controller on floor", "Нет контроллера"),
    "נזילה פעילה!": ("Active leak!", "Протечка!"),
    "לא מחובר": ("Not connected", "Не подключён"),
    "ממתין לנתונים": ("Waiting for data", "Ожидание данных"),
    "תקין": ("OK", "Норма"),
    "לחיצה על קומה — התוכנית שלה  ·  לחיצה כפולה על אירוע ביומן — מעבר לקומה": (
        "Click a floor to see its plan  ·  Double-click a log event to jump to its floor",
        "Клик по этажу — его план  ·  Двойной клик по событию в журнале — переход к этажу",
    ),
    "סימולציה: לחיצה על חיישן — מים/יבש  ·  לחיצה ימנית על קומה — ניתוק בקר": (
        "Simulation: click a sensor — wet/dry  ·  Right-click a floor — disconnect its controller",
        "Симуляция: клик по датчику — вода/сухо  ·  Правый клик по этажу — отключить контроллер",
    ),
    "מצב בהיר": ("Light mode", "Светлая тема"),
    "מצב כהה": ("Dark mode", "Тёмная тема"),
    "⚙ הגדרות": ("⚙ Settings", "⚙ Настройки"),
    "סימולציה": ("Simulation", "Симуляция"),
    "התקבל — השתק אזעקה": ("Acknowledge — silence", "Принято — выключить звук"),
    "רשימת קומות ({floors} קומות)": ("Floors ({floors})", "Этажи ({floors})"),
    "יומן אירועים אחרונים": ("Recent events", "Последние события"),
    "התורן אישר אזעקות: {count}": ("Operator acknowledged alarms: {count}", "Дежурный принял тревоги: {count}"),
    "נזילה": ("Leak", "Протечка"),
    "תקלת תקשורת": ("Communication fault", "Сбой связи"),
    "ממתין לבקרים": ("Waiting for controllers", "Ожидание контроллеров"),
    "מצב מערכת: {text}": ("System: {text}", "Система: {text}"),
    "חיישנים פעילים: {active} / {total}": (
        "Active sensors: {active} / {total}",
        "Активные датчики: {active} / {total}",
    ),
    "● התראות פעילות: {count}": ("● Active alarms: {count}", "● Активные тревоги: {count}"),
    "התראות פעילות: 0": ("Active alarms: 0", "Активные тревоги: 0"),
    "לא בשימוש": ("Not in use", "Не используется"),
    "קומות {first}–{last}": ("Floors {first}–{last}", "Этажи {first}–{last}"),
    "נזילה: {count}": ("Leak: {count}", "Протечка: {count}"),
    "אין תקשורת: {count}": ("Offline: {count}", "Нет связи: {count}"),
    "{port} · מתחבר…": ("{port} · connecting…", "{port} · подключение…"),
    "{port} · מחובר": ("{port} · connected", "{port} · подключён"),
    "{port} · תקלה": ("{port} · fault", "{port} · ошибка"),
    "קומה {floor}": ("Floor {floor}", "Этаж {floor}"),
    "תוכנית קומה {floor}": ("Floor {floor} plan", "План этажа {floor}"),
    "ערוץ {bus}": ("Channel {bus}", "Канал {bus}"),
    "תשובה אחרונה {time}": ("Last reply {time}", "Последний ответ {time}"),
    "שגיאה: {error} ×{count}": ("Error: {error} ×{count}", "Ошибка: {error} ×{count}"),
    "תוכנית הקומה לא נמצאה": ("Floor plan not found", "План этажа не найден"),
    "בקומה זו אין בקר": ("No controller on this floor", "На этом этаже нет контроллера"),
    "אין תקשורת עם הבקר — מוצגים הנתונים האחרונים": (
        "No connection with the controller — showing the last data",
        "Нет связи с контроллером — показаны последние данные",
    ),
    "חיישן {number}": ("Sensor {number}", "Датчик {number}"),
    "סטטוס גלאים בקומה {floor}": ("Sensors on floor {floor}", "Датчики этажа {floor}"),
    "גלאי 0{number} · ": ("Sensor 0{number} · ", "Датчик 0{number} · "),
    "לא מותקן": ("Not installed", "Не установлен"),
    "מחובר": ("Connected", "Подключён"),
    "בקר קומה:": ("Floor controller:", "Контроллер этажа:"),
    "דופק {value}": ("Heartbeat {value}", "Пульс {value}"),
    "גרסה {value}": ("Version {value}", "Версия {value}"),
    "ההגדרות נשמרו.": ("Settings saved.", "Настройки сохранены."),
    "להפעיל מחדש את התוכנה עכשיו כדי שייכנסו לתוקף?": (
        "Restart the program now to apply them?",
        "Перезапустить программу сейчас, чтобы они вступили в силу?",
    ),
    "יציאה": ("Exit", "Выход"),
    "לעצור את ניטור הנזילות?": ("Stop leak monitoring?", "Остановить мониторинг протечек?"),
    "לאחר היציאה הבניין אינו מנוטר.": (
        "After exit the building is not monitored.",
        "После выхода здание не контролируется.",
    ),
    # ---------- окно тревоги ----------
    "מערכת גילוי נזילות": ("Leak detection system", "Система обнаружения протечек"),
    "התראה פעילה": ("Active alarm", "Активная тревога"),
    "ועוד אזעקה אחת": ("1 more alarm", "ещё 1 тревога"),
    "ועוד {extra} אזעקות": ("{extra} more alarms", "ещё тревог: {extra}"),
    "קומה": ("Floor", "Этаж"),
    "גלאי:": ("Sensor:", "Датчик:"),
    "בקר:": ("Controller:", "Контроллер:"),
    "לא עונה — בדוק כבל ומתח": ("Not responding — check cable and power", "Не отвечает — проверьте кабель и питание"),
    "אישור והשתקה": ("Acknowledge", "Принять"),
    "פתיחה במפה": ("Show on map", "На карте"),
    # ---------- события ----------
    "חיישן {number} ({label})": ("Sensor {number} ({label})", "Датчик {number} ({label})"),
    "קומה {floor}: התקשורת חזרה": ("Floor {floor}: connection restored", "Этаж {floor}: связь восстановлена"),
    "קומה {floor}: הבקר מחובר, גרסה {firmware}": (
        "Floor {floor}: controller connected, version {firmware}",
        "Этаж {floor}: контроллер подключён, версия {firmware}",
    ),
    "קומה {floor}: הבקר הופעל מחדש": ("Floor {floor}: controller restarted", "Этаж {floor}: контроллер перезапустился"),
    "קומה {floor}, {sensor}: נזילת מים!": (
        "Floor {floor}, {sensor}: water leak!",
        "Этаж {floor}, {sensor}: протечка воды!",
    ),
    "קומה {floor}, {sensor}: התייבש": ("Floor {floor}, {sensor}: dried", "Этаж {floor}, {sensor}: высох"),
    "קומה {floor}, {sensor}: החיישן נותק בזמן נזילה": (
        "Floor {floor}, {sensor}: sensor disconnected during a leak",
        "Этаж {floor}, {sensor}: датчик отключён во время протечки",
    ),
    "קומה {floor}, {sensor}: נותק": ("Floor {floor}, {sensor}: disconnected", "Этаж {floor}, {sensor}: отключён"),
    "קומה {floor}, {sensor}: חובר": ("Floor {floor}, {sensor}: connected", "Этаж {floor}, {sensor}: подключён"),
    "קומה {floor}: אין תקשורת ({count} פעמים ברצף: {reason})": (
        "Floor {floor}: no connection ({count} times in a row: {reason})",
        "Этаж {floor}: нет связи (попыток подряд: {count}; {reason})",
    ),
    # ---------- связь ----------
    "פורט COM לא זמין": ("COM port unavailable", "COM-порт недоступен"),
    "החיבור לפורט אבד: {error}": ("Port connection lost: {error}", "Связь с портом потеряна: {error}"),
    "החיבור לפורט COM אבד": ("COM port connection lost", "Связь с COM-портом потеряна"),
    "לא ניתן לפתוח את {port}: {error}": ("Cannot open {port}: {error}", "Не удаётся открыть {port}: {error}"),
    "קומה {floor}: מחובר": ("Floor {floor}: connected", "Этаж {floor}: на связи"),
    "פורט {port} פתוח": ("Port {port} open", "Порт {port} открыт"),
    "ערוץ {bus}: חסרה כתובת IP של בקר RISCO": (
        "Channel {bus}: RISCO panel IP address is missing",
        "Канал {bus}: не указан IP-адрес панели RISCO",
    ),
    "ערוץ {bus}, קומה {floor}: צריך 1–{count} אזורים": (
        "Channel {bus}, floor {floor}: 1–{count} zones needed",
        "Канал {bus}, этаж {floor}: нужно 1–{count} зон",
    ),
    "ערוץ {bus}: אזור {zone} לא קיים": (
        "Channel {bus}: zone {zone} does not exist",
        "Канал {bus}: зоны {zone} не существует",
    ),
    "ערוץ {bus}: אזור {zone} מופיע פעמיים": (
        "Channel {bus}: zone {zone} appears twice",
        "Канал {bus}: зона {zone} указана дважды",
    ),
    "ערוץ {bus}: אין אף קומה בטבלת האזורים של RISCO": (
        "Channel {bus}: the RISCO zone table has no floors",
        "Канал {bus}: в таблице зон RISCO нет ни одного этажа",
    ),
    "ערוץ {bus}: לקומות {floors} אין אזורים של RISCO": (
        "Channel {bus}: floors {floors} have no RISCO zones",
        "Канал {bus}: у этажей {floors} нет зон RISCO",
    ),
    "לא הוזן קוד גישה לבקר {host}": (
        "No access code entered for panel {host}",
        "Не введён код доступа к панели {host}",
    ),
    "אין קוד גישה לבקר RISCO": ("No access code for the RISCO panel", "Нет кода доступа к панели RISCO"),
    "הבקר {host} לא קיבל את קוד הגישה — הקריאה הופסקה": (
        "Panel {host} rejected the access code — reading stopped",
        "Панель {host} не приняла код — чтение остановлено",
    ),
    "קוד הגישה לבקר RISCO לא התקבל": (
        "The RISCO panel rejected the access code",
        "Панель RISCO не приняла код доступа",
    ),
    "אין חיבור לבקר {host} ({error})": (
        "No connection to panel {host} ({error})",
        "Нет связи с панелью {host} ({error})",
    ),
    "אין חיבור לבקר RISCO": ("No connection to the RISCO panel", "Нет связи с панелью RISCO"),
    "החיבור לבקר {host} אבד ({error})": (
        "Connection to panel {host} lost ({error})",
        "Связь с панелью {host} потеряна ({error})",
    ),
    "החיבור לבקר RISCO אבד": ("Connection to the RISCO panel lost", "Связь с панелью RISCO потеряна"),
    "מחובר לבקר {host} (קריאה בלבד)": (
        "Connected to panel {host} (read only)",
        "Подключено к панели {host} (только чтение)",
    ),
    "פונקציה לא חוקית": ("illegal function", "недопустимая функция"),
    "כתובת נתונים לא חוקית": ("illegal data address", "недопустимый адрес данных"),
    "ערך לא חוקי": ("illegal value", "недопустимое значение"),
    "תקלת התקן": ("device failure", "сбой устройства"),
    "לא ידוע": ("unknown", "неизвестно"),
    "חריגת Modbus {code}: {name}": ("Modbus exception {code}: {name}", "Исключение Modbus {code}: {name}"),
    "צפויים {expected} בתים, התקבלו {got}": (
        "expected {expected} bytes, got {got}",
        "ожидалось байт: {expected}, получено: {got}",
    ),
    "ענתה כתובת {got} במקום {address}": (
        "address {got} replied instead of {address}",
        "ответил адрес {got} вместо {address}",
    ),
    "שגיאת CRC בתשובת חריגה": ("CRC error in exception reply", "ошибка CRC в ответе-исключении"),
    "קוד פונקציה {got} במקום {function}": (
        "function code {got} instead of {function}",
        "код функции {got} вместо {function}",
    ),
    "שגיאת CRC": ("CRC error", "ошибка CRC"),
    "אין תשובה": ("no reply", "нет ответа"),
    "התשובה נקטעה": ("reply cut off", "ответ оборвался"),
    # ---------- уведомления, журнал, запуск ----------
    "🚨 AltExFlood — אזעקה": ("🚨 AltExFlood — Alarm", "🚨 AltExFlood — Тревога"),
    "AltExFlood — עדכון": ("AltExFlood — Update", "AltExFlood — Обновление"),
    "ועוד {hidden} אירועים — ראו ביומן התוכנה": (
        "and {hidden} more events — see the program log",
        "и ещё событий: {hidden} — см. журнал программы",
    ),
    "לא הוגדרו שרת SMTP או נמענים": ("SMTP server or recipients not set", "Не заданы SMTP-сервер или получатели"),
    "אין חיבור: {reason}": ("No connection: {reason}", "Нет подключения: {reason}"),
    "לא הוגדרו טוקן של הבוט או Chat ID": ("Bot token or Chat ID not set", "Не заданы токен бота или Chat ID"),
    "זמן": ("Time", "Время"),
    "סוג": ("Type", "Тип"),
    "חיישן": ("Sensor", "Датчик"),
    "תיאור": ("Description", "Описание"),
    "התוכנה כבר פועלת במחשב זה.": (
        "The program is already running on this computer.",
        "Программа уже запущена на этом компьютере.",
    ),
    "{app} — שגיאה בהגדרות": ("{app} — settings error", "{app} — ошибка в настройках"),
    "שמירת סיסמאות נתמכת רק ב-Windows": (
        "Password storage is supported only on Windows",
        "Хранение паролей поддерживается только в Windows",
    ),
    # ---------- ошибки config.toml ----------
    "טווח קומות שגוי: {text}": ("Invalid floor range: {text}", "Неверный диапазон этажей: {text}"),
    "לא ניתן להשתמש בקומה {floor} ככתובת Modbus (1–247)": (
        "Floor {floor} cannot be used as a Modbus address (1–247)",
        "Этаж {floor} нельзя использовать как адрес Modbus (1–247)",
    ),
    "קומות חוזרות: {items}": ("Repeated floors: {items}", "Этажи повторяются: {items}"),
    "ערוץ {bus}: הקומות {floors} מחוץ לטווח שלו": (
        "Channel {bus}: floors {floors} are outside its range",
        "Канал {bus}: этажи {floors} не входят в его диапазон",
    ),
    "אין אף ערוץ בהגדרות": ("No channels in the settings", "В настройках нет ни одного канала"),
    "טווחי הערוצים חופפים: קומה לא יכולה להיות בשני ערוצים": (
        "Channel ranges overlap: a floor cannot be on two channels",
        "Диапазоны каналов пересекаются: этаж не может быть на двух каналах",
    ),
    "מספרי ערוצים חוזרים": ("Channel numbers repeat", "Номера каналов повторяются"),
    "הצפנת דואר: {value} (צריך {options})": (
        "Email encryption: {value} (must be {options})",
        "Шифрование почты: {value} (нужно {options})",
    ),
    # ---------- окно настроек ----------
    "הגדרות": ("Settings", "Настройки"),
    "קוד גישה להגדרות:": ("Settings access code:", "Код доступа к настройкам:"),
    "קוד שגוי.": ("Wrong code.", "Неверный код."),
    "נשמר ✓ (השאר ריק כדי לא לשנות)": (
        "Saved ✓ (leave empty to keep)",
        "Сохранено ✓ (оставьте пустым, чтобы не менять)",
    ),
    "כללי": ("General", "Общие"),
    "התראות לטלפון ולמייל": ("Phone & email alerts", "Уведомления на телефон и почту"),
    "חיישנים": ("Sensors", "Датчики"),
    "ערוצים וקומות": ("Channels & floors", "Каналы и этажи"),
    "שמירה": ("Save", "Сохранить"),
    "ביטול": ("Cancel", "Отмена"),
    "השינויים ייכנסו לתוקף לאחר הפעלה מחדש של התוכנה": (
        "Changes take effect after the program restarts",
        "Изменения вступят в силу после перезапуска программы",
    ),
    "ערוצי RS-485 (מתאמי USB)": ("RS-485 channels (USB adapters)", "Каналы RS-485 (USB-адаптеры)"),
    "לכל ערוץ: הפורט של המתאם, טווח הקומות שלו והקומות שבהן כבר מותקן בקר.": (
        "For each channel: the adapter port, its floor range and the floors that already have a controller.",
        "Для каждого канала: порт адаптера, его диапазон этажей и этажи, где уже стоит контроллер.",
    ),
    "כותבים כך: 1-23, 25, 27-30. התוכנה שואלת רק קומות עם בקר מותקן.": (
        "Write like this: 1-23, 25, 27-30. Only floors with an installed controller are polled.",
        "Пишите так: 1-23, 25, 27-30. Опрашиваются только этажи с установленным контроллером.",
    ),
    "שם הערוץ": ("Channel name", "Название"),
    "פורט COM": ("COM port", "COM-порт"),
    "טווח קומות": ("Floor range", "Диапазон этажей"),
    "קומות עם בקר": ("Floors with controller", "Этажи с контроллером"),
    "בדיקה": ("Test", "Проверка"),
    "רענון רשימת הפורטים": ("Refresh port list", "Обновить список портов"),
    "לא מוצא את המתאם? חבר אותו ולחץ רענון. מספר הפורט מופיע גם במנהל ההתקנים.": (
        "Adapter missing? Plug it in and refresh. The port number is also shown in Device Manager.",
        "Нет адаптера? Подключите его и обновите. Номер порта виден и в Диспетчере устройств.",
    ),
    "תקשורת": ("Communication", "Связь"),
    "מהירות (baud)": ("Speed (baud)", "Скорость (бод)"),
    "חייב להיות זהה לקושחה של הבקרים": (
        "must match the controller firmware",
        "должна совпадать с прошивкой контроллеров",
    ),
    "המתנה לתשובה (שניות)": ("Reply timeout (s)", "Ожидание ответа (с)"),
    "סבב שאילתה (שניות)": ("Poll cycle (s)", "Цикл опроса (с)"),
    "«אין תקשורת» אחרי": ("«No connection» after", "«Нет связи» после"),
    "תשובות חסרות ברצף": ("missed replies in a row", "пропусков подряд"),
    "לא נמצאו פורטי COM במחשב.": ("No COM ports found on this computer.", "На компьютере не найдено COM-портов."),
    "הפורט תפוס — ייתכן שהתוכנה עצמה כבר משתמשת בו (זה תקין).": (
        "The port is busy — the program itself may already be using it (that is fine).",
        "Порт занят — возможно, его уже использует сама программа (это нормально).",
    ),
    "{port}: הפורט קיים ופנוי.": ("{port}: the port exists and is free.", "{port}: порт есть и свободен."),
    "שמות הגלאים": ("Sensor names", "Названия датчиков"),
    "השמות מופיעים על תוכנית הקומה, בחלון האזעקה, ביומן ובהתראות.": (
        "Names appear on the floor plan, in the alarm window, the log and the alerts.",
        "Названия видны на плане этажа, в окне тревоги, в журнале и в уведомлениях.",
    ),
    "מספר הגלאי הוא מספר הכניסה בבקר הקומה.": (
        "The sensor number is the input number on the floor controller.",
        "Номер датчика — это номер входа на контроллере этажа.",
    ),
    "גלאי {number}": ("Sensor {number}", "Датчик {number}"),
    "מה לשלוח": ("What to send", "Что отправлять"),
    "שם הבניין / האתר": ("Building / site name", "Название здания / объекта"),
    "יופיע בכותרת ההודעה": ("shown in the message title", "будет в заголовке сообщения"),
    "אין תקשורת עם בקר": ("No connection with a controller", "Нет связи с контроллером"),
    "חזרה למצב תקין (התייבש, התקשורת חזרה)": (
        "Back to normal (dried, connection restored)",
        "Возврат в норму (высохло, связь вернулась)",
    ),
    "התורן אישר אזעקה": ("Operator acknowledged an alarm", "Дежурный принял тревогу"),
    "Telegram — הודעה לטלפון": ("Telegram — phone message", "Telegram — сообщение на телефон"),
    "א. בטלגרם יוצרים בוט חדש דרך הבוט הרשמי BotFather": (
        "1. In Telegram, create a new bot via the official BotFather bot",
        "1. В Telegram создайте нового бота через официального бота BotFather",
    ),
    "ב. מעתיקים את הטוקן שהתקבל ומדביקים אותו כאן": (
        "2. Copy the token you received and paste it here",
        "2. Скопируйте полученный токен и вставьте его сюда",
    ),
    "ג. כל מי שצריך לקבל התראות שולח לבוט החדש הודעה כלשהי": (
        "3. Everyone who should get alerts sends any message to the new bot",
        "3. Каждый, кто должен получать уведомления, пишет новому боту любое сообщение",
    ),
    "ד. לוחצים על כפתור מציאת הצ'אטים, ואחר כך על «שמירה»": (
        "4. Press «Find Chat ID», then «Save»",
        "4. Нажмите «Найти Chat ID», затем «Сохранить»",
    ),
    "שליחה לטלגרם פעילה": ("Telegram sending on", "Отправка в Telegram включена"),
    "טוקן הבוט": ("Bot token", "Токен бота"),
    "כמה מספרים — מפרידים בפסיק": ("several — separate with commas", "несколько — через запятую"),
    "מצא Chat ID": ("Find Chat ID", "Найти Chat ID"),
    "שלח הודעת בדיקה": ("Send test message", "Отправить тест"),
    "דואר אלקטרוני (SMTP)": ("Email (SMTP)", "Электронная почта (SMTP)"),
    "בחשבון ג'ימייל משתמשים ב«סיסמת אפליקציה», לא בסיסמה הרגילה": (
        "For Gmail use an «app password», not the regular password",
        "Для Gmail нужен «пароль приложения», а не обычный пароль",
    ),
    "שליחת מייל פעילה": ("Email sending on", "Отправка почты включена"),
    "שרת SMTP": ("SMTP server", "SMTP-сервер"),
    "לדוגמה smtp.gmail.com": ("e.g. smtp.gmail.com", "например smtp.gmail.com"),
    "פורט": ("Port", "Порт"),
    "הצפנה": ("Encryption", "Шифрование"),
    "שם משתמש": ("Username", "Логин"),
    "סיסמה": ("Password", "Пароль"),
    "כתובת השולח": ("Sender address", "Адрес отправителя"),
    "ריק = שם המשתמש": ("empty = username", "пусто = логин"),
    "נמענים (בפסיק)": ("Recipients (commas)", "Получатели (через запятую)"),
    "שלח מייל בדיקה": ("Send test email", "Отправить тестовое письмо"),
    "פורט SMTP חייב להיות מספר.": ("SMTP port must be a number.", "Порт SMTP должен быть числом."),
    "AltExFlood — הודעת בדיקה": ("AltExFlood — test message", "AltExFlood — тестовое сообщение"),
    "זוהי הודעת בדיקה ממערכת ניטור הנזילות AltExFlood.": (
        "This is a test message from the AltExFlood leak monitoring system.",
        "Это тестовое сообщение от системы мониторинга протечек AltExFlood.",
    ),
    "המייל נשלח בהצלחה.": ("The email was sent.", "Письмо отправлено."),
    "שליחה נכשלה: {error}": ("Sending failed: {error}", "Не отправлено: {error}"),
    "AltExFlood — מייל": ("AltExFlood — email", "AltExFlood — почта"),
    "AltExFlood — הודעת בדיקה ✅": ("AltExFlood — test message ✅", "AltExFlood — тестовое сообщение ✅"),
    "ההודעה נשלחה לטלגרם.": ("The message was sent to Telegram.", "Сообщение отправлено в Telegram."),
    "קודם הזינו את טוקן הבוט.": ("Enter the bot token first.", "Сначала введите токен бота."),
    "שגיאה: {error}": ("Error: {error}", "Ошибка: {error}"),
    "לא נמצאו צ'אטים. שלחו לבוט הודעה מהטלפון ונסו שוב.": (
        "No chats found. Send the bot a message from the phone and try again.",
        "Чаты не найдены. Напишите боту с телефона и попробуйте снова.",
    ),
    "נמצאו:": ("Found:", "Найдено:"),
    "צליל אזעקה": ("Alarm sound", "Звук тревоги"),
    "תדר (Hz)": ("Frequency (Hz)", "Частота (Гц)"),
    "אורך צפצוף (ms)": ("Beep length (ms)", "Длина сигнала (мс)"),
    "הפסקה (ms)": ("Pause (ms)", "Пауза (мс)"),
    "קוד גישה להגדרות": ("Settings access code", "Код доступа к настройкам"),
    "כדי שרק טכנאי יוכל לשנות הגדרות.": (
        "So that only a technician can change settings.",
        "Чтобы настройки мог менять только техник.",
    ),
    "השאירו ריק כדי לא לשנות את הקוד הקיים.": (
        "Leave empty to keep the current code.",
        "Оставьте пустым, чтобы не менять текущий код.",
    ),
    "קוד חדש": ("New code", "Новый код"),
    "שוב את הקוד": ("Repeat the code", "Повторите код"),
    "להסיר את קוד הגישה": ("Remove the access code", "Убрать код доступа"),
    "קבצים": ("Files", "Файлы"),
    "תיקיית הגדרות ויומנים": ("Settings and logs folder", "Папка настроек и журналов"),
    "פתח תיקייה": ("Open folder", "Открыть папку"),
    "הקודים אינם זהים": ("The codes do not match", "Коды не совпадают"),
    "לא נשמר: {error}": ("Not saved: {error}", "Не сохранено: {error}"),
    "שגיאה בשמירה: {error}": ("Save error: {error}", "Ошибка сохранения: {error}"),
    # ---------- заготовки названий из config.toml ----------
    "שירותי נשים": ("Women's restroom", "Женский туалет"),
    "שירותי גברים": ("Men's restroom", "Мужской туалет"),
    "לובי מעליות מערב": ("West elevator lobby", "Лифтовой холл, запад"),
    "לובי מעליות מזרח": ("East elevator lobby", "Лифтовой холл, восток"),
    "ערוץ 1": ("Channel 1", "Канал 1"),
    "ערוץ 2": ("Channel 2", "Канал 2"),
    "ערוץ 3": ("Channel 3", "Канал 3"),
    # обновления программы
    "שם מאגר לא תקין: {repo} (צריך בעלים/שם)": (
        "Invalid repository name: {repo} (expected owner/name)",
        "Неверное имя репозитория: {repo} (нужно владелец/имя)",
    ),
    "⬆ גרסה {version} זמינה": (
        "⬆ Version {version} available",
        "⬆ Доступна версия {version}",
    ),
    "עדכוני תוכנה": (
        "Software updates",
        "Обновления программы",
    ),
    "התוכנה בודקת אם יצאה גרסה חדשה, מורידה ומתקינה אותה דרך GitHub": (
        "The program checks GitHub for a new version, downloads and installs it.",
        "Программа проверяет на GitHub, вышла ли новая версия, скачивает и устанавливает её.",
    ),
    "ההגדרות והיומנים נשמרים. בזמן ההתקנה (כדקה) הבניין אינו מנוטר.": (
        "Settings and logs are kept. During installation (about a minute) the building is not monitored.",
        "Настройки и журналы сохраняются. Во время установки (около минуты) здание не контролируется.",
    ),
    "גרסה מותקנת": (
        "Installed version",
        "Установленная версия",
    ),
    "מאגר GitHub": (
        "GitHub repository",
        "Репозиторий GitHub",
    ),
    "בעלים/שם, למשל Hucpan/AltExFlood": (
        "owner/name, e.g. Hucpan/AltExFlood",
        "владелец/имя, например Hucpan/AltExFlood",
    ),
    "בדוק עדכונים": (
        "Check for updates",
        "Проверить обновления",
    ),
    "הורד והתקן": (
        "Download and install",
        "Скачать и установить",
    ),
    "לבדוק עדכונים בכל הפעלה של התוכנה": (
        "Check for updates every time the program starts",
        "Проверять обновления при каждом запуске программы",
    ),
    "הזינו את שם המאגר.": (
        "Enter the repository name.",
        "Введите имя репозитория.",
    ),
    "בודק…": (
        "Checking…",
        "Проверяю…",
    ),
    "מותקנת הגרסה האחרונה ✓": (
        "You have the latest version ✓",
        "Установлена последняя версия ✓",
    ),
    "זמינה גרסה חדשה: {version} ({size:.0f} MB)": (
        "New version available: {version} ({size:.0f} MB)",
        "Доступна новая версия: {version} ({size:.0f} МБ)",
    ),
    "להתקין את גרסה {version}?": (
        "Install version {version}?",
        "Установить версию {version}?",
    ),
    "התוכנה תיסגר, ההתקנה תימשך כדקה ואז התוכנה תיפתח מחדש.": (
        "The program will close, installation takes about a minute, then the program reopens.",
        "Программа закроется, установка займёт около минуты, затем программа откроется снова.",
    ),
    "בזמן הזה הבניין אינו מנוטר.": (
        "During this time the building is not monitored.",
        "В это время здание не контролируется.",
    ),
    "מוריד… {percent}%": (
        "Downloading… {percent}%",
        "Скачиваю… {percent}%",
    ),
    "מפעיל את ההתקנה…": (
        "Starting the installer…",
        "Запускаю установку…",
    ),
    "אין חיבור לאינטרנט או לשרת: {error}": (
        "No connection to the internet or the server: {error}",
        "Нет связи с интернетом или сервером: {error}",
    ),
    "עדכון אוטומטי פועל רק ב-Windows": (
        "Automatic update works only on Windows",
        "Автообновление работает только в Windows",
    ),
    "ההתקנה לא הופעלה (קוד {code}). אולי נלחץ «לא» בחלון ההרשאות.": (
        "The installer did not start (code {code}). Perhaps «No» was pressed in the permission window.",
        "Установка не запустилась (код {code}). Возможно, в окне разрешений нажали «Нет».",
    ),
    "לא נמצאה גרסה במאגר. בדקו את שם המאגר ושיש בו Release.": (
        "No version found. Check the repository name and that it has a Release.",
        "Версия не найдена. Проверьте имя репозитория и что в нём есть Release.",
    ),
    "בגרסה {version} אין קובץ התקנה AltExFlood-Setup": (
        "Version {version} has no AltExFlood-Setup installer",
        "В версии {version} нет установщика AltExFlood-Setup",
    ),
    "קישור הורדה לא מוכר": (
        "Unknown download link",
        "Незнакомая ссылка для скачивания",
    ),
    "הקובץ שהורד פגום (SHA-256 לא תואם). נסו שוב.": (
        "The downloaded file is damaged (SHA-256 mismatch). Try again.",
        "Скачанный файл повреждён (SHA-256 не совпадает). Попробуйте ещё раз.",
    ),
    "קובץ ההתקנה גדול מדי": (
        "The installer file is too large",
        "Файл установщика слишком большой",
    ),
    "שגיאת GitHub: {error}": (
        "GitHub error: {error}",
        "Ошибка GitHub: {error}",
    ),
    "תשובה לא תקינה מהשרת: {error}": (
        "Invalid response from the server: {error}",
        "Неверный ответ сервера: {error}",
    ),
    "לגרסה אין SHA-256 — לא בטוח להתקין אותה": (
        "The version has no SHA-256 — not safe to install",
        "У версии нет SHA-256 — устанавливать небезопасно",
    ),
    "לא נמצאו צ'אטים. הטוקן שייך לבוט {bot} — שלחו הודעה לבוט הזה ונסו שוב.": (
        "No chats found. The token belongs to the bot {bot} — send a message to that bot and try again.",
        "Чаты не найдены. Токен принадлежит боту {bot} — напишите именно этому боту и попробуйте снова.",
    ),
    # ---------- уведомления в Telegram и на почту ----------
    "קומה {floor}: אין תקשורת עם הבקר": (
        "Floor {floor}: no connection to the controller",
        "Этаж {floor}: нет связи с контроллером",
    ),
    "התראות פעילות במערכת: {count}": ("Active alarms in the system: {count}", "Активных тревог в системе: {count}"),
    "יש לבדוק במקום ולאשר את האזעקה בעמדת הבקרה.": (
        "Check on site and acknowledge the alarm at the control station.",
        "Проверьте на месте и подтвердите тревогу на пульте.",
    ),
    "כך תיראה התראה אמיתית (דוגמה):": (
        "This is how a real alarm will look (example):",
        "Так будет выглядеть настоящая тревога (пример):",
    ),
    # ---------- меню поля ввода ----------
    "הדבק": ("Paste", "Вставить"),
    "העתק": ("Copy", "Копировать"),
    "גזור": ("Cut", "Вырезать"),
    "בחר הכל": ("Select all", "Выделить всё"),
}

_COLUMN = {"en": 0, "ru": 1}


def set_language(code: str) -> None:
    global _current
    _current = code if code in LANGUAGES else DEFAULT_LANGUAGE


def language() -> str:
    return _current


def is_rtl() -> bool:
    return _current in RTL_LANGUAGES


def _plain(value: object, code: str) -> object:
    return value.render(code) if isinstance(value, Msg) else value


def translate(code: str, template: str, **params: object) -> str:
    """Перевод на заданный язык, не трогая язык окна (уведомления всегда на иврите)."""
    text = template
    if code in _COLUMN:
        text = TRANSLATIONS.get(template, (template, template))[_COLUMN[code]]
    if params:
        text = text.format(**{key: _plain(value, code) for key, value in params.items()})
    return text


def t(template: str, **params: object) -> str:
    """Перевод шаблона на текущий язык и подстановка значений."""
    return translate(_current, template, **params)


def ui(text: object) -> str:
    """Готовый текст для надписи в окне: в иврите — с метками RLM."""
    text = str(text)
    return f"{RLM}{text}{RLM}" if text and is_rtl() else text


def tr(template: str, **params: object) -> str:
    return ui(t(template, **params))


CHANNEL_NAME = re.compile(r"^ערוץ (\d+)$")


def label(text: str, code: str | None = None) -> str:
    """Название из config.toml: заготовка переводится, своё название остаётся как есть."""
    code = code or _current
    if not text:
        return text
    channel = CHANNEL_NAME.match(text)
    if channel and text not in TRANSLATIONS:
        return translate(code, "ערוץ {bus}", bus=channel.group(1))
    return translate(code, text)


@dataclass(frozen=True)
class Msg:
    """Текст, который переводится при показе (события, причины ошибок)."""

    template: str
    params: tuple[tuple[str, object], ...] = ()

    def __str__(self) -> str:
        return self.render(_current)

    def render(self, code: str) -> str:
        if not self.params:
            return label(self.template, code)
        return translate(code, self.template, **dict(self.params))


def msg(template: str, **params: object) -> Msg:
    return Msg(template, tuple(params.items()))


# ---------- раскладка ----------


def side_start() -> str:
    """Сторона, с которой начинается чтение: справа в иврите, слева в английском и русском."""
    return "right" if is_rtl() else "left"


def side_end() -> str:
    return "left" if is_rtl() else "right"


def anchor_start() -> str:
    return "e" if is_rtl() else "w"


def pad(start: int, end: int) -> tuple[int, int]:
    """Отступы (слева, справа) для отступов, заданных как «со стороны начала» и «со стороны конца»."""
    return (end, start) if is_rtl() else (start, end)


_FLIP_ANCHOR = {"e": "w", "w": "e", "ne": "nw", "nw": "ne", "se": "sw", "sw": "se"}


def mirror_canvas(canvas: tk.Canvas, width: float) -> None:
    """Отразить нарисованное на холсте слева направо (для английского и русского).

    Всё рисуется один раз «как для иврита», а здесь зеркалится: позиции, привязки текста и картинок.
    Сам текст и картинки не переворачиваются.
    """
    if is_rtl():
        return
    for item in canvas.find_all():
        kind = canvas.type(item)
        coords = canvas.coords(item)
        if kind in ("text", "image", "window"):
            canvas.coords(item, width - coords[0], coords[1])
            anchor = canvas.itemcget(item, "anchor")
            if anchor in _FLIP_ANCHOR:
                canvas.itemconfigure(item, anchor=_FLIP_ANCHOR[anchor])
        elif kind in ("oval", "rectangle", "arc"):
            x1, y1, x2, y2 = coords
            canvas.coords(item, width - x2, y1, width - x1, y2)
        else:
            canvas.coords(item, *[width - value if index % 2 == 0 else value for index, value in enumerate(coords)])


# ---------- хранение выбора ----------


def load_language(settings_path: Path) -> str:
    """Язык из ui_settings.json (его же пишет установщик при первой установке)."""
    try:
        code = json.loads(settings_path.read_text(encoding="utf-8")).get("language", DEFAULT_LANGUAGE)
    except (OSError, ValueError, AttributeError):
        code = DEFAULT_LANGUAGE
    set_language(code)
    return language()
