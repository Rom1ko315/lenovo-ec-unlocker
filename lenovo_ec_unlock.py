# -*- coding: utf-8 -*-
"""
Lenovo ThinkPad EC — универсальный сниматель пароля супервизора.

Поддерживает два семейства EC:

A) NUVOTON NPCE68 (детект по СИГНАТУРЕ, не зависит от адресов) — ПРОВЕРЕНО:
   * L14 Gen 1 (NPCE68APA0DX, 256 КБ) — точное совпадение с эталоном
   * L14 Gen 2 (NPCE68BPA0DX, 384 КБ)
   Также переваривает EC-регион внутри полного дампа BIOS (32/16 МБ).
   Запись пароля:
       [маркер: 2 байта] ...(+0x0E)... [хэш 32 б][хэш 32 б]
   Маркер != 00/FF = "пароль установлен"; хэш записан дважды подряд.
   ВАЖНО (подтверждено на железо-эталонах L14Gen1/Gen2/12copies/ITE): 2 байта
   «маркера» — это ДВЕ 8-битные контрольные суммы, по одной на копию хэша:
   marker[0] = sum(первой копии)&0xFF, marker[1] = sum(второй копии)&0xFF.
   На чистом (compacted) дампе обе копии идентичны → суммы равны → 2 одинаковых
   байта. Это даёт строгую проверку записи (см. cs_ok) и почти убирает ложные
   срабатывания на полном BIOS. Журнальный формат так НЕ проверяется (там перед
   записью лежит тип-байт + статус, а не чек-сумма) — его держит 2-й проход unlock.
   Снятие = обнулить маркер (-> 00 00) и байты хэша (-> 00) во всех копиях.
   Пустые (00) и стёртые (FF) области не трогаются.

B) MICROCHIP MEC1663 (T14 Gen1 / T14s / T490/T590/P53s / X390 и т.п.) —
   ⚠ ЭКСПЕРИМЕНТАЛЬНО, по форумным смещениям, НЕ проверено на железе.
   ВАЖНО: пароль у MEC лежит во ВНУТРЕННЕМ EEPROM (~2 КБ), НЕ в основном
   флеше (192/288 КБ). На вход подавать дамп EEPROM! Хэш в 0x310..0x34F
   (32 б дважды); снятие = заполнить 0x300..0x34F байтом FF. Срабатывает
   только если это НЕ Nuvoton, размер дампа 2/4/8 КБ и в 0x300..0x34F есть
   осмысленные данные (не FF/не 00).
   ОБЯЗАТЕЛЬНО сделать бэкап оригинала перед прошивкой результата!

Использование:
  * Перетащите один/несколько дампов на этот скрипт или на
    lenovo_ec_unlock.bat.
  * Рядом появится <имя>_Unlocked.bin.
  * Без аргументов — откроется диалог выбора файла.
"""

import os
import sys

MARKER_GAP = 0x0E   # хэш начинается через столько байт после маркера
HASH_LEN = 32       # длина одной копии хэша
MIN_DISTINCT = 8    # мин. число разных байт в хэше (отсечь мусор/00/FF)
MIN_FRAGMENT = 3    # мин. длина префикса половины хэша, который чистим в журнале
# Порог правдоподобия. У настоящего EC-дампа пароль ОДИН = один хэш, но хранится
# в нескольких копиях (full + partial); копий реально бывает и больше 10
# (подтверждено в железе на L14 Gen1 — дамп с 12 записями). Поэтому отвергаем НЕ
# по числу копий, а по числу РАЗНЫХ хэшей: ложные срабатывания на полном BIOS/SPI
# (ME/NVRAM/периодические структуры) дают много РАЗНЫХ хэшей по всему файлу.
# ВАЖНО: обнулять надо ВСЕ копии согласованно — иначе EC пишет «bad SVP data»
# и не грузится (частичное обнуление ломает кросс-проверку копий в EC).
MAX_DISTINCT_HASHES = 4     # сколько разных «паролей» максимум правдоподобно
MAX_TOTAL_RECORDS = 64      # абсолютный предел числа копий (защита от патологий)
# Размеры настоящих EC-дампов Nuvoton (для предупреждения о «слишком большом» входе).
EC_SIZES = (256 * 1024, 384 * 1024)

