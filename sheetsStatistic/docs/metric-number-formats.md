# Metric Number Formats

`services/sheets/number_formats.py` is the shared number-format policy for the
shortened workbook. Builders apply it after copied/template styles. Formatting
requests set only `userEnteredFormat.numberFormat`, never values or formulas.

- Quantities: `#,##0`; daily-average summary quantities: `0.00`.
- Money: `#,##0.00`; CPC: `#,##0.000`.
- Ratings, orders per thousand impressions and stock coverage days: `0.00`.
- SKU, Planning and Plan/Fact percentages: fractional values with `0.00%`.
- Store and Cluster percentages: percentage points with literal `0.00"%"`.
- Product identifiers, sizes and group names: text. Existing lost leading zeros
  cannot be recovered merely by changing a number format.

The cluster regression test executes only the builder's layout declarations and
checks every metric/detail row against its semantic key. A layout change must
update the format policy and the tests together. Never replace this with a broad
percentage range such as the obsolete rows 237 through 330.

## Repair Existing Formats

Run from the worker application directory with its configured Google credentials:

```sh
.venv/bin/python scripts/repair_metric_formats.py --spreadsheet-id ID
.venv/bin/python scripts/repair_metric_formats.py --spreadsheet-id ID \
  --apply --backup /private/metric-formats-before.json
```

The first command is read-only. The second validates sheet sizes and layout
anchors, saves an exclusive mode-0600 snapshot, applies number-only requests in
one batch, then checks every targeted cell and compares stored values/formulas.
The backup contains workbook data: keep it outside Git in a private directory.
The Date sheet is intentionally untouched, as its existing date format is valid.

The repair covers all allocated rows/columns, not just populated cells. It does
not repair calculations, change percent scales, create sheets or alter checkboxes.
Run it on the template for new copies; existing workbooks require a separate
explicit repair. Normal values-only refresh paths do not reformat the whole sheet.
