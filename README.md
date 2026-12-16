<!-- Language: English first, Русский ниже -->
<a id="en"></a>

# Lenovo EC Patcher

**🇬🇧 English** · [🇷🇺 Русский](#ru)

Remove the **supervisor password (SVP)** from an embedded-controller (EC) dump of
Lenovo ThinkPad laptops. The tool finds the password record in the dump and erases it,
turning the dump into an "unlocked" one. Pure Python 3, no dependencies, drag-and-drop.

> 📖 **Illustrated step-by-step hardware guide → [open the unlock instructions »](https://rom1ko315.github.io/lenovo-ec-unlocker/docs/instructions.en.html)**
>
> ⬇️ **Download (zip, no install) → [latest release »](https://github.com/Rom1ko315/lenovo-ec-unlocker/releases/latest)**
>
> 🚧 **Work in progress** — the tool is actively developed and will be updated as more Lenovo ThinkPad models are tested on real hardware. Watch / Star the repo to follow updates.

---

## ⚠️ Disclaimer — read this

This tool is **only for lawful repair and servicing**: on **your own** device, or on
hardware you service **with the owner's consent** (a repair request).

- It requires **physical access** and a hardware programmer (reading/writing the EC chip
  via a SOIC clip or JTAG) — it does **not** work remotely.
- The **supervisor password is not disk encryption.** Removing the SVP does **not**
  decrypt user data and does **not** bypass the HDD/NVMe drive password.
- Do not use it on hardware of unknown origin.

You are responsible for how you use it. The authors are not liable for any damage
(see `LICENSE`, "AS IS"). Always make a **full backup** of the original dump before writing.

---

## 1. How to use it

### What you need

- **Python 3** (any modern version). Windows: install from [python.org](https://www.python.org/downloads/)
  and tick **"Add python.exe to PATH"**. Check with `py --version` (or `python --version`).
- A **hardware programmer that can access the EC** — either one that programs the EC
  **in-circuit via the keyboard connector** (JTAG), or one that reads/writes a
  **desoldered EC chip**. Known-working: **RT809H**, **SVOD4**, **SUCCESSOR** and similar.
  ⚠️ Simple SPI-clip programmers like **CH341A will NOT work** — they only handle the
  25-series SPI **BIOS** flash, not the EC's JTAG / internal memory where the password lives.
  The password is in the EC, not in the main BIOS flash (see
  [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for which chip, where, and how to dump it).

### Steps

1. Read the EC dump from the chip with your programmer and save it as a `.bin`.
   **Keep a copy of the original** — it is your rollback.
2. Run the tool:
   - **Drag-and-drop (Windows):** drop one or more `.bin` files onto `lenovo_ec_unlock.bat`.
   - **Console:** `py lenovo_ec_unlock.py dump1.bin dump2.bin`
   - No arguments → a file picker opens.
3. Next to each input you get **`<name>_Unlocked.bin`**. Flash that back into the EC.
   If no password is found, nothing is written and the report says "no changes".

`LENOVO_EC_NOGUI=1` disables pop-up windows (for scripts/CI).

> If the laptop shows **"bad SVP data"** after flashing: the password record is stored in
> several copies and the EC cross-checks them — all copies must be zeroed consistently.
> This tool does that automatically, including **un-compacted ("journaled") config stores**
> where the record is spread across the EC's append-log with mixed markers. An
> older/partial patch is the usual cause of the error.

## 2. Continue development with an AI agent (Claude, etc.)

The detector is signature-based and easy to extend to new models/chips. The intended
workflow is to hand the task to a coding agent (e.g. Claude Code):

1. Clone the repo and open it with your agent.
2. Point the agent at **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)** — it explains the record
   format, the "zero all copies" rule, per-chip password offsets, and how to extend
   `find_records()`.
3. Give the agent a **pair of dumps of one machine**: `locked` (password set) and
   `unlocked` (removed). Ask it to:
   - byte-diff them, group the changes into ranges, and isolate the password record(s);
   - check whether the current `find_records()` already catches them;
   - if not, generalize the detector (different `MARKER_GAP`, `HASH_LEN`, single vs.
     duplicated hash, marker shape);
   - **run the regression** (bring-your-own dump pair) so output stays byte-for-byte
     identical to your known-good `unlocked.bin`.
4. Review the diff, flash to real hardware, and confirm.

Keep real dumps **out of the repo** (they contain device-unique data). Share only offsets
and structure in issues/PRs.

## Supported EC

| EC | Status | Erase |
|----|--------|-------|
| **Nuvoton NPCE68A/B** (L14/L15 Gen 1/2 and compatible) | ✅ main, verified on hardware | zero (`00`) |
| **Microchip MEC1663** (T14/T14s/T490/T590…) | ⚠️ **experimental, NOT verified on hardware** | fill EEPROM with `FF` |
| Nuvoton NPCE288/388, MEC1503 (eSPI), ENE | ⬜ not implemented | — |

> **MEC1663:** the password is in the **internal EEPROM (~2 KB)**, not the main flash
> (192/288 KB). Feed the **EEPROM dump**. Erasing the EEPROM also wipes serial/MAC/UUID —
> **full backup is mandatory.**

## Password record format (Nuvoton)

```
[marker: 2-byte checksum of the hash]  ...(+0x0E)...  [hash 32 bytes][same hash 32 bytes]
```

- Marker ≠ `00`/`FF` → "password set". The two marker bytes are **two 8-bit checksums of
  the hash**: `marker[0] = sum(first 32-byte copy) & 0xFF`, `marker[1] = sum(second copy)`.
  They look like "2 identical bytes" only because the two hash copies are identical, so the
  sums match (`89 89`, `02 02`, `43 43`; `8B 8B` on ITE). When the copies diverge (journaled
  dumps) the two bytes differ, e.g. `77 00`. *(Verified on L14 G1/G2 + ITE hardware pairs —
  thanks to Maxpower3 on badcaps for the correction; see Credits.)*
- The hash is stored twice in a row, usually in several copies (2 full + some partial).
- Empty (`00`) and erased (`FF`) areas are left untouched.
- **All copies must be zeroed together** (the EC cross-checks them) — the count varies
  (dumps with 12 copies of one password have been seen), so never rely on a fixed number.
- Some units capture the EC config store **mid-journal** (un-compacted): the same hash is
  spread across an append-log in many copies with **mixed markers** (`77 77`, `77 00`,
  `00 00`) and its two 32-byte halves land separately. The tool detects leftover whole
  copies after the normal pass and runs a **second scrubbing pass** over the record cluster
  so no intact copy of the hash survives.

## Limits & false-positive guard

- Feed the **EC dump** (256/384 KB for Nuvoton), not a full 16/32 MB SPI image — the latter
  can trigger false signature hits in non-EC structures (ME/NVRAM/microcode). Cut out the
  EC region first.
- The tool refuses a file with too many **distinct** hashes (`MAX_DISTINCT_HASHES`, default 4)
  or an absurd total (`MAX_TOTAL_RECORDS`, 64). It counts distinct passwords, not copies of one.
- It also verifies the **marker checksum** (`marker == sum(hash)`): a real clean record always
  passes it. If no record passes and there are several distinct hashes, the file is rejected —
  this removes nearly all false hits on a full-BIOS image. (Journaled dumps carry one hash with
  a type-byte marker rather than a checksum, so they are still accepted.)
- A "Security CRC Bad" message on first boot clears after a BIOS "Load Defaults".

## Reference dumps / tests

Real dumps are **intentionally not included**: they contain device-unique identifiers
(serial/UUID/MAC) and may belong to other people's machines. Keep your own `locked + unlocked`
pair locally for regression (see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)). `.gitignore`
blocks `*.bin` from being committed by accident.

## Credits / sources

The EC password-removal method is community knowledge. Materials and people who helped:

- **Maxpower3** (badcaps.net) — corrected the record format: the 2-byte "marker" is a
  checksum of the hash (one 8-bit sum per 32-byte copy), not an arbitrary tag. This fixed
  the detector's false-positive handling. Also the author of the widely-used LPC-short
  bypass method in the same thread. Thread: "Lenovo Thinkpad EC Pwd Bypass" (badcaps.net,
  forum topic 3237235).
- **badcaps.net** forum — the "Lenovo Thinkpad EC Pwd Bypass" thread (per-chip offsets),
  the T490/T490s MEC1663 password threads ("Supervisor password on Lenovo T490 and T490s",
  t=76560; "mec 16xx dump with info block", t=82890), and a public HOWTO remover script for NPCE388.
- Open-source: `github.com/axon003/thinkpad-mec1663-jtag-esp32` (JTAG strap positions for NM-B901).
- Public service board→chip→wiring catalogs (SUCCESSOR / SVOD4 and others) and laptop-repair forums.

If you authored any of these and want to be credited by name (or removed), open an issue.

## License

Licensed under the [MIT License](LICENSE).

---
---

<a id="ru"></a>

# 🇷🇺 Русский

[🇬🇧 English](#en) · **🇷🇺 Русский**

Снятие **пароля супервизора (SVP)** из дампа embedded-контроллера (EC) ноутбуков
Lenovo ThinkPad. Скрипт находит в дампе запись пароля и стирает её, приводя дамп к
«разлоченному» виду. Чистый Python 3, без зависимостей, drag-and-drop.

> 📖 **Иллюстрированный пошаговый гайд по железу → [открыть инструкцию по снятию »](https://rom1ko315.github.io/lenovo-ec-unlocker/docs/instructions.ru.html)**
>
> ⬇️ **Скачать (zip, без установки) → [последний релиз »](https://github.com/Rom1ko315/lenovo-ec-unlocker/releases/latest)**
>
> 🚧 **В активной разработке** — инструмент дорабатывается и будет обновляться по мере тестирования новых моделей Lenovo ThinkPad на реальном железе. Следите за обновлениями (Watch / Star).

---

## ⚠️ Дисклеймер — прочитайте

Инструмент — **только для законного ремонта и обслуживания**: на **вашем собственном**
устройстве либо на технике, которую вы ремонтируете **с согласия владельца** (по заявке).

- Требуется **физический доступ** и аппаратный программатор (чтение/запись чипа EC
  через SOIC-клипсу или JTAG) — удалённо это не работает.
- Пароль **супервизора ≠ шифрование диска.** Снятие SVP **не расшифровывает**
  пользовательские данные и **не обходит** пароль жёсткого диска (HDD/NVMe).
- Не используйте на технике неизвестного происхождения.

Ответственность за использование несёт пользователь. Авторы не отвечают за ущерб
(см. `LICENSE`, «AS IS»). Всегда делайте **полный бэкап** оригинала до записи.

---

## 1. Как этим воспользоваться

### Что нужно

- **Python 3** (любой современный). Windows: поставьте с
  [python.org](https://www.python.org/downloads/), отметьте галочку
  **«Add python.exe to PATH»**. Проверка: `py --version` (или `python --version`).
- **Программатор, который умеет работать с EC** — либо шьющий EC **прямо на плате через
  разъём клавиатуры** (JTAG), либо шьющий **снятый (выпаянный) мульт**. Из рабочих:
  **RT809H**, **SVOD4**, **SUCCESSOR** и подобные. ⚠️ Простые SPI-клипсовые программаторы
  вроде **CH341A НЕ подойдут** — они шьют только SPI-флеш **BIOS** (серия 25), а не
  JTAG / внутреннюю память EC, где лежит пароль. Пароль хранится в EC, а не в основном
  BIOS-флеше (какой чип, где и как снимать дамп — в
  [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)).

### Шаги

1. Считайте дамп EC с чипа программатором, сохраните как `.bin`.
   **Сохраните копию оригинала** — это ваш откат.
2. Запустите инструмент:
   - **Drag-and-drop (Windows):** перетащите один или несколько `.bin` на `lenovo_ec_unlock.bat`.
   - **Консоль:** `py lenovo_ec_unlock.py dump1.bin dump2.bin`
   - Без аргументов откроется диалог выбора файла.
3. Рядом с каждым входным файлом появится **`<имя>_Unlocked.bin`** — его и шьёте обратно
   в EC. Если пароль не найден — файл не создаётся, в отчёте «БЕЗ ИЗМЕНЕНИЙ».

`LENOVO_EC_NOGUI=1` отключает всплывающие окна (для скриптов/автотестов).

> Если после прошивки ноут пишет **«bad SVP data»**: запись пароля хранится в нескольких
> копиях, и EC сверяет их между собой — обнулять нужно **все** копии согласованно. Этот
> скрипт делает так автоматически, в том числе для **несжатых («журнальных») хранилищ**,
> где запись размазана по append-логу EC с разными маркерами. Обычная причина ошибки —
> старый/частичный патч.

## 2. Как продолжить доработку под себя (с Клодом или другим ИИ-агентом)

Детектор работает по сигнатуре и легко расширяется под новые модели/чипы. Задумано
отдавать задачу кодовому агенту (например, Claude Code):

1. Склонируйте репозиторий и откройте его в агенте.
2. Укажите агенту **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)** — там формат записи,
   правило «обнулять все копии», смещения пароля по чипам и как расширять `find_records()`.
3. Дайте агенту **пару дампов одной машины**: `locked` (пароль стоит) и `unlocked` (снят).
   Попросите:
   - сделать побайтовый diff, сгруппировать изменения в диапазоны, выделить запись(и) пароля;
   - проверить, ловит ли их текущий `find_records()`;
   - если нет — обобщить детектор (другой `MARKER_GAP`, `HASH_LEN`, одиночный/дублированный
     хэш, форма маркера);
   - **прогнать регрессию** (на вашей паре дампов), чтобы вывод остался байт-в-байт равным
     вашему проверенному `unlocked.bin`.
4. Просмотрите diff, прошейте в железо, подтвердите.

Реальные дампы в репозиторий **не кладите** (в них идентификаторы устройства). В issue/PR —
только смещения и структуру.

## Поддерживаемые EC

| EC | Статус | Снятие |
|----|--------|--------|
| **Nuvoton NPCE68A/B** (L14/L15 Gen 1/2 и совместимые) | ✅ основной, проверен в железе | обнуление (`00`) |
| **Microchip MEC1663** (T14/T14s/T490/T590…) | ⚠️ **экспериментально, в железе НЕ проверено** | заливка EEPROM в `FF` |
| Nuvoton NPCE288/388, MEC1503 (eSPI), ENE | ⬜ не реализовано | — |

> **MEC1663:** пароль во **внутреннем EEPROM (~2 КБ)**, а не в основном флеше (192/288 КБ).
> На вход — **дамп EEPROM**. Стирание EEPROM затирает серийник/MAC/UUID — **бэкап обязателен.**

## Формат записи пароля (Nuvoton)

```
[маркер: 2-байтная контрольная сумма хэша]  ...(+0x0E)...  [хэш 32 байта][тот же хэш 32 байта]
```

- Маркер ≠ `00`/`FF` → «пароль установлен». Два байта маркера — это **две 8-битные
  контрольные суммы хэша**: `marker[0] = sum(первой копии 32 б) & 0xFF`, `marker[1] =
  sum(второй копии)`. «2 одинаковых байта» получаются только потому, что обе копии хэша
  идентичны, и суммы совпадают (`89 89`, `02 02`, `43 43`, на ITE `8B 8B`). Когда копии
  расходятся (журнальные дампы), байты разные — например `77 00`. *(Подтверждено на
  железо-парах L14 G1/G2 + ITE; спасибо Maxpower3 с badcaps за поправку — см. Credits.)*
- Хэш записан дважды подряд, обычно в нескольких копиях (2 полные + частичные).
- Пустые (`00`) и стёртые (`FF`) области не трогаются.
- **Обнулять все копии вместе** (EC их сверяет) — число копий непостоянно (встречались
  дампы с 12 копиями), поэтому нельзя закладываться на фиксированное количество.
- На части аппаратов хранилище EC снято **в середине журнала** (несжатое): тот же хэш
  размазан по append-логу во множестве копий с **разными маркерами** (`77 77`, `77 00`,
  `00 00`), а две его половины по 32 байта лежат раздельно. Скрипт замечает уцелевшие
  после штатного прохода копии и делает **второй проход** по кластеру записей, чтобы не
  осталось ни одной целой копии хэша.

## Границы и защита от ложных срабатываний

- Подавайте **EC-дамп** (256/384 КБ для Nuvoton), а не полный SPI 16/32 МБ — на нём
  возможны ложные совпадения вне EC (ME/NVRAM/microcode). Сначала вырежьте EC-регион.
- Скрипт отвергает файл с большим числом **разных** хэшей (`MAX_DISTINCT_HASHES`, по
  умолчанию 4) или абсурдным общим числом (`MAX_TOTAL_RECORDS`, 64). Считаются разные
  пароли, а не копии одного.
- Дополнительно проверяется **контрольная сумма маркера** (`marker == sum(хэша)`): настоящая
  чистая запись её всегда проходит. Если ни одна запись не прошла, а разных хэшей несколько —
  файл отвергается; это убирает почти все ложные совпадения на полном BIOS. (У журнальных
  дампов один хэш и маркер-тип-байт вместо чек-суммы, поэтому они принимаются.)
- «Security CRC Bad» на первом старте уходит после сброса BIOS к дефолтам (Load Defaults).

## Эталонные дампы / тесты

Реальные дампы **намеренно не включены**: в них уникальные идентификаторы устройств
(серийник/UUID/MAC), и они могут быть чужими машинами. Держите свою пару
`locked + unlocked` локально (см. [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)). `.gitignore`
не даёт `*.bin` попасть в коммит случайно.

## Credits / Источники

Метод снятия пароля EC — наработка сообщества ремонтников. Материалы и люди, которые помогли:

- **Maxpower3** (badcaps.net) — поправил формат записи: 2 байта «маркера» — это контрольная
  сумма хэша (по одной 8-битной сумме на каждую 32-байтную копию), а не произвольный тег.
  Это исправило обработку ложных срабатываний в детекторе. Также автор популярного метода
  обхода через LPC-short в той же теме. Тема: «Lenovo Thinkpad EC Pwd Bypass» (badcaps.net,
  topic 3237235).
- Форум **badcaps.net** — тема «Lenovo Thinkpad EC Pwd Bypass» (смещения по чипам), темы
  по MEC1663 на T490/T490s («Supervisor password on Lenovo T490 and T490s», t=76560;
  «mec 16xx dump with info block», t=82890) и публичный HOWTO-скрипт по NPCE388.
- Open-source: `github.com/axon003/thinkpad-mec1663-jtag-esp32` (положения JTAG-страпа NM-B901).
- Открытые сервисные каталоги «плата → чип → подключение» (SUCCESSOR / SVOD4 и др.) и
  форумы по ремонту ноутбуков.

Если вы автор материала и хотите указания поимённо (или, наоборот, убрать упоминание) —
откройте issue.

## Лицензия

Распространяется по лицензии [MIT](LICENSE).
