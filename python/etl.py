#!/usr/bin/env python3
import csv
import re
import sys
from pathlib import Path
from datetime import datetime
from concurrent.futures import ProcessPoolExecutor, as_completed
import multiprocessing
import os
import argparse
import json

BASE = Path(__file__).resolve().parent.parent
DATA_DIR = BASE / 'data'
OUTPUT_DIR = BASE / 'output'
OUTPUT_FILE = OUTPUT_DIR / 'results.txt'

REQUIRED_COLUMNS = ['id', 'name', 'value']


def _normalize_header(h):
    if h is None:
        return ''
    # strip BOM, whitespace, collapse non-alphanumerics to underscore, lower-case
    s = h.lstrip('\ufeff').strip().lower()
    # replace any sequence of non-alphanumeric characters with underscore
    s = re.sub(r'[^0-9a-z]+', '_', s)
    # collapse multiple underscores
    s = re.sub(r'_+', '_', s)
    # trim leading/trailing underscores
    return s.strip('_')


# Common aliases mapping to canonical field names
HEADER_ALIASES = {
    'customer_id': 'id',
    'cust_id': 'id',
    'id': 'id',
    'userid': 'id',
    'user_id': 'id',
    'index': 'id',
    'name': 'name',
    'full_name': 'name',
    'customer_name': 'name',
    'firstname': 'name',
    'first_name': 'name',
    'value': 'value',
    'amount': 'value',
    'balance': 'value',
    'price': 'value',
}

# If you want to force a known header ordering, list the raw headers here.
EXPECTED_HEADERS_RAW = [
    'Index', 'Customer Id', 'First Name', 'Last Name', 'Company', 'City', 'Country',
    'Phone 1', 'Phone 2', 'Email', 'Subscription Date', 'Website'
]
EXPECTED_HEADERS = [_normalize_header(h) for h in EXPECTED_HEADERS_RAW]


