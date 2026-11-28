# KM-BAAZ

Retail pharmacy billing and inventory management starter application.

## Current features

- First-run administrator setup and individual administrator/cashier accounts.
- Configurable GST categories and rates, store GST mode, intra-state/inter-state display, and payment methods.
- Medicine/item catalog with automatically generated item codes and item deactivation.
- Customer records with purchase totals and discount savings.
- Batch-wise opening stock and authorized stock adjustments with recorded movement history.
- Quick billing, quantity/expiry checks, server-side GST/discount calculations, and printable receipts.
- SQLite database stored in the ignored `instance/` folder.

Purchase bills, supplier accounts, returns, Excel import/export, customer self-service, detailed reports, automated backups, and statutory GST filing are not implemented yet.

## Run on Windows

From the project folder in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000/`. On first launch, create the store administrator and select the GST price treatment and supply type. Then add GST categories, items, and opening batch stock.

To run tests:

```powershell
python -m unittest discover -s tests
```

## Using multiple computers in one pharmacy

Run the app and keep its database on one trusted host computer. Other computers should use a browser to open that host's private network IP address on port 5000; do not run separate copies of the app/database on each checkout computer. The host may need a Windows Firewall rule limited to the pharmacy's private network.

This starter uses Flask's built-in development server and SQLite. It is intended for local evaluation on a trusted network, not internet exposure or production use with real patient/customer data. Before real operations, arrange a production WSGI server, HTTPS, access controls, tested backups and restores, and review database/concurrency needs with a qualified administrator.

## GST and operational review

GST rates are configurable by category, and new receipts use the store's configured inclusive/exclusive and intra-state/inter-state settings. These settings and printed receipts have not been certified for statutory compliance. Confirm GST rates, invoice fields, pharmacy requirements, and record-retention rules with a qualified local accountant or relevant professional before operational use.