# --- Microchip MEC1663 (экспериментально) ---
# ВАЖНО: у MEC пароль лежит во ВНУТРЕННЕМ EEPROM (~2 КБ), а НЕ в основном
# флеше (192/288 КБ)! Хэш — 0x310..0x34F (32 б дважды), заполняем 0x300..0x34F.
# Поэтому на вход нужен дамп EEPROM (2 КБ), а не дамп флеша.
MEC_PW_OFF = 0x300        # начало области пароля в EEPROM
MEC_PW_LEN = 0x50         # длина (0x300..0x34F включительно = 80 б)
MEC_FILL = 0xFF           # чем затирать (у MEC — FF, не 00!)
MEC_SIZES = (2048, 4096, 8192)  # размеры дампа EEPROM (обычно 2 КБ)


def _sum8(block: bytes) -> int:
    """8-битная аддитивная контрольная сумма (как EC хранит в байтах-маркерах)."""
    return sum(block) & 0xFF


def _looks_like_hash(block: bytes) -> bool:
    """Похоже ли на реальный хэш: не константа, с энтропией."""
    if len(block) < HASH_LEN:
        return False
    if block.count(block[0]) == len(block):      # всё одинаковое
        return False
    if len(set(block)) < MIN_DISTINCT:            # слишком мало разных байт
        return False
    return True


def find_records(data: bytes):
    """
    Ищет записи пароля.
    Возвращает список словарей:
      {kind: 'full'|'partial', marker_off, hash_off, hash_len, marker}
    """
    n = len(data)
    full = []
    full_prefixes = set()   # первые 16 байт подтверждённых хэшей

    # --- проход 1: полные записи (хэш записан дважды подряд) ---
    i = 0
    limit = n - (MARKER_GAP + 2 * HASH_LEN)
    while i < limit:
        b = data[i]
        if b == 0x00 or b == 0xFF or data[i + 1] != b:
            i += 1
            continue
        h = i + MARKER_GAP
        first = data[h:h + HASH_LEN]
        second = data[h + HASH_LEN:h + 2 * HASH_LEN]
        if first == second and _looks_like_hash(first):
            # cs_ok: маркер — это контрольная сумма хэша (строгий признак
            # настоящей записи). marker[0]==sum(1-й копии), marker[1]==sum(2-й).
            # В этом проходе data[i]==data[i+1]==b и first==second, поэтому
            # проверка сводится к b==sum(first), но пишем в общем виде.
            cs_ok = (data[i] == _sum8(first)
                     and data[i + 1] == _sum8(second))
            full.append({
                "kind": "full", "marker_off": i, "hash_off": h,
                "hash_len": 2 * HASH_LEN, "marker": b, "cs_ok": cs_ok,
            })
            full_prefixes.add(bytes(first[:16]))
            i = h + 2 * HASH_LEN      # перескочить обе копии
            continue
        i += 1

    # диапазоны, уже занятые полными записями (чтобы не дублировать)
    taken = []
    for r in full:
        taken.append((r["marker_off"], r["marker_off"] + 2))
        taken.append((r["hash_off"], r["hash_off"] + r["hash_len"]))

    def overlaps(a, length):
        for s, e in taken:
            if a < e and (a + length) > s:
                return True
        return False

    # --- проход 2: частичные копии (маркер + первые 16 байт известного хэша) ---
    partial = []
    i = 0
    limit2 = n - (MARKER_GAP + 16)
    while i < limit2:
        b = data[i]
        if b == 0x00 or b == 0xFF or data[i + 1] != b:
            i += 1
            continue
        h = i + MARKER_GAP
        if bytes(data[h:h + 16]) in full_prefixes and not overlaps(h, 16):
            partial.append({
                "kind": "partial", "marker_off": i, "hash_off": h,
                "hash_len": 16, "marker": b,
            })
            i = h + 16
            continue
        i += 1

    records = full + partial
    records.sort(key=lambda r: r["marker_off"])
    return records


def _occurrences(data: bytes, pat: bytes):
    """Все смещения вхождений pat в data."""
    out = []
    start = 0
    while True:
        idx = data.find(pat, start)
        if idx < 0:
            break
        out.append(idx)
        start = idx + 1
    return out


def _zero_range(data: bytearray, a: int, b: int) -> int:
    """Зануляет data[a:b], возвращает число реально изменённых байт."""
    changed = 0
    for off in range(a, b):
        if 0 <= off < len(data) and data[off] != 0:
            data[off] = 0
            changed += 1
    return changed