def read_csv(input_path):
    """Read CSV and treat the first non-empty row as header.

    Returns a list of (row_index, dict) where dict keys are normalized header names.
    """
    rows = []
    with open(input_path, newline='', encoding='utf-8') as f:
        reader = csv.reader(f)
        all_rows = [r for r in reader]

    if not all_rows:
        raise ValueError('CSV is empty')

    # find first non-empty row to use as header
    header_row = None
    header_idx = 0
    for i, r in enumerate(all_rows):
        if any(cell.strip() for cell in r):
            header_row = r
            header_idx = i
            break

    if header_row is None:
        raise ValueError('No header row found in CSV')

    headers = [_normalize_header(h) for h in header_row]

    # If the file header is missing many expected columns, fall back to the
    # predefined expected header ordering so positional mapping stays consistent.
    file_header_set = set(headers)
    expected_set = set(EXPECTED_HEADERS)
    # require at least half of expected headers present to accept file header
    if len(file_header_set & expected_set) < max(1, len(expected_set) // 2):
        headers = EXPECTED_HEADERS.copy()

    # Map header aliases to canonical names when possible
    mapped_headers = []
    for h in headers:
        mapped = HEADER_ALIASES.get(h, h)
        # avoid duplicate mapped header names; if duplicate, append original index
        if mapped in mapped_headers:
            # make a unique name to preserve the column
            suffix = str(mapped_headers.count(mapped))
            mapped = f"{mapped}_{suffix}"
        mapped_headers.append(mapped)

    headers = mapped_headers
    # Do not strictly require canonical column names here; allow position-based mapping.

    # data rows are those after the header row
    data_rows = all_rows[header_idx + 1 :]

    for i, raw in enumerate(data_rows, start=1):
        # align row length with headers
        row = {}
        for j, h in enumerate(headers):
            val = raw[j] if j < len(raw) else ''
            row[h] = val
        rows.append((i, row))

    return rows


def validate_row(idx, row):
    errors = []

    keys = list(row.keys())

    def find_key_contains(tokens):
        for k in keys:
            kl = k.lower()
            for t in tokens:
                if t in kl:
                    return k
        return None

    # locate id, name, value similarly to transform_row
    id_key = 'id' if 'id' in row else find_key_contains(['customer', 'id', 'userid'])
    if id_key is None and len(keys) >= 1:
        id_key = keys[0]

    name_key = 'name' if 'name' in row else None
    first_key = find_key_contains(['first', 'given'])
    last_key = find_key_contains(['last', 'surname', 'family'])

    # extract raw values
    id_raw = str(row.get(id_key, '')).strip() if id_key else ''
    # if id is not integer, try index-like column as fallback
    if id_raw == '' or not id_raw.isdigit():
        index_key = find_key_contains(['index', 'no', 'num'])
        if index_key:
            idx_try = str(row.get(index_key, '')).strip()
            if idx_try.isdigit():
                id_raw = idx_try
    if name_key is None and first_key and last_key:
        name_raw = f"{str(row.get(first_key,''))} {str(row.get(last_key,''))}".strip()
    else:
        if name_key is None and len(keys) >= 2:
            name_key = keys[1]
        name_raw = str(row.get(name_key or '', '')).strip()

    # determine if we have an explicit numeric-like column
    numeric_key = find_key_contains(['amount', 'balance', 'price', 'total'])
    if 'value' in row:
        value_key = 'value'
        value_expected_numeric = True
    elif numeric_key:
        value_key = numeric_key
        value_expected_numeric = True
    else:
        value_key = keys[2] if len(keys) >= 3 else None
        value_expected_numeric = False

    value_raw = str(row.get(value_key, '')).strip() if value_key else ''

    # validate id: accept any non-empty id (allow alphanumeric ids)
    if not id_raw:
        errors.append('id empty')

    # validate name
    if not name_raw:
        errors.append('name empty')

    # validate value
    try:
        if value_raw == '':
            val = 0.0
        else:
            val = float(value_raw)
        if val < 0:
            errors.append('value negative')
    except Exception:
        # relax rule: treat non-numeric values as 0.0 instead of failing
        val = 0.0

    return errors


def transform_row(row):
    # Dynamic transform: prefer canonical names if present, otherwise infer by heuristics.
    keys = list(row.keys())

    def find_key_contains(tokens):
        for k in keys:
            kl = k.lower()
            for t in tokens:
                if t in kl:
                    return k
        return None

    # id: prefer explicit 'id' or headers containing 'id' or 'customer'
    id_key = 'id' if 'id' in row else find_key_contains(['customer', 'id', 'userid'])
    if id_key is None and len(keys) >= 1:
        id_key = keys[0]

    # name: prefer 'name', else combine first/last if available, else positional
    name_key = 'name' if 'name' in row else None
    first_key = find_key_contains(['first', 'given'])
    last_key = find_key_contains(['last', 'surname', 'family'])
    if name_key is None and first_key and last_key:
        first = str(row.get(first_key, '')).strip()
        last = str(row.get(last_key, '')).strip()
        name_raw = f"{first} {last}".strip()
    else:
        if name_key is None and len(keys) >= 2:
            name_key = keys[1]
        name_raw = str(row.get(name_key or '', '')).strip()

    # value: prefer known numeric-like headers
    value_key = 'value' if 'value' in row else find_key_contains(['amount', 'balance', 'price', 'total'])
    if value_key is None and len(keys) >= 3:
        value_key = keys[2]

    id_raw = str(row.get(id_key, '')).strip() if id_key else ''
    # if id is not integer, try index-like column as fallback
    if id_raw == '' or not id_raw.isdigit():
        index_key = find_key_contains(['index', 'no', 'num'])
        if index_key:
            idx_try = str(row.get(index_key, '')).strip()
            if idx_try.isdigit():
                id_raw = idx_try

    value_raw = str(row.get(value_key, '')).strip() if value_key else ''

    # safe conversions
    try:
        id_val = int(id_raw) if id_raw != '' else 0
    except Exception:
        # if id not integer, leave 0
        id_val = 0

    try:
        value_val = float(value_raw) if value_raw not in ('', None) else 0.0
    except Exception:
        value_val = 0.0

    # Return all columns from the row, with special handling for id/name/value
    result = {}
    for k, v in row.items():
        # Use computed values for id, name if we identified them
        if k == id_key or k == 'id':
            result['id'] = id_val
        elif k in (first_key, last_key) and name_key is None:
            # first/last already combined into name_raw
            if 'name' not in result:
                result['name'] = name_raw.title() if name_raw else ''
        elif k == name_key or k == 'name':
            result['name'] = name_raw.title() if name_raw else ''
        elif k == value_key or k == 'value':
            result['value'] = value_val
        else:
            # preserve all other columns as-is
            result[k] = str(v).strip()
    
    # Ensure id, name, value exist even if not in original columns
    if 'id' not in result:
        result['id'] = id_val
    if 'name' not in result:
        result['name'] = name_raw.title() if name_raw else ''
    if 'value' not in result:
        result['value'] = value_val
    
    return result


def process_row_batch(batch):
    """Process a batch of rows (validation + transformation) in parallel.
    
    Args:
        batch: List of (idx, row) tuples
        
    Returns:
        Tuple of (valid_rows, invalid_count, error_messages)
    """
    valid = []
    invalid_count = 0
    error_messages = []
    
    for idx, row in batch:
        errs = validate_row(idx, row)
        if errs:
            invalid_count += 1
            error_messages.append(f"Row {idx} invalid: {errs}")
        else:
            valid.append(transform_row(row))
    
    return valid, invalid_count, error_messages


def write_output_text(valid_rows, invalid_count, elapsed_seconds, output_file):
    """Write output in text format."""
    now = datetime.utcnow().isoformat() + 'Z'
    header = f"Run at {now} - processed={len(valid_rows)} invalid={invalid_count} - time={elapsed_seconds:.2f}s\n"
    lines = [header, '-' * 60 + '\n']
    
    # Determine all column keys from the first row
    if valid_rows:
        all_keys = list(valid_rows[0].keys())
        # Write column header
        lines.append(' | '.join(all_keys) + '\n')
        lines.append('-' * 60 + '\n')
        
        # Write each row
        for r in valid_rows:
            values = []
            for k in all_keys:
                v = r.get(k, '')
                # Format numbers nicely
                if isinstance(v, float):
                    values.append(f"{v:.2f}")
                elif isinstance(v, int):
                    values.append(str(v))
                else:
                    values.append(str(v))
            lines.append(' | '.join(values) + '\n')
    
    lines.append('-' * 60 + '\n')
    lines.append(f"Summary: {len(valid_rows)} valid, {invalid_count} invalid.\n\n")

    # Append to output file (create if not exist)
    with open(output_file, 'a', encoding='utf-8') as f:
        f.writelines(lines)


def write_output_csv(valid_rows, invalid_count, elapsed_seconds, output_file):
    """Write output in CSV format."""
    if not valid_rows:
        print("No valid rows to write")
        return
    
    all_keys = list(valid_rows[0].keys())
    
    with open(output_file, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=all_keys)
        writer.writeheader()
        writer.writerows(valid_rows)
    
    # Write summary to stderr
    print(f"Summary: {len(valid_rows)} valid, {invalid_count} invalid, time={elapsed_seconds:.2f}s", file=sys.stderr)


def write_output_json(valid_rows, invalid_count, elapsed_seconds, output_file):
    """Write output in JSON format."""
    now = datetime.utcnow().isoformat() + 'Z'
    output_data = {
        'metadata': {
            'timestamp': now,
            'processed': len(valid_rows),
            'invalid': invalid_count,
            'elapsed_seconds': round(elapsed_seconds, 2)
        },
        'data': valid_rows
    }
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)


