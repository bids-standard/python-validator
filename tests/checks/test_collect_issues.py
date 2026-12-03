"""Tests for running every check in one walk."""

import pathlib

import pytest
from bidsschematools.types.namespace import Namespace

from bids_validator import context as context_module
from bids_validator.checks import DATASET_CHECKS, FILE_CHECKS, FOLDER_CHECKS, collect_issues
from bids_validator.checks.filenames import filename_issues, folder_issues
from bids_validator.checks.inheritance import inheritance_issues
from bids_validator.checks.integrity import dataset_integrity_issues, integrity_issues
from bids_validator.checks.rules import rule_issues
from bids_validator.context import Context
from bids_validator.issues import Issue
from bids_validator.types.files import FileTree

from ..helpers import build, clean_dataset, findings, write


def test_the_order_of_the_checks() -> None:
    """Reading problems first, then the name, then the schema rules: the reference order."""
    assert DATASET_CHECKS == (dataset_integrity_issues,)
    assert FOLDER_CHECKS == (folder_issues,)
    assert FILE_CHECKS == (integrity_issues, inheritance_issues, filename_issues, rule_issues)


def test_one_walk_reports_what_each_check_reports(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """Running the checks together loses nothing and adds nothing."""
    build(
        tmp_path,
        'sub-01/anat/sub-01_T1w.nii.gz',
        'sub-01/anat/sub-01_T1w.nii',  # DUPLICATE_FILES (a rule)
        'sub-01/func/sub-01_bold.nii.gz',  # MISSING_REQUIRED_ENTITY (a filename check)
        'sub-01/foo/',  # NOT_INCLUDED (a folder check)
    )  # empty images: EMPTY_FILE and NIFTI_HEADER_UNREADABLE (integrity)
    together = sorted(findings(tmp_path, schema))
    apart = sorted(
        finding
        for check in FOLDER_CHECKS + FILE_CHECKS
        for finding in findings(tmp_path, schema, check)
    )
    assert together == apart
    codes = {code for code, _ in together}
    assert {'MISSING_REQUIRED_ENTITY', 'DUPLICATE_FILES', 'EMPTY_FILE', 'NOT_INCLUDED'} <= codes


def test_folders_get_the_folder_checks_and_files_the_file_checks(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """A plain folder is never given to a file check; a directory recording is a file."""
    build(tmp_path, 'sub-01/foo/', 'sub-01/meg/sub-01_task-x_meg.ds/x.meg4')
    tree = FileTree.read_from_filesystem(str(tmp_path))
    seen: list[str] = []

    def record(context: Context) -> list[Issue]:
        seen.append(context.file.relative_path)
        return []

    collect_issues(tree, schema, dataset_checks=(), folder_checks=(), file_checks=(record,))
    assert 'sub-01/meg/sub-01_task-x_meg.ds/' in seen
    assert 'sub-01/foo/' not in seen
    assert 'sub-01/' not in seen


def test_each_file_s_inheritance_chain_is_found_once(
    tmp_path: pathlib.Path, schema: Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checks that need the JSON files a file inherits from share one search."""
    write(
        tmp_path,
        {
            'task-rest_bold.json': {'TaskName': 'rest', 'RepetitionTime': 2},
            'sub-01/func/sub-01_task-rest_bold.json': {'RepetitionTime': 3},
            'sub-01/func/sub-01_task-rest_bold.nii.gz': b'',
        },
    )
    searched: list[str] = []
    search = context_module._sidecar_files

    def counted_search(file: FileTree) -> tuple[FileTree, ...]:
        searched.append(file.relative_path)
        return search(file)

    monkeypatch.setattr(context_module, '_sidecar_files', counted_search)
    issues = collect_issues(FileTree.read_from_filesystem(str(tmp_path)), schema)
    assert 'SIDECAR_FIELD_OVERRIDE' in {issue.code for issue in issues}  # the chain was read
    assert 'sub-01/func/sub-01_task-rest_bold.nii.gz' in searched
    assert len(searched) == len(set(searched))


def test_dataset_checks_come_first(tmp_path: pathlib.Path, schema: Namespace) -> None:
    build(tmp_path, 'sub-01/notes.txt')
    (tmp_path / 'dataset_description.json').unlink()
    issues = collect_issues(FileTree.read_from_filesystem(str(tmp_path)), schema)
    assert issues.issues[0].code == 'MISSING_DATASET_DESCRIPTION'


def test_a_clean_dataset_is_clean(tmp_path: pathlib.Path, schema: Namespace) -> None:
    """The dataset the CLI tests use has no finding at all."""
    assert findings(clean_dataset(tmp_path), schema) == []


# Checking some files and folders (``paths``).


def broken_files(root: pathlib.Path) -> FileTree:
    """A dataset with findings on several files and folders, none shared between them."""
    build(
        root,
        'sub-01/anat/sub-01_T1w.nii.gz',  # empty: EMPTY_FILE, NIFTI_HEADER_UNREADABLE
        'sub-01/func/sub-01_bold.nii.gz',  # MISSING_REQUIRED_ENTITY, and the above
        'sub-01/foo/',  # NOT_INCLUDED (a folder)
        'sub-02/anat/sub-01_T1w.nii.gz',  # INVALID_LOCATION
        'sub-02/notes.txt',  # NOT_INCLUDED
    )
    return FileTree.read_from_filesystem(str(root))


def test_a_file_alone_gets_the_findings_a_full_validation_gives_it(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    tree = broken_files(tmp_path)
    full = collect_issues(tree, schema)
    for path in ('sub-01/func/sub-01_bold.nii.gz', 'sub-02/notes.txt', 'dataset_description.json'):
        alone = collect_issues(tree, schema, paths=[path])
        assert alone.issues == [issue for issue in full if issue.location == path]
    assert collect_issues(tree, schema, paths=['sub-01/func/sub-01_bold.nii.gz'])


def test_a_folder_gets_the_findings_of_everything_in_it(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    tree = broken_files(tmp_path)
    full = collect_issues(tree, schema)
    in_sub_01 = collect_issues(tree, schema, paths=['sub-01'])
    assert in_sub_01.issues == [i for i in full if (i.location or '').startswith('sub-01/')]
    assert {'NOT_INCLUDED', 'MISSING_REQUIRED_ENTITY'} <= {i.code for i in in_sub_01}


def test_the_dataset_checks_run_only_for_the_whole_dataset(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """Checking one file says nothing about the dataset; checking the root does."""
    broken_files(tmp_path)
    (tmp_path / 'dataset_description.json').unlink()
    tree = FileTree.read_from_filesystem(str(tmp_path))
    missing = 'MISSING_DATASET_DESCRIPTION'
    assert missing not in {i.code for i in collect_issues(tree, schema, paths=['sub-01'])}
    assert missing in {i.code for i in collect_issues(tree, schema, paths=['.'])}
    assert collect_issues(tree, schema, paths=['.']).issues == collect_issues(tree, schema).issues


def test_a_value_in_a_shared_sidecar_is_reported_by_each_file_checked_alone(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """The one difference from a full validation, which reports it once per dataset."""
    runs = [f'sub-01/func/sub-01_task-rest_run-{run}_bold.nii.gz' for run in (1, 2)]
    write(tmp_path, {'task-rest_bold.json': {'TaskName': 'rest', 'RepetitionTime': 'two'}})
    build(tmp_path, *runs)
    tree = FileTree.read_from_filesystem(str(tmp_path))
    wrong = ('JSON_SCHEMA_VALIDATION_ERROR', 'task-rest_bold.json')

    assert findings(tmp_path, schema).count(wrong) == 1
    for run in runs:
        alone = collect_issues(tree, schema, paths=[run])
        assert [(i.code, i.location) for i in alone].count(wrong) == 1


def test_a_path_not_in_the_dataset_is_refused_before_any_check(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    tree = broken_files(tmp_path)
    ran: list[str] = []

    def record(context: Context) -> list[Issue]:
        ran.append(context.file.relative_path)
        return []

    with pytest.raises(FileNotFoundError, match='sub-09'):
        collect_issues(tree, schema, paths=['sub-01', 'sub-09'], file_checks=(record,))
    assert ran == []
