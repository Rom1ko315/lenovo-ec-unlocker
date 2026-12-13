# DEVELOPMENT — how the detector works and how to extend it

**🇬🇧 English** · [🇷🇺 Русский](DEVELOPMENT.ru.md)

A technical note for anyone who wants to continue development: add a new model/chip
or understand the password-removal logic.

## 1. How the detector works (Nuvoton and compatible)

Password removal is **signature-based**, not hard-coded addresses. The record layout:

```
marker offset = X
hash          = X + 0x0E
                data[hash : hash+32] == data[hash+32 : hash+64]   (hash stored twice)
```

Logic in `find_records()` (`lenovo_ec_unlock.py`):

- **Pass 1 — full records:** a pair of identical marker bytes (≠ `00`/≠ `FF`), then at
  `+0x0E` a 32-byte block repeated twice, with entropy (`_looks_like_hash`: not a constant,
  ≥ `MIN_DISTINCT` distinct bytes).
- **Pass 2 — partial copies:** a marker (≠ `00`/≠ `FF`) + first 16 bytes matching the hash
  of an already-found full record (and not overlapping it).

**Removal** (`unlock()`) is **two-stage**:

1. zero the marker (2 bytes → `00`) and all hash bytes (→ `00`) in **every** record found
   by `find_records()` (the clean-format pass above);
2. if, after stage 1, whole copies of the hash still remain in the file (**journaled
   format**, see §2), a second pass scrubs every remaining copy of both 16-byte halves,
   their growing fragments in the EC write-log, and their markers — confined to the config
   cluster so EC code is never touched.

On a clean (compacted) dump stage 2 finds nothing and the output is identical to the
original one-pass behavior. Empty (`00`) and erased (`FF`) areas are left alone.

The two marker bytes are **two 8-bit checksums of the hash**, not a type code:
`marker[0] = sum(first 32-byte copy) & 0xFF`, `marker[1] = sum(second copy)`. On a clean dump
the two hash copies are identical, so the sums are equal and the marker reads as "2 identical
bytes" (`89 89`, `02 02`, `43 43`; `8B 8B` on ITE). When the copies diverge (journaled dumps)
the two bytes differ (`77 00`). `find_records()` tags each full record with `cs_ok`
(`marker == checksum`), and `process_file()` uses it to reject false positives — on a clean
256 KB dump that is ~1000 "XX XX" candidate positions narrowed to the 2 real records.
*(Verified on L14 G1/G2 + ITE hardware pairs; correction from **Maxpower3** on badcaps,
thread topic 3237235.)*

## 2. Critical: zero ALL copies consistently

The EC cross-checks copies of the SVP record. If some copies are zeroed and others still
hold the marker + hash, the EC shows **"bad SVP data"** at boot and will not start.

Real case (verified on hardware, L14 Gen 1): a dump held **12 copies** of the record
(2 full + 10 partial). A version that zeroed only the full records produced "bad SVP data".
After zeroing all 12, the laptop booted with no password. **The copy count is not fixed**
(that unit had BIOS 1.23; dependence on EC/BIOS firmware version is unconfirmed) — never
rely on a fixed number, neither in removal nor in the guard.

### 2a. Journaled (un-compacted) config store

On some units the EC config store is captured mid-journal: instead of a few clean records
(`marker + hash ×2`), the same hash is spread across an **append-only log** — many copies
with varied markers (`77 77`, `77 00` = single `0x77` type byte + sequence, `00 00`), the
two 16-byte halves stored separately, plus fragments where the hash grows one byte per log
entry. The clean-format `find_records()` only catches the `2-equal-byte` markers, so it
leaves `77 00` copies and the second half of the active record behind → **"bad SVP data"**.

Verified on hardware (L14 Gen 1): zeroing **only the first half (H1) of every copy** is the
property that matters — two other journaled units booted fine with leftover second-half
fragments, while the unit that kept even one intact H1 copy failed. The tool's stage-2 pass
removes all of it (both halves + fragments + markers), which is a strict superset and is the
transformation confirmed in the field.

## 3. Key parameters (`lenovo_ec_unlock.py`)

