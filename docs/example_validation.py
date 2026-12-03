"""Runnable example: validate a dataset or some of its files, or see each filename code.

Three modes:

* No argument: build a small dataset in a temporary directory that contains one
  deliberately broken file name per filename code, run only the name checks (of files
  and folders) on it, and print the findings.
* With a path: run every check on your own dataset.
* With a path and more paths after it: run every check on only those files and folders
  of your dataset (relative to its root), each exactly as a full validation checks it.

Usage
-----
    python docs/example_validation.py                    # generated filename demo
    python docs/example_validation.py /path/to/dataset   # every check, your own data
    python docs/example_validation.py /path/to/dataset sub-01/anat sub-02/func/x.nii.gz
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from bidsschematools.schema import load_schema

from bids_validator.checks import collect_issues
from bids_validator.checks.filenames import filename_issues, folder_issues
from bids_validator.checks.walk import unvisited_paths
from bids_validator.context import Dataset
from bids_validator.issues import DatasetIssues, Severity
from bids_validator.types.files import FileTree

# Correctly named files. None of these produce a filename finding.
VALID_FILES = (
    'README',
    'sub-01/anat/sub-01_T1w.nii.gz',
    'sub-01/func/sub-01_task-rest_bold.nii.gz',
)

# One broken file per filename code, with the code each one is expected to raise.
BROKEN_FILES = {
    'sub-01/notes.txt': 'NOT_INCLUDED',
    'sub-01/anat/sub-01_T1w.txt': 'EXTENSION_MISMATCH',
    'sub-01/func/sub-01_bold.nii.gz': 'MISSING_REQUIRED_ENTITY',
    'sub-01/anat/sub-01_acq-_T1w.nii.gz': 'ENTITY_WITH_NO_LABEL',
    'sub-01/anat/sub-01_acq-a!b_T1w.nii.gz': 'INVALID_ENTITY_LABEL',
    'sub-01/anat/sub-01_dir-AP_T1w.nii.gz': 'ENTITY_NOT_IN_RULE',
    'sub-01/anat/acq-x_sub-01_T1w.nii.gz': 'FILENAME_MISMATCH',
    'sub-01/func/sub-01_T1w.nii.gz': 'DATATYPE_MISMATCH',
    'sub-01/sub-01_T1w.nii.gz': 'MISSING_DATATYPE',
    'sub-02/anat/sub-01_T1w.nii.gz': 'INVALID_LOCATION',
    'sub-01/sub-01_channels.tsv': 'ALL_FILENAME_RULES_HAVE_ISSUES',
}


def build_dataset(root: Path) -> Path:
    """Create the example dataset under ``root``."""
    (root / 'dataset_description.json').write_text(
        json.dumps({'Name': 'filename example', 'BIDSVersion': '1.11.1'})
    )
    for relpath in (*VALID_FILES, *BROKEN_FILES):
        path = root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'')
    return root


def report(root: Path, issues: DatasetIssues) -> None:
    """Print every finding of a validation."""
    errors = issues.by_severity(Severity.ERROR)
    warnings = issues.by_severity(Severity.WARNING)

    print(f'dataset: {root}')
    print(f'{len(issues)} finding(s): {len(errors)} error(s), {len(warnings)} warning(s)\n')
    for issue in issues:
        print(f'[{issue.severity.value}] {issue.code}')
        print(f'    file   : {issue.location or "(dataset)"}')
        print(f'    detail : {issue.message}')
        if issue.rule:
            print(f'    rule   : {issue.rule}')
    print(f'\nvalid: {"no, errors found" if issues.has_errors else "yes"}')


def run_demo() -> None:
    """Build the generated example dataset and run the filename checks on it."""
    with tempfile.TemporaryDirectory() as tmp:
        root = build_dataset(Path(tmp))
        print('Generated example: one broken file name per filename code.\n')
        for relpath, code in BROKEN_FILES.items():
            print(f'  {code:32} {relpath}')
        print()
        tree = FileTree.read_from_filesystem(str(root))
        names_only = collect_issues(
            tree,
            load_schema(),
            dataset_checks=(),
            folder_checks=(folder_issues,),
            file_checks=(filename_issues,),
        )
        report(root, names_only)


def validate_some(root: Path, paths: list[str]) -> None:
    """Run every check on some files and folders of a dataset, and say which were skipped."""
    tree = FileTree.read_from_filesystem(str(root))
    schema = load_schema()
    # Raises FileNotFoundError if the dataset does not have one of the paths.
    issues = collect_issues(tree, schema, paths=paths)
    # A path a full validation never visits (an ignored file, for example) gets no
    # findings: say so, rather than let it pass for a clean file.
    for path in unvisited_paths(Dataset(tree, schema), paths):
        print(f'not checked (a validation of the dataset does not visit it): {path}')
    report(root, issues)


def main(argv: list[str]) -> int:
    """Run the demo, or validate the dataset (or some of its paths) given as arguments."""
    if len(argv) > 1:
        validate_some(Path(argv[0]), argv[1:])
    elif argv:
        root = Path(argv[0])
        report(root, collect_issues(FileTree.read_from_filesystem(str(root)), load_schema()))
    else:
        run_demo()
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