def _second_half(data: bytes, h1: bytes):
    """По первой половине хэша (16 б) вернуть вторую (16 б): самые частые
    16 байт, идущие сразу за h1 и похожие на хэш. None — если не нашлось."""
    from collections import Counter
    c = Counter()
    for idx in _occurrences(data, h1):
        tail = data[idx + 16:idx + 32]
        if (len(tail) == 16 and tail != h1
                and tail.count(tail[0]) != 16 and len(set(tail)) >= MIN_DISTINCT):
            c[bytes(tail)] += 1
    if not c:
        return None
    return c.most_common(1)[0][0]


def _selfcheck(data: bytearray, records, halves):
    rest = bytes(data)
    for h1, h2 in halves:
        for pat in (h1, h2):
            if pat and pat in rest:
                raise RuntimeError(
                    "Самопроверка не прошла: в выводе остались следы хэша пароля")
    for r in records:
        span = [r["marker_off"], r["marker_off"] + 1]
        span += list(range(r["hash_off"], r["hash_off"] + r["hash_len"]))
        if any(data[off] != 0 for off in span):
            raise RuntimeError(
                "Самопроверка не прошла: запись 0x%06X обнулена не полностью"
                % r["marker_off"])


def unlock(data: bytearray):
    """Снимает пароль супервизора: зануляет маркеры и ВСЕ копии хэша.

    Работает в двух режимах:
      * чистый (compacted) дамп — маркер + хэш, записанный один/два раза;
        результат байт-в-байт как у прежней версии;
      * журнальный (незасжатое конфиг-хранилище EC) — один и тот же хэш
        размазан по append-логу десятком копий с РАЗНЫМИ маркерами
        (77 77 / 77 00 / 00 00) + растущие побайтно фрагменты. Если после
        штатного прохода в файле остаются целые копии хэша — включается
        второй проход и чистит всё согласованно (иначе EC даёт «bad SVP data»).
    Возвращает (records, bytes_changed)."""
    orig = bytes(data)
    records = find_records(orig)
    if not records:
        return [], 0

    # --- этап 1: штатное обнуление найденных записей (прежнее поведение) ---
    changed = 0
    for r in records:
        changed += _zero_range(data, r["marker_off"], r["marker_off"] + 2)
        changed += _zero_range(data, r["hash_off"], r["hash_off"] + r["hash_len"])

    # полный хэш (обе половины) для каждого найденного пароля
    halves = []
    seen = set()
    for r in records:
        h1 = orig[r["hash_off"]:r["hash_off"] + 16]
        if h1 in seen:
            continue
        seen.add(h1)
        halves.append((h1, _second_half(orig, h1)))

    # остались ли ЦЕЛЫЕ 16-байтные копии хэша? нет — это чистый дамп, выходим
    def residual():
        rest = bytes(data)
        for h1, h2 in halves:
            if h1 in rest or (h2 and h2 in rest):
                return True
        return False

    if not residual():
        _selfcheck(data, records, halves)
        return records, changed

    # --- этап 2: журнальный формат, чистим все копии согласованно ---
    positions = []
    for h1, h2 in halves:
        positions += _occurrences(orig, h1)
        if h2:
            positions += _occurrences(orig, h2)
    lo = max(0, min(positions) - 0x200)
    hi = min(len(data), max(positions) + 16 + 0x200)

    for h1, h2 in halves:
        # 2a: целые 16-байтные копии — во всём файле (энтропии хватает, ложных нет)
        for pat in (h1, h2):
            if not pat:
                continue
            for idx in _occurrences(bytes(data), pat):
                changed += _zero_range(data, idx, idx + 16)
        # 2b: маркеры записей — за 0x0E до каждой копии ПЕРВОЙ половины
        for idx in _occurrences(orig, h1):
            if not (lo <= idx < hi):
                continue
            m = idx - MARKER_GAP
            if m < 0:
                continue
            b0, b1 = data[m], data[m + 1]
            # равные байты (02 02 / 76 76 / 77 77) либо одиночный тип-байт (77 00)
            if b0 not in (0x00, 0xFF) and (b1 == b0 or b1 == 0x00):
                changed += _zero_range(data, m, m + 1)
                if b1 == b0:
                    changed += _zero_range(data, m + 1, m + 2)

    # 2c: короткие префиксы половин (растущий append-лог) — только внутри кластера
    for h1, h2 in halves:
        for pat in (h1, h2):
            if not pat:
                continue
            i = lo
            while i < hi - MIN_FRAGMENT:
                k = 0
                while k < 16 and i + k < hi and data[i + k] == pat[k]:
                    k += 1
                if k >= MIN_FRAGMENT:
                    changed += _zero_range(data, i, i + k)
                    i += k
                else:
                    i += 1

    _selfcheck(data, records, halves)
    return records, changed