def write_output(valid_rows, invalid_count, elapsed_seconds, output_format='text'):
    """Write output in the specified format."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    
    # Determine output file based on format
    if output_format == 'csv':
        output_file = OUTPUT_DIR / 'results.csv'
        write_output_csv(valid_rows, invalid_count, elapsed_seconds, output_file)
    elif output_format == 'json':
        output_file = OUTPUT_DIR / 'results.json'
        write_output_json(valid_rows, invalid_count, elapsed_seconds, output_file)
    else:  # text
        output_file = OUTPUT_DIR / 'results.txt'
        write_output_text(valid_rows, invalid_count, elapsed_seconds, output_file)
    
    return output_file


def main():
    # Parse command-line arguments
    parser = argparse.ArgumentParser(
        description='ETL pipeline with parallel processing',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Output Formats:
  text    - Human-readable text format (default)
  csv     - CSV format for data analysis
  json    - JSON format with metadata

Examples:
  python etl.py
  python etl.py --format csv
  python etl.py --format json --input data/customers-2000000.csv
  python etl.py -f json -i data/sample.csv
        '''
    )
    parser.add_argument(
        '-f', '--format',
        choices=['text', 'csv', 'json'],
        default='text',
        help='Output format (default: text)'
    )
    parser.add_argument(
        '-i', '--input',
        type=str,
        help='Input CSV file path (default: first CSV in data directory)'
    )
    
    args = parser.parse_args()
    
    start_time = datetime.utcnow()
    
    # Determine input file
    if args.input:
        input_csv = Path(args.input)
        if not input_csv.exists():
            print(f'Input file not found: {input_csv}', file=sys.stderr)
            sys.exit(2)
    else:
        # pick first csv in data dir by default
        if not DATA_DIR.exists():
            print('No data directory found:', DATA_DIR, file=sys.stderr)
            sys.exit(2)

        csv_files = sorted(DATA_DIR.glob('*.csv'))
        if not csv_files:
            print('No CSV files found in', DATA_DIR, file=sys.stderr)
            sys.exit(2)

        input_csv = csv_files[0]
    
    print(f'Processing: {input_csv} (output format: {args.format})')

    try:
        raw_rows = read_csv(input_csv)
    except Exception as e:
        print('Failed to read CSV:', e, file=sys.stderr)
        sys.exit(3)

    # Determine optimal number of workers (default to CPU count)
    num_workers = max(1, multiprocessing.cpu_count() - 1)
    batch_size = max(1000, len(raw_rows) // (num_workers * 4))  # Adaptive batch size
    
    print(f"Processing {len(raw_rows)} rows with {num_workers} workers (batch size: {batch_size})")
    
    # Split rows into batches for parallel processing
    batches = []
    for i in range(0, len(raw_rows), batch_size):
        batches.append(raw_rows[i:i + batch_size])
    
    valid = []
    invalid_count = 0
    
    # Process batches in parallel
    if len(batches) > 1 and num_workers > 1:
        with ProcessPoolExecutor(max_workers=num_workers) as executor:
            # Submit all batches for parallel processing
            future_to_batch = {executor.submit(process_row_batch, batch): i 
                              for i, batch in enumerate(batches)}
            
            # Collect results as they complete
            batch_results = {}
            for future in as_completed(future_to_batch):
                batch_idx = future_to_batch[future]
                try:
                    batch_valid, batch_invalid, error_msgs = future.result()
                    batch_results[batch_idx] = (batch_valid, batch_invalid, error_msgs)
                except Exception as e:
                    print(f"Batch {batch_idx} failed: {e}", file=sys.stderr)
                    batch_results[batch_idx] = ([], len(batches[batch_idx]), [f"Batch error: {e}"])
            
            # Combine results in original order
            for batch_idx in sorted(batch_results.keys()):
                batch_valid, batch_invalid, error_msgs = batch_results[batch_idx]
                valid.extend(batch_valid)
                invalid_count += batch_invalid
                for msg in error_msgs:
                    print(msg)
    else:
        # Sequential processing for small datasets or single worker
        print("Using sequential processing (dataset too small or single worker)")
        for idx, row in raw_rows:
            errs = validate_row(idx, row)
            if errs:
                invalid_count += 1
                print(f"Row {idx} invalid: {errs}")
                continue
            valid.append(transform_row(row))
    
    end_time = datetime.utcnow()
    elapsed_seconds = (end_time - start_time).total_seconds()
    
    output_file = write_output(valid, invalid_count, elapsed_seconds, args.format)
    print(f"Done. Valid={len(valid)} Invalid={invalid_count}. Time={elapsed_seconds:.2f}s. Output: {output_file}")


if __name__ == '__main__':
    main()