```python
# Nuvoton
MARKER_GAP   = 0x0E   # hash = marker + 0x0E
HASH_LEN     = 32     # length of one hash copy
MIN_DISTINCT = 8      # hash entropy threshold (reject junk/FF/00)
MIN_FRAGMENT = 3      # min hash-half prefix length scrubbed in the journal log

# False-positive guard (e.g. on a full BIOS/SPI image)
MAX_DISTINCT_HASHES = 4   # max plausible number of distinct "passwords"
MAX_TOTAL_RECORDS   = 64  # absolute cap on number of copies

# MEC1663 (experimental)
MEC_PW_OFF = 0x300            # password area start in EEPROM
MEC_PW_LEN = 0x50             # 0x300..0x34F (80 bytes)
MEC_FILL   = 0xFF             # fill with FF (MEC, not 00!)
MEC_SIZES  = (2048, 4096, 8192)  # EEPROM 2/4/8 KB — NOT flash!
```

Cascade in `process_file()`: Nuvoton first (`unlock`); if no records — `detect_mec()`
(2/4/8 KB EEPROM + entropy in `0x300..0x34F`) and `unlock_mec()` (fill FF). MEC runs only
when Nuvoton finds nothing — 256/384 KB flash dumps never enter the MEC branch (no risk of
wiping firmware).

The guard counts **distinct** hashes, not copies: one password = one hash (in many copies),
while a full BIOS/SPI yields many **different** spurious hashes across the file. It also checks
the **marker checksum** (`cs_ok`: `marker == sum(hash)`): if no record passes it and there are
≥2 distinct hashes, the file is rejected. Real clean records always pass; a journaled dump has
one hash with a type-byte marker, so it still passes (distinct == 1).

## 4. How to extend it for a new model

You need a dump pair of one machine: `locked` (password set) and `unlocked` (removed).

1. **Byte-diff** the original vs `unlocked`, group into contiguous ranges. Filter out
   "noisy" diffs (NVRAM/logs/counters change by themselves).
2. Isolate ranges shaped like `[2-byte marker] + [multiple of 32/16-byte hash]` — those are
   the password records.
3. Check whether the current `find_records()` already catches them. If yes — the format is
   already supported, no change needed.
4. **If not fully/correctly caught** — generalize:
   - different `MARKER_GAP` (marker → hash distance)?
   - different `HASH_LEN` (e.g. 20/48/64)?
   - single hash instead of duplicated? → add a "single" record variant with an extra
     constraint (e.g. a fixed intra-page offset `& 0xFFF`, like `0x422`/`0x430`) to avoid junk.
   - marker doesn't match `sum(hash)`? the marker is a checksum of the hash — generalize the
     check (different checksum width/endianness, or a type-byte+status in a journaled store).

### Regression after any change (mandatory)

Keep your own dump pair locally (it is not in the repo). On your L14 Gen 1 pair the output
must be **byte-for-byte** equal to your `unlocked.bin`.

```powershell
$env:LENOVO_EC_NOGUI="1"
Copy-Item your_locked.bin _reg.bin -Force
py lenovo_ec_unlock.py _reg.bin
$a=[IO.File]::ReadAllBytes('_reg_Unlocked.bin')
$b=[IO.File]::ReadAllBytes('your_unlocked.bin')
$ok=($a.Length-eq$b.Length); if($ok){for($i=0;$i-lt$a.Length;$i++){if($a[$i]-ne$b[$i]){$ok=$false;break}}}
"regression ok: $ok"   # must be True
Remove-Item _reg.bin,_reg_Unlocked.bin
```

### Snippet: diff two dumps into ranges (PowerShell)

```powershell
$a=[IO.File]::ReadAllBytes('locked.bin'); $b=[IO.File]::ReadAllBytes('unlocked.bin')
$d=@(); for($i=0;$i -lt [Math]::Min($a.Length,$b.Length);$i++){ if($a[$i]-ne$b[$i]){$d+=$i} }
$s=$d[0];$p=$d[0]; $r=@()
for($k=1;$k -lt $d.Count;$k++){ if($d[$k]-eq$p+1){$p=$d[$k]} else {$r+=,@($s,$p);$s=$d[$k];$p=$d[$k]} }
$r+=,@($s,$p)
$r | % { '0x{0:X6}-0x{1:X6} ({2} b)' -f $_[0],$_[1],($_[1]-$_[0]+1) }
```

## 5. Password location per chip

⚠️ Non-Nuvoton data is from forums, NOT verified on hardware by us (except Nuvoton NPCE68).

