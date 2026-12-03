"""Tests for which files and folders a validation visits."""

import json
import pathlib
from collections.abc import Sequence

import pytest
from bidsschematools.types.namespace import Namespace

from bids_validator.checks.walk import (
    DEFAULT_IGNORES,
    dataset_path,
    is_plain_folder,
    iter_contexts,
    unvisited_paths,
)
from bids_validator.context import Dataset
from bids_validator.types.files import FileTree

from ..helpers import build


def visited(
    root: pathlib.Path, schema: Namespace, paths: Sequence[str | pathlib.PurePath] | None = None
) -> list[str]:
    """The relative path of every context the walk yields, in order."""
    tree = FileTree.read_from_filesystem(str(root))
    return [
        context.file.relative_path for context in iter_contexts(Dataset(tree, schema), paths=paths)
    ]


def test_files_and_folders_are_visited_files_first(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """Each folder's files come before its subfolders, as in the reference."""
    build(tmp_path, 'README', 'sub-01/anat/sub-01_T1w.nii.gz')
    paths = visited(tmp_path, schema)
    assert paths.index('README') < paths.index('sub-01/')
    assert paths.index('sub-01/') < paths.index('sub-01/anat/')
    assert paths.index('sub-01/anat/') < paths.index('sub-01/anat/sub-01_T1w.nii.gz')


@pytest.mark.parametrize(
    ('relpath', 'is_visited'),
    [
        ('code/run.py', False),  # the reference's top-level ignores
        ('sourcedata/raw.dcm', False),
        ('stimuli/face.png', False),
        ('log/run.txt', False),
        ('doc/notes.md', False),
        ('derivatives/x/file.txt', False),
        ('sub-01/log/run.txt', True),  # anchored at the root: deeper ones are checked
        ('sub-01/code/run.py', True),
        ('.DS_Store', False),  # hidden files at every level
        ('sub-01/.DS_Store', False),
        ('.git/config', False),
    ],
)
def test_ignores(
    tmp_path: pathlib.Path, schema: Namespace, relpath: str, is_visited: bool
) -> None:
    build(tmp_path, relpath)
    assert (relpath in visited(tmp_path, schema)) is is_visited


def test_default_ignores_are_the_reference_list() -> None:
    assert DEFAULT_IGNORES == (
        '/sourcedata/',
        '/derivatives/',
        '/code/',
        '/stimuli/',
        '/log/',
        '/doc/',
    )


def test_bidsignore_is_visited_and_applied(tmp_path: pathlib.Path, schema: Namespace) -> None:
    build(tmp_path, 'extras/notes.txt')
    (tmp_path / '.bidsignore').write_text('extras/\n')
    paths = visited(tmp_path, schema)
    assert '.bidsignore' in paths
    assert 'extras/' not in paths
    assert 'extras/notes.txt' not in paths


def test_a_directory_recording_is_one_unit(tmp_path: pathlib.Path, schema: Namespace) -> None:
    build(tmp_path, 'sub-01/meg/sub-01_task-rest_meg.ds/BadChannels')
    paths = visited(tmp_path, schema)
    assert 'sub-01/meg/sub-01_task-rest_meg.ds/' in paths
    assert 'sub-01/meg/sub-01_task-rest_meg.ds/BadChannels' not in paths


def test_a_folder_named_like_a_file_is_one_unit(tmp_path: pathlib.Path, schema: Namespace) -> None:
    """The schema's bare ``/`` extension: ``x-1_y/`` is a file-like folder, not walked."""
    build(tmp_path, 'sub-01/log/20200910-165242_a0c5/fmriprep.toml')
    paths = visited(tmp_path, schema)
    assert 'sub-01/log/20200910-165242_a0c5/' in paths
    assert 'sub-01/log/20200910-165242_a0c5/fmriprep.toml' not in paths


def test_an_ordinary_folder_with_a_recording_extension_is_walked(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """``old.ds`` has no entities, so it is just a folder."""
    build(tmp_path, 'sub-01/meg/old.ds/file.txt')
    assert 'sub-01/meg/old.ds/file.txt' in visited(tmp_path, schema)


def test_opaque_folders_are_visited_but_not_walked(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """``logs`` and ``docs`` are opaque in ``rules.directories``."""
    build(tmp_path, 'logs/run.txt', 'docs/guide.md')
    paths = visited(tmp_path, schema)
    assert 'logs/' in paths
    assert 'docs/' in paths
    assert 'logs/run.txt' not in paths
    assert 'docs/guide.md' not in paths


def test_a_raw_dataset_skips_nested_derivatives(tmp_path: pathlib.Path, schema: Namespace) -> None:
    build(tmp_path, 'sub-01/derivatives/x.txt')
    paths = visited(tmp_path, schema)
    assert 'sub-01/derivatives/' not in paths
    assert 'sub-01/derivatives/x.txt' not in paths


def test_a_derivative_dataset_walks_its_own_folders(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    build(tmp_path, 'sub-01/anat/sub-01_desc-x_T1w.nii.gz')
    (tmp_path / 'dataset_description.json').write_text(
        json.dumps({'Name': 'd', 'BIDSVersion': '1.11.1', 'DatasetType': 'derivative'})
    )
    assert 'sub-01/anat/sub-01_desc-x_T1w.nii.gz' in visited(tmp_path, schema)


def test_is_plain_folder_tells_folders_from_recordings(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    build(tmp_path, 'sub-01/meg/sub-01_task-rest_meg.ds/BadChannels')
    tree = FileTree.read_from_filesystem(str(tmp_path))
    contexts = {c.file.relative_path: c for c in iter_contexts(Dataset(tree, schema))}
    assert is_plain_folder(contexts['sub-01/meg/'])
    assert not is_plain_folder(contexts['sub-01/meg/sub-01_task-rest_meg.ds/'])
    assert not is_plain_folder(contexts['dataset_description.json'])


def test_each_context_knows_its_subject(tmp_path: pathlib.Path, schema: Namespace) -> None:
    build(tmp_path, 'sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz')
    tree = FileTree.read_from_filesystem(str(tmp_path))
    contexts = {c.file.relative_path: c for c in iter_contexts(Dataset(tree, schema))}
    image = contexts['sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz']
    assert image.subject is not None
    assert image.subject.sessions.ses_dirs == ['ses-1']
    assert contexts['dataset_description.json'].subject is None


# Limiting the walk to some files and folders (``paths``).

SOME_FILES = (
    'README',
    'sub-01/anat/sub-01_T1w.nii.gz',
    'sub-01/func/sub-01_task-rest_bold.nii.gz',
    'sub-02/anat/sub-02_T1w.nii.gz',
)


def test_one_file_is_visited_alone(tmp_path: pathlib.Path, schema: Namespace) -> None:
    build(tmp_path, *SOME_FILES)
    assert visited(tmp_path, schema, ['sub-01/anat/sub-01_T1w.nii.gz']) == [
        'sub-01/anat/sub-01_T1w.nii.gz'
    ]


def test_a_folder_brings_itself_and_everything_below_it(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """In the order of a full walk, so the findings come out in the same order."""
    build(tmp_path, *SOME_FILES)
    full = visited(tmp_path, schema)
    assert visited(tmp_path, schema, ['sub-01']) == [p for p in full if p.startswith('sub-01/')]


def test_several_paths_are_visited_once_each_in_walk_order(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """A file inside a folder also asked for is not visited twice.

    The order is the full walk's, which is the order the file system lists folders in
    (sorted on macOS, not on Linux), so it is compared with the full walk, not written out.
    """
    build(tmp_path, *SOME_FILES)
    asked = ['sub-02/anat/sub-02_T1w.nii.gz', 'sub-01/anat', 'sub-01/anat/sub-01_T1w.nii.gz']
    expected = {'sub-01/anat/', 'sub-01/anat/sub-01_T1w.nii.gz', 'sub-02/anat/sub-02_T1w.nii.gz'}
    assert visited(tmp_path, schema, asked) == [
        path for path in visited(tmp_path, schema) if path in expected
    ]


@pytest.mark.parametrize('root', ['', '.', pathlib.PurePath('.')])
def test_the_root_means_everything(tmp_path: pathlib.Path, schema: Namespace, root: str) -> None:
    build(tmp_path, *SOME_FILES)
    assert visited(tmp_path, schema, [root]) == visited(tmp_path, schema)


@pytest.mark.parametrize(
    'spelling',
    ['sub-01/anat', 'sub-01/anat/', './sub-01/anat', pathlib.PurePosixPath('sub-01', 'anat')],
)
def test_paths_can_be_spelled_several_ways(
    tmp_path: pathlib.Path, schema: Namespace, spelling: str
) -> None:
    build(tmp_path, *SOME_FILES)
    assert dataset_path(spelling) == 'sub-01/anat'
    assert visited(tmp_path, schema, [spelling])[0] == 'sub-01/anat/'


def test_a_file_checked_alone_knows_its_subject(tmp_path: pathlib.Path, schema: Namespace) -> None:
    """The context is the one a full walk builds, subject and sessions included."""
    image = 'sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz'
    build(tmp_path, image)
    tree = FileTree.read_from_filesystem(str(tmp_path))
    (context,) = iter_contexts(Dataset(tree, schema), paths=[image])
    assert context.subject is not None
    assert context.subject.sessions.ses_dirs == ['ses-1']


def test_a_path_not_in_the_dataset_is_refused_at_once(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """Refused by the call itself, before anything is visited."""
    build(tmp_path, *SOME_FILES)
    tree = FileTree.read_from_filesystem(str(tmp_path))
    with pytest.raises(FileNotFoundError, match='sub-03/anat'):
        iter_contexts(Dataset(tree, schema), paths=['sub-01', 'sub-03/anat'])


@pytest.mark.parametrize(
    'relpath',
    [
        'sourcedata/raw.dcm',  # ignored by default
        'sub-01/.DS_Store',  # hidden
        'extras/notes.txt',  # in .bidsignore
        'extras/',
        'sub-01/meg/sub-01_task-rest_meg.ds/BadChannels',  # inside a directory recording
        'logs/run.txt',  # inside an opaque folder
        'sub-01/derivatives/x.txt',  # a raw dataset's derivatives
    ],
)
def test_a_path_a_validation_never_visits_is_not_visited_alone(
    tmp_path: pathlib.Path, schema: Namespace, relpath: str
) -> None:
    """Asking for it does not change what is visited, and ``unvisited_paths`` names it."""
    build(tmp_path, 'extras/notes.txt', relpath)
    (tmp_path / '.bidsignore').write_text('extras/\n')
    assert visited(tmp_path, schema, [relpath]) == []
    tree = FileTree.read_from_filesystem(str(tmp_path))
    assert unvisited_paths(Dataset(tree, schema), [relpath]) == [dataset_path(relpath)]


def test_unvisited_paths_leaves_out_what_is_visited(
    tmp_path: pathlib.Path, schema: Namespace
) -> None:
    """The root, a folder, a file and a directory recording are all visited."""
    build(tmp_path, *SOME_FILES, 'sourcedata/raw.dcm', 'sub-01/meg/sub-01_task-x_meg.ds/')
    tree = FileTree.read_from_filesystem(str(tmp_path))
    asked = ['.', 'sub-01', 'README', 'sourcedata/raw.dcm', 'sub-01/meg/sub-01_task-x_meg.ds/']
    assert unvisited_paths(Dataset(tree, schema), asked) == ['sourcedata/raw.dcm']