def detect_mec(data) -> bool:
    """
    Похоже ли на MEC1663 с установленным паролем (экспериментально).
    Условия (все): размер ровно 2/4/8 КБ (EEPROM, см. MEC_SIZES — НЕ флеш!),
    в 0x300..0x34F осмысленные данные — не сплошь FF, не сплошь 00, с энтропией.
    """
    if len(data) not in MEC_SIZES:
        return False
    region = bytes(data[MEC_PW_OFF:MEC_PW_OFF + MEC_PW_LEN])
    if len(region) < MEC_PW_LEN:
        return False
    if region.count(0xFF) == len(region):   # уже стёрт -> пароля нет
        return False
    if region.count(0x00) == len(region):   # всё 00 -> не трогаем
        return False
    if len(set(region)) < MIN_DISTINCT:      # не похоже на хэш
        return False
    return True


def unlock_mec(data: bytearray) -> int:
    """Заполняет область пароля MEC значением FF. Возвращает число изменённых байт."""
    changed = 0
    for off in range(MEC_PW_OFF, MEC_PW_OFF + MEC_PW_LEN):
        if data[off] != MEC_FILL:
            data[off] = MEC_FILL
            changed += 1
    return changed


def process_file(path: str) -> str:
    if not os.path.isfile(path):
        return "НЕ НАЙДЕН: %s" % path

    with open(path, "rb") as f:
        data = bytearray(f.read())

    if len(data) < (MEC_PW_OFF + MEC_PW_LEN):
        return ("ПРОПУЩЕН: %s — слишком маленький файл (%d б), это не EC-дамп."
                % (os.path.basename(path), len(data)))

    # --- защита от ложных срабатываний (напр. на полном BIOS/SPI) ---
    # Считаем число РАЗНЫХ хэшей (по 16-байтному префиксу full-записей), а НЕ
    # число копий: у настоящего EC-дампа пароль один (1 хэш), но копий записи
    # может быть много (на L14 Gen1 встречалось 12). Число копий непостоянно,
    # возможно зависит от версии прошивки EC/BIOS (не подтверждено).
    preview = find_records(bytes(data))
    distinct = set()
    cs_ok_count = 0
    for r in preview:
        if r["kind"] == "full":
            distinct.add(bytes(data[r["hash_off"]:r["hash_off"] + 16]))
            if r.get("cs_ok"):
                cs_ok_count += 1
    # Отвергаем, если:
    #  - слишком много РАЗНЫХ хэшей (пароль один = один хэш) или копий; ЛИБО
    #  - НЕТ ни одной записи с верной контрольной суммой маркера И при этом
    #    хэшей больше одного. Настоящий чистый EC-дамп всегда даёт cs_ok-записи;
    #    журнальный даёт cs_ok=0, но там хэш ОДИН (distinct==1) — его не трогаем.
    no_checksum_multi = (cs_ok_count == 0 and len(distinct) >= 2)
    if (len(distinct) > MAX_DISTINCT_HASHES or len(preview) > MAX_TOTAL_RECORDS
            or no_checksum_multi):
        lines = []
        lines.append("ОТКАЗ (похоже на ложные срабатывания): %s" % os.path.basename(path))
        lines.append("  найдено совпадений сигнатуры: %d, разных хэшей: %d, "
                     "с верной чек-суммой маркера: %d"
                     % (len(preview), len(distinct), cs_ok_count))
        if no_checksum_multi:
            lines.append("  — ни одна запись не прошла проверку чек-суммы маркера")
            lines.append("    (marker == сумма хэша) при нескольких разных хэшах.")
        lines.append("  — неправдоподобно для EC-дампа (пароль один = один хэш).")
        lines.append("  Вероятно, это НЕ EC-дамп, а полный BIOS/SPI или иные данные.")
        lines.append("  Файл НЕ создан. Вырежьте EC-регион и подайте только его.")
        return "\n".join(lines)

    records, changed = unlock(data)

    lines = []

    # --- Nuvoton не нашёл записей -> пробуем MEC1663 (экспериментально) ---
    if not records:
        if detect_mec(data):
            mec_changed = unlock_mec(data)
            base, ext = os.path.splitext(path)
            out_path = base + "_Unlocked" + (ext or ".bin")
            with open(out_path, "wb") as f:
                f.write(data)
            lines.append("ГОТОВО (MEC, ЭКСПЕРИМЕНТАЛЬНО): %s" % os.path.basename(path))
            lines.append("  -> %s" % os.path.basename(out_path))
            lines.append("  размер: %d байт (похоже на EEPROM Microchip MEC1663)" % len(data))
            lines.append("  область пароля 0x%03X..0x%03X заполнена FF"
                         % (MEC_PW_OFF, MEC_PW_OFF + MEC_PW_LEN - 1))
            lines.append("  изменено байт: %d" % mec_changed)
            lines.append("  ВНИМАНИЕ: режим MEC НЕ проверен на железе — обязательно")
            lines.append("  сохраните оригинал EC и будьте готовы откатиться!")
            return "\n".join(lines)
        lines.append("БЕЗ ИЗМЕНЕНИЙ: %s" % os.path.basename(path))
        lines.append("  Запись пароля не найдена — пароль супервизора не")
        lines.append("  установлен (или это дамп неизвестного формата).")
        lines.append("  Файл НЕ создан, флешить нечего.")
        return "\n".join(lines)

    base, ext = os.path.splitext(path)
    out_path = base + "_Unlocked" + (ext or ".bin")
    with open(out_path, "wb") as f:
        f.write(data)

    full_n = sum(1 for r in records if r["kind"] == "full")
    part_n = sum(1 for r in records if r["kind"] == "partial")
    lines.append("ГОТОВО: %s" % os.path.basename(path))
    lines.append("  -> %s" % os.path.basename(out_path))
    lines.append("  размер дампа: %d байт" % len(data))
    lines.append("  найдено записей пароля: %d (полных %d, частичных %d)"
                 % (len(records), full_n, part_n))
    for r in records:
        lines.append("    %-8s маркер 0x%06X = %02X %02X, хэш 0x%06X (%d б)"
                     % (r["kind"], r["marker_off"], r["marker"], r["marker"],
                        r["hash_off"], r["hash_len"]))
    cs_full = sum(1 for r in records if r["kind"] == "full")
    cs_ok_n = sum(1 for r in records if r.get("cs_ok"))
    if cs_full:
        tail = (" (чистый дамп)" if cs_ok_n == cs_full
                else " (журнальный формат — маркеры не чек-суммы, это норма)")
        lines.append("  чек-сумма маркера = сумме хэша: %d/%d полных записей%s"
                     % (cs_ok_n, cs_full, tail))
    lines.append("  обнулено байт: %d" % changed)
    record_span = sum(2 + r["hash_len"] for r in records)
    if changed > record_span:
        lines.append("  формат журнальный (незасжатое хранилище EC): дочищены ВСЕ")
        lines.append("  копии хэша и фрагменты лога — иначе EC даёт «bad SVP data».")
    if changed == 0:
        lines.append("  (записи уже были пустыми — пароль уже снят)")
    if len(data) not in EC_SIZES and len(data) > max(EC_SIZES):
        lines.append("  ВНИМАНИЕ: файл крупнее обычного EC-дампа (похоже на полный")
        lines.append("  BIOS/SPI). СВЕРЬТЕ список записей выше перед прошивкой — на")
        lines.append("  полном дампе возможны ложные совпадения вне EC-региона.")
    return "\n".join(lines)


def pick_files_gui():
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        return []
    root = tk.Tk()
    root.withdraw()
    files = filedialog.askopenfilenames(
        title="Выберите EC-дамп(ы) Lenovo ThinkPad",
        filetypes=[("Дампы EC/BIOS", "*.bin;*.BIN"), ("Все файлы", "*.*")],
    )
    root.destroy()
    return list(files)


def show_result(text: str):
    print(text)
    if os.environ.get("LENOVO_EC_NOGUI"):
        return
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        ok = "ГОТОВО" in text and "ПРОПУЩЕН" not in text and "НЕ НАЙДЕН" not in text
        if ok:
            messagebox.showinfo("Lenovo EC Unlock — готово", text)
        else:
            messagebox.showwarning("Lenovo EC Unlock", text)
        root.destroy()
    except Exception:
        pass


def main(argv):
    files = argv[1:]
    if not files:
        files = pick_files_gui()
    if not files:
        show_result("Файлы не выбраны.\n\n"
                    "Перетащите дамп(ы) EC на этот скрипт\n"
                    "или на lenovo_ec_unlock.bat.")
        return
    results = [process_file(p) for p in files]
    show_result("\n\n".join(results))


if __name__ == "__main__":
    main(sys.argv)