| EC | DMI start | Password area | Fill | Medium |
|----|-----------|---------------|------|--------|
| **Nuvoton NPCE68A/B** | 0x_C120 / 0x_D120 | 0x_C420–0x_C56F and 0x_D420–0x_D56F | `00` | EC flash 256 KB (A) / 384 KB (B) |
| **Nuvoton NPCE288/388** | 0x30000 | 0x50 blocks: 0x36000–0x366CF | `00` | EC flash |
| **Microchip MEC1663** | 0x00 (in EEPROM) | `0x310–0x34F` (hash 32 b ×2); wipe wider `0x300–0x34F` | `FF` | internal EEPROM ~2 KB |
| **MEC1503** | — | eSPI instead of LPC; dump-patch method unknown | — | — |

Nuvoton note: forums suggest zeroing a wide block `0x_C420–0x_C56F` (0x150 b), but the real
working L14 Gen 1 unlock zeroes only marker(2)+hash. The minimal variant is hardware-verified;
the wide one is "just in case". Do **not** zero the whole marker↔hash gap — it breaks the
byte-for-byte match with the reference.

About the `04` flag byte in the marker↔hash gap (seen on ITE): our Nuvoton unlock leaves it,
and that works on hardware. It probably need not be zeroed, but this is untested on ITE in
hardware — if there are problems, try a variant with the flag zeroed.

## 6. Hardware: where and how to dump

- The ThinkPad supervisor password lives in the **EC (super-I/O controller)**, not in the
  main BIOS/UEFI SPI flash (W25Q/GD25, 16/32 MB). You do not touch the main BIOS to remove it.
- **Nuvoton NPCE68** (L14/L15): the password is in the EC's main flash (256/384 KB) — that is
  the dump you patch, one file. Boards NM-C631 (L14/L15 Gen1), NM-C741 (L14), NM-D271 (Gen2).
  JTAG enable: pin `JEN` = logic 0.
- **Microchip MEC1663** (T14/T14s/T490/T590…): a self-contained chip with two internal
  memories — FLASH (~288 KB, EC firmware) and EEPROM (~2 KB, data: serial/MAC/UUID and the
  **password** at `0x310…`), both read via JTAG (often through the keyboard connector).
  **Patch the EEPROM file.** Erasing the EEPROM wipes serial/MAC/UUID → full backup mandatory.

### JTAG strap on MEC boards

On some boards JTAG is disabled by default and the programmer won't see the chip until JTAG
is "enabled" via a jumper/strap resistor near the EC. On many (NM-C931 T14, NM-C891 T14s)
access is through the keyboard connector with no rework; on **NM-B901** (T490/T590/P53s/P43s)
and relatives, reports say you move a small strap resistor near the EC, then put it back
afterwards (otherwise the board stays in debug mode and won't boot).

⚠️ Strap info is from forums (2020–2022) and conflicting (pull-up↔pull-down depends on board
revision) — **check your revision's schematic/boardview before soldering.** Example JTAG pins
(for NM-C931/C891/B901/B891): TMS=28 TDI=31 TDO=26 TCK=27. Documented NM-B901 strap positions
are in the open-source project `github.com/axon003/thinkpad-mec1663-jtag-esp32`.

## 7. EC families and interfaces (for future profiles)

| EC brand | Core | Dump interface |
|----------|------|----------------|
| **Nuvoton** NPCE/NPCX | CR16CPlus (or Cortex-M4) | JTAG / SPI (NPCE288/388N over SPI) |
| **Microchip MEC** | ARC625D (or Cortex-M4) | JTAG (often via keyboard; sometimes a strap) |
| **ITE** IT85xx/IT57xx | 8051 | LPT / I2C (CLK/DAT) |
| **ENE** KB9xx | 8051 | SPI |

Candidates to add (dump pairs needed): **NPCE288/388** (offsets known — `0x36000…` blocks,
fill `00`; a locked dump is needed to verify the signature), **ENE**. **ITE IT5261VG** already
matched our signature on a forum pair — no code change was needed, but we have not verified it
on hardware.

## 8. Possible improvements

- Support a single (non-duplicated) hash if such a format shows up.
- Verify the **MEC1663** mode on a real EEPROM dump (read → patch → flash → confirm) — it is
  currently synthetic/experimental only.
- The self-check in `unlock()` is weak (we write `00` and check it is `00`) — it is not a junk
  detector; the real guard is the distinct-hash threshold (see §3).
