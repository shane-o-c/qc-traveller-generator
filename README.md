# QC Traveller Generator

A small Windows desktop app that turns Tekla Structures **Traveller Report**
`.xsr` exports into formatted **QC Traveller** PDFs — one row per piece, grouped
by finish code, with a sign-off grid and a Loaded-by / Signature / Date block.

## Install

1. Keep all the files in one folder (`install.bat`, `qc_traveller_app.py`,
   `qc_traveller.py`, `duggan_logo.png`, `app_icon.ico`, `app_icon.png`).
2. Double-click **`install.bat`**. It will:
   - find Python (offer to install it per-user if missing),
   - install the required packages (`reportlab`, `tkinterdnd2`, `sv-ttk`),
   - copy the app to `%LOCALAPPDATA%\QCTravellerGenerator`,
   - add **QC Traveller Generator** shortcuts to the Desktop and Start Menu.

## Use

1. Open the app.
2. **Settings → Add…** a contract: its **ID** must match the report header
   (e.g. `H732`), give it a name, and pick its **output folder**.
3. **Drag & drop** one or more `.xsr` reports onto the window (or click Browse).
   Each report is routed to its contract's output folder automatically, based on
   the `Contract No:` line in the report header.
4. Results are listed per file. Double-click a generated row to open the PDF;
   **Open output folder** opens the folder.

Output files are named `«ID» Load «n» QC Traveller.pdf`
(e.g. `H732 Load 167 QC Traveller.pdf`).

## Command line

The engine also runs standalone:

```
python qc_traveller.py <report.xsr> <output.pdf>
```

## Report format expected

Columns: `Ass Mk | Qty | Length | Profile | Name | Lot | Finish | Wt`, with the
`Contract No:` and `Load` values in the report header. The Tekla template for
this report is maintained separately in Tekla Structures.

## Notes

- Loose nuts are excluded from the traveller (they're covered by the workshop's
  own bolt/fastener handling).
- Material grade is not shown — it isn't in the report and isn't needed for
  loading (the Item column is the profile only, e.g. `152X152X30UC`).
- Truncated names from the report (e.g. `DECK_SUPPORT_***`) are shown as-is.
