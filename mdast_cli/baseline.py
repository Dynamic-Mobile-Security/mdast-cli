"""Optional, per-scan Android comparison reference."""
import argparse
import os
from pathlib import Path

from mdast_cli.helpers.helpers import check_app_md5


def parse_baseline(value):
    kind, separator, reference = value.partition(':')
    if kind == 'scan' and separator and len(reference) <= 10 and reference.isascii() and reference.isdecimal():
        if 0 < int(reference) <= 2147483647:
            return 'scan', str(int(reference))
    if kind == 'file' and separator and reference and Path(reference).suffix.lower() == '.apk':
        if os.path.isfile(reference):
            return 'file', reference
    raise argparse.ArgumentTypeError('expected scan:<positive scan ID> or file:<existing Android APK>')


def prepare_baseline(baseline, ensure_uploaded):
    if baseline is None:
        return {}
    kind, reference = baseline
    if kind == 'scan':
        return {'comparison_baseline': f'scan:{reference}'}
    digest = check_app_md5(reference).lower()
    record = ensure_uploaded(reference, digest)
    if not isinstance(record, dict) or not record.get('id') or str(record.get('md5', '')).lower() != digest:
        raise ValueError('The server did not confirm the baseline APK digest')
    return {'comparison_baseline': f'md5:{digest}'}


def check_baseline_ack(created_scan, options):
    if options and created_scan.get('comparison_baseline') != options['comparison_baseline']:
        raise ValueError('The server did not confirm the requested baseline; the scan has not been started')
