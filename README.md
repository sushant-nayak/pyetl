# Node + Python ETL (CSV -> Text)

This project demonstrates a simple ETL pipeline: Node.js runs a Python ETL script that
extracts CSV data, validates rows, transforms them, and appends results to a text file.

Quick start

1. Ensure you have Node.js (>=14) and Python 3 installed.
2. From the project root run:

```bash
npm run etl
```

What the ETL does
- Extract: reads the first `*.csv` from the `data/` directory (`data/sample.csv` included).
- Validate: checks required columns `id,name,value` and per-row checks (id int, name non-empty, value float >= 0).
- Transform: normalizes `name` (title case) and formats `value`.
- Load: appends results and a run summary to `output/results.txt` (created if missing).

Files added
- `src/run_etl.js` — Node runner that invokes the Python ETL.
- `python/etl.py` — Python ETL implementation (stdlib only).
- `data/sample.csv` — sample CSV with valid and invalid rows.
- `output/results.txt` — output after running (created by the script).

Customize
- Place CSV files into the `data/` directory. The script processes the first CSV it finds.
- Modify `python/etl.py` to adjust validation and transformation rules.

- Data files 
https://www.datablist.com/learn/csv/download-sample-csv-files#customers-dataset


# pyetl
An Python and Nodejs extraction-transform-load tool for dynamic csv files, validation and loading to different file format.
