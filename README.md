# Labelmaker

Back-of-bag labels for Freeze Dried Sweets Wholesale, without Photoshop.

Save each product once (ingredients, nutrition, barcode number, best before). Then pick what to print and get a print-ready A4 PDF of labels. Barcodes and text are vector, so they print sharp.

Runs on your own computer at http://127.0.0.1:8769. It needs only Python 3, nothing to install.

## Run it

- **Mac:** double-click `start-mac.command` (first time: right-click → Open).
- **Windows:** double-click `start-windows.bat`.
- **Or:** `python3 app.py`

First time: upload your logo in **Settings → Upload new logo**. It's saved for every label after that.

## Add a product (Products tab)

1. **Name, ingredients:** put allergens in bold. Select the word and press **Bold selection**, or type `**Milk**`. **Bold the 14 allergens for me** catches the usual words (milk, whey, soy, wheat, nuts…). Always check it against the supplier's spec.
2. **Barcode number:** type the product's own UPC (12 digits) or EAN (13 digits). Labelmaker checks the check digit and draws the bars. It does **not** make up numbers: barcodes must be ones registered to the product or your company.
3. **Best before:** type it, or use +6/+12/+18 months.
4. **Nutrition per 100g:** just the numbers. The units are added for you. "Work out energy" fills kJ/kcal from fat, carbs, fibre and protein using the standard UK factors. Use the supplier's figure if theirs differs.
5. **Save.** The preview on the right is the exact print layout. **Duplicate** is handy for flavours of the same range.

## Print (Print sheet tab)

1. Add products and set how many labels of each. Adding a product fills one sheet (12) by default.
2. Change the best before for this print run if needed.
3. Partly used sheet? Click the first empty label on the sheet map.
4. **Make PDF**: it opens in a new tab and is saved in `workspace/pdfs/`.
5. When printing, set the scale to **100% / Actual size**, not "Fit to page".

## Lining up with your label sheets (do this once)

The sheet layout was measured from the Photoshop template: 3 × 4 labels, about 64 × 70.5 mm, centred on A4.

1. Tick **Draw label outlines** and print one page on plain paper.
2. Hold it against a label sheet up to the light.
3. If it's off, check the sizes on the label box (or its product code) and enter them in **Settings → Label sheet**. If everything is shifted the same way, use **Printer nudge**.

## Good to know

- Everything is saved in `workspace/` (products, settings, PDFs). Back up that folder.
- Very long ingredient lists shrink to fit. If they still don't fit, the preview warns you.
- The barcode is about the same size as on your current labels. If a customer's scanner struggles, a wider label column is the fix. Ask for a "bigger barcode" option.

## How it works

- A zero-dependency **PDF writer** in Python: Type 1 standard fonts with embedded width tables for text measuring, word wrapping with mixed bold runs, FlateDecode content streams and a JPEG logo XObject.
- **UPC-A / EAN-13 barcode encoder** (L/G/R patterns, parity, GS1 check digit validation), drawn as vector bars with guard bars and human-readable digits.
- Auto-fit layout engine: shrinks type in steps until the label fits, with an overflow warning.
- Product library, print queue with per-run best-before dates, start-position for partly used sheets, and configurable sheet geometry with printer calibration.
- Python standard-library server, vanilla HTML/CSS/JS front end with a live PDF preview.
