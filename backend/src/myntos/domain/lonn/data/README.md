# Official Skatteetaten Monthly Withholding Tax Tables (Trekktabeller)

Compressed verbatim monthly wage rows (column B = `1` [1 month], column C = `0`
[wage]) extracted from Skatteetaten's published text-format withholding tables
(<https://www.skatteetaten.no/satser/trekktabeller-i-tekstformat/>), fetched
2026-12-11:

- `trekktabeller_2025.txt.xz`: all 96 tables (`0100`, `0101`, `6300`–`7700`,
  `8000`–`8400`, `9010`–`9400`), 186 301 rows (monthly basis up to 200 000 kr).
- `trekktabeller_2026.txt.xz`: all 96 tables, 186 197 rows (monthly basis up to
  200 000 kr).
- `trekktabeller_2027.txt.xz`: all 96 tables, 186 086 rows (monthly basis up to
  200 000 kr; reflects Stortinget's finalised 2027 budget rates).

## Record format

Each fixed-width ASCII line is 18 characters (`TTTT10GGGGGGTTTTTT`):

- Columns 0–3 (`4`): table number (`0100`..`9400`)
- Column 4 (`1`): deduction period (`1` = monthly)
- Column 5 (`1`): table type (`0` = wage)
- Columns 6–11 (`6`): monthly basis in whole NOK (100 kr increments, floor)
- Columns 12–17 (`6`): monthly withholding tax in whole NOK

## Adding a new income year

When Skatteetaten publishes the next year's ZIP (`alleTabelleneIEnFilTilSkatteetatenNo.txt`):

1. Extract lines where `line[4:6] == b"10"` (18 bytes per line) and compress with
   `lzma` (`preset=9`) to `trekktabeller_<YEAR>.txt.xz`.
2. Add the year's statutory `TaxYearParams` entry in `skattetrekk.py` (used for
   the exact linear marginal continuation above 200 000 kr/month) and matching
   zone rates in `aga.py`.
3. Add a test verifying exact sample lookups for the new year in `tests/test_lonn.py`.
