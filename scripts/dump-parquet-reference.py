# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Emit canonical schema and values; FLOAT values use exact hexadecimal bits."""
import argparse
import json
from pathlib import Path
from parquet_fixture_tools import dump_reference

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('file', type=Path)
parser.add_argument('--columns', nargs='+')
filters = parser.add_mutually_exclusive_group()
filters.add_argument('--float-gt-bits', type=lambda x: int(x, 16))
filters.add_argument('--int-gt', type=int)
args = parser.parse_args()
print(json.dumps(dump_reference(args.file, args.columns, args.float_gt_bits, args.int_gt),
                 indent=2, sort_keys=True, allow_nan=False))
