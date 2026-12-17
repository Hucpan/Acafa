# AltExFlood — система обнаружения протечек (70 этажей)

| Папка | Что внутри |
|---|---|
| `pc_monitor/` | программа диспетчерской AltExFlood (подробно — `pc_monitor/README.md`) |
| `firmware/node/` | прошивка узла этажа (Pico, MicroPython) |
| `firmware/bridge/` | мост USB ↔ RS-485 для стола (Pico №2) |
| `docs/` | схема пайки |
| `CLAUDE.md` | контекст проекта: архитектура, распиновка, протокол |

## Работа с двух компьютеров (дом / работа)

Один раз на новом компьютере (нужны Git, Python 3.11+, GitHub CLI):

```powershell
gh auth login
gh repo clone Hucpan/AltExFlood
cd AltExFlood\pc_monitor
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt pytest ruff pyinstaller mpremote
```

Каждый раз:

- **Начал работать** — сначала забрать последние изменения: `git pull`
- **Закончил** — отправить свои: `git add -A`, `git commit -m "что сделал"`, `git push`

Не в репозитории (остаются на каждом компьютере свои): `.venv`, собранные установщики (`dist`, `build`),
журналы `logs`, пароли и токены (`secrets.dat`).

## Установщик

GitHub собирает его сам (вкладка **Actions**, «Установщик AltExFlood»):

- после каждого `git push` — готовый `AltExFlood-Setup-*.exe` лежит в Actions → последний запуск → Artifacts;
- новая версия для объектов: поднять `APP_VERSION` в `pc_monitor/leak_monitor/app_paths.py`, push, затем
  `git tag v1.2.0` и `git push origin v1.2.0` — установщик появится в **Releases**,
  а программы с `github_repo = "Hucpan/AltExFlood"` в `[updates]` увидят обновление.

Собрать на своём компьютере по-прежнему можно: `pc_monitor\packaging\build.bat` (нужен Inno Setup 6).
