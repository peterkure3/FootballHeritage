# Expanded international history, 16 November 2026

Subsequent status: the user explicitly requested activation after this review.
See [active model and updater](NATIONS_LEAGUE_ACTIVE.md). Inactive statements
below describe this historical research run and its decision at review time.

The requested eight annual seasons are **2018/19 through 2025/26**, defined as
1 July 2018 through 30 June 2026. Only four completed Nations League editions
exist in that window: 2018/19, 2020/21, 2022/23 and 2024/25. These are supplemented
with official Euro and World Cup qualifying/finals records and existing CC0
international friendlies. This is eight years of coverage, not eight Nations
League editions or an exhaustive archive of every national-team competition.

Scrapling captured the official public UEFA match feed. Every collection was
paginated through an empty terminal page; retained match payloads and manifests
are checksummed. Player profiles, events and birth dates are discarded.
The final capture is `pipeline/data/raw/uefa_history/20261116_eight_seasons/`.
The original CC0 archive is reused with checksum verification.

| Annual season | Usable historical matches |
|---|---:|
| 2018/19 | 571 |
| 2019/20 | 273 |
| 2020/21 | 535 |
| 2021/22 | 536 |
| 2022/23 | 515 |
| 2023/24 | 511 |
| 2024/25 | 389 |
| 2025/26 | 550 |
| Total | 3,880 |

There are **1,266 genuinely additional unique historical matches** relative to
the original candidate: 56 Nations League, 602 Euro and 608 World Cup records.
The 659 played Nations League records by edition are 142, 168, 162 and 187.
Cancelled, unplayed, awarded and insufficiently verified records are excluded;
collection completeness does not mean every returned record can be fitted.
Another 6,298 older friendly records initialize causal team history only; their
labels are outside the fitted eight-season window.

The old dataset incorrectly included Romania–Norway on 15 November 2020 as a
played 3–0. UEFA awarded that match by forfeit. The expanded dataset excludes
it and also excludes the known Switzerland–Ukraine and Romania–Kosovo awards.
See [UEFA's Romania–Norway decision](https://www.uefa.com/news-media/news/0263-10e26ac64257-1df12113fe6d-1000--ab-romania-v-norway/).
The frozen original study is retained unchanged for honest comparison; this
known training-data defect qualifies its evidence and prevents an unqualified
claim that its historical training labels were all played results.

Training and diagnostic results
-------------------------------

The isolated module `models.expanded_international` compares ordinary logistic,
balanced logistic and histogram boosting using tuning-period log loss. The
fixed chronological periods are train before January 2025, tune January–September
2025, refit through September 2025, calibrate October 2025–June 2026, then diagnose
on completed 2026/27 Nations League groups. July 2018 World Cup boundary records
were added after an initial diagnostic run; the candidate parameters and periods
were unchanged, and both runs remain recorded. This is retrospective research,
not a fresh untouched success test.

The final selected calibrated logistic model is saved separately under
`pipeline/models/model_store/international_expanded/20261116_complete/`.
It uses 3,405 development labels and 475 calibration labels. Its current-season
evaluation contains 138 matches; those labels are excluded from fitting.
Earlier evaluation results can update form for later fixture dates, as in a
chronological replay; same-day results are unavailable to same-day features.

* All predictions: **82/138 correct, 59.42%**.
* Confidence at least 70%: **22/25 correct, 88%**, covering **18.12%** of matches.
  The 95% Wilson interval is approximately 70.0%–95.8%; its lower bound fails 80%.
* Draws: **0/33 correctly predicted**. The model never chooses draw as its top class.
* No verified historical pre-kickoff odds or historical squad features were used;
  no betting-return or profitability claim is established.

**The model remains inactive.** Overall accuracy fails the requested 80% target.
The selected subset also fails the existing trial's minimum sample, coverage and
confidence-bound requirements, and these historical predictions are not prospective
forecasts. The frozen study and scheduled collection task were not replaced.
Its status at verification was 16 recorded forecasts, five selected and none settled.

Reproduce from `pipeline/` using the existing environments:

```powershell
.\.venv-scrapling\Scripts\python.exe -X utf8 -m etl.fetch_uefa_history --output-dir data/raw/uefa_history/NEW_CAPTURE
.\.venv\Scripts\python.exe -X utf8 -m models.expanded_international --official data/raw/uefa_history/20261116_eight_seasons --archive data/raw/international_history/20261115T214330551537Z --baseline models/model_store/international_research/20261116 --output-dir models/model_store/international_expanded/NEW_RUN
.\.venv\Scripts\python.exe -X utf8 -m scripts.audit_expanded_international --run models/model_store/international_expanded/20261116_complete --official data/raw/uefa_history/20261116_eight_seasons --archive data/raw/international_history/20261115T214330551537Z --baseline models/model_store/international_research/20261116 --articles data/raw/nations_review/20261116T074723020955Z --output ../stages/04-test/output/NEW_AUDIT
```

Collectors and trainers refuse to overwrite an existing output directory.
Source revisions, incomplete friendly duration metadata and excluded unknown
venues remain limitations. More data alone has not established 80% performance.
