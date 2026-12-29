# Market data

`sources.csv` in this folder holds quarterly venture-market figures. A person copies them by hand from the public PitchBook-NVCA Venture Monitor and Carta reports. **Never fill it with guessed or synthetic figures.** Until it exists, the Future card says "Insufficient data".

Start with `down_round_share`, because the Future card needs it first.

## Format

A UTF-8 CSV file, without a byte order mark, with this exact header, and one row per series and quarter:

```
series_id,quarter,value,unit,source_url
```

| Column | Rule | Example |
| --- | --- | --- |
| `series_id` | Lowercase letters, digits and underscores | `down_round_share` |
| `quarter` | `YYYY-Qn`. No gaps and no duplicates within a series | `2025-Q3` |
| `value` | A plain decimal. No commas, currency or percent signs. A `percent` value is at most 100 | `17.5` |
| `unit` | `usd_millions` or `percent`. One unit per series | `percent` (17.5 means 17.5%) |
| `source_url` | An `https://` link to the report that prints the figure | |

Suggested series: `down_round_share`, `median_pre_money_series_a`, `participating_pref_share`, `full_ratchet_share`.

A series needs at least 4 quarters. Aim for 20 or more, because E6 also holds back the last quarters for testing. If a report revises an older figure, use the newest report and link to it.

Comments are not allowed in the file. If a row is wrong, the whole file is rejected with the row and column of every wrong cell. Gaps, duplicates, mixed units and series with fewer than 4 quarters are listed only once every cell is valid.

The file `tests/fixtures/market_sources.csv` has the same format, but **its figures are synthetic**. Do not copy them here.
