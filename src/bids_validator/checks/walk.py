"""Which files and folders a validation visits.

Every check works on one :class:`~bids_validator.context.Context` at a time. This
module decides which ones exist: it walks the dataset and yields a context for every
file and every folder that is not ignored, in the reference validator's order and
with its rules (``src/schema/walk.ts``, ``src/files/ignore.ts`` and
``src/validators/bids.ts`` in bids-validator):

* **Ignored, never visited:** the folders the reference ignores at the top of the
  dataset (:data:`DEFAULT_IGNORES`), hidden files and folders at every level
  (:data:`PRUNED`), and whatever the dataset's ``.bidsignore`` lists. ``.bidsignore``
  itself is visited.
* **Visited as one unit:** a directory recording, such as a CTF ``.ds`` folder. Its
  name has entities, a suffix, and an extension the schema spells with a trailing
  ``/``; it is checked like a file, and its vendor-named contents are not walked. The
  schema also lists a bare ``/`` (``objects.extensions.Directory``), so any folder
  named like a file, ``sub-01_xyz``, counts as one too, as in the reference.
* **Visited, not walked into:** an opaque folder (``rules.directories`` marks
  ``docs`` and ``logs`` opaque, for example).
* **Visited, then walked into:** every other folder.
* **A raw dataset's** ``derivatives`` folders are skipped wherever they are: a
  derivative is a separate dataset with separate rules. To check one, validate its
  own root.

The walk can also be limited to some files and folders (``paths``): it then visits
only those, and everything below a folder among them, each exactly as a full walk
visits it (the same subject, the same ignores). So a file checked on its own gets the
findings it gets in a full validation. A path a full walk never reaches (an ignored
file, a file inside a recording) is not visited either; :func:`unvisited_paths` names
such paths, so a caller who asked for one can say why it was not checked.
"""

# Lets type hints name classes that are only imported for type checkers (below).
from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from pathlib import PurePath
from typing import TYPE_CHECKING

import attrs
from bidsschematools.types.context import Subject

from ..bidsignore import Ignore, IgnoreMany
from ..context import Context, Dataset, FileParts, Sessions
from .schema_cache import once_per_schema

# Imported only for type hints; never imported when the program runs.
if TYPE_CHECKING:
    from bidsschematools.types.namespace import Namespace

    from ..bidsignore import HasMatch
    from ..types.files import FileTree

# The names other modules are meant to import from this one.
__all__ = [
    'BIDSIGNORE',
    'DEFAULT_IGNORES',
    'DERIVATIVES_DIR',
    'PRUNED',
    'build_ignore',
    'dataset_path',
    'is_plain_folder',
    'iter_contexts',
    'unvisited_paths',
]

# The reference validator's default "ignore" group: folders at the TOP of the dataset
# that BIDS does not constrain (the leading "/" anchors each pattern at the root).
DEFAULT_IGNORES = ('/sourcedata/', '/derivatives/', '/code/', '/stimuli/', '/log/', '/doc/')

# The reference validator's default "prune" group: hidden files and folders at every
# level (.git, .DS_Store, .datalad ...). Its exception, .bidsignore, is handled by name.
PRUNED = ('.**',)

# The dataset's own ignore list. It is visited (and checked) although it is hidden.
BIDSIGNORE = '.bidsignore'

# The folder a raw dataset keeps its derivative datasets in; skipped at any depth.
DERIVATIVES_DIR = 'derivatives'


def iter_contexts(
    dataset: Dataset,
    ignore: HasMatch | None = None,
    *,
    paths: Iterable[str | os.PathLike[str]] | None = None,
) -> Iterator[Context]:
    """Return a context for every file and folder a validation should look at.

    Parameters
    ----------
    dataset : Dataset
        The dataset, which pairs the file tree with the schema.
    ignore : HasMatch, optional
        The ignore matcher; :func:`build_ignore` by default.
    paths : iterable of str or path-like, optional
        Visit only these files and folders, and everything below a folder among them.
        Each is relative to the dataset root (``'sub-01/anat/sub-01_T1w.nii.gz'``,
        ``'sub-01'``); the root itself (``''`` or ``'.'``) means everything.

    Returns
    -------
    Iterator of Context
        One per visited file or folder, depth first, files before folders as in the
        reference validator. A folder's context has ``context.file.is_dir`` true; use
        :func:`is_plain_folder` to tell a plain folder from a directory recording.

    Raises
    ------
    FileNotFoundError
        If a path is not in the dataset. Raised by this call, before anything is
        visited.

    """
    # Not a generator itself, so that a wrong path is reported here, at the call, and
    # not at the first ``next()``.
    selection = None if paths is None else _Selection.of(dataset.tree, paths)
    if ignore is None:
        ignore = build_ignore(dataset.tree)
    kind = str(dataset.dataset_description.get('DatasetType'))
    opaque = _opaque_folders(dataset.schema).get(kind, frozenset())
    return _walk(dataset.tree, dataset, ignore, kind == 'raw', opaque, None, selection)


def dataset_path(path: str | os.PathLike[str]) -> str:
    """Return a path as the walk spells it: POSIX separators, no ``./``, no final ``/``.

    The dataset root is ``''``. ``'./sub-01/anat/'``, ``'sub-01/anat'`` and the same path
    written with backslashes on Windows all give ``'sub-01/anat'``.
    """
    posix = PurePath(path).as_posix()
    return '' if posix == '.' else posix


def unvisited_paths(dataset: Dataset, paths: Iterable[str | os.PathLike[str]]) -> list[str]:
    """Return the paths, among ``paths``, that a validation of the dataset never visits.

    Such a path exists, but is ignored (by default, by being hidden, or by
    ``.bidsignore``), or lies inside a directory recording, an opaque folder or a raw
    dataset's ``derivatives``. Asked for on its own, it gets no findings, and a caller
    should say why rather than report it as clean.

    Each path is tested by starting the walk for that path alone: a visited path is
    always the first context its own walk yields, so the walk stops there.

    Raises
    ------
    FileNotFoundError
        If a path is not in the dataset.

    """
    ignore = build_ignore(dataset.tree)
    return [
        dataset_path(path)
        for path in paths
        if dataset_path(path) and next(iter_contexts(dataset, ignore, paths=(path,)), None) is None
    ]


def build_ignore(tree: FileTree) -> IgnoreMany:
    """Build the ignore matcher: the reference defaults plus the dataset's .bidsignore."""
    ignores = [Ignore(list(DEFAULT_IGNORES + PRUNED))]
    bidsignore = tree.children.get(BIDSIGNORE)
    if bidsignore is not None:
        ignores.append(Ignore.from_file(bidsignore))
    return IgnoreMany(ignores)


def is_plain_folder(context: Context) -> bool:
    """Whether the context is a plain folder, as opposed to a file or a recording.

    A directory recording (``sub-01_task-x_meg.ds/``) is a folder on disk but a file
    to BIDS, so it is not a plain folder.
    """
    return context.file.is_dir and not _is_recording(context.file, context.schema)


def _walk(
    tree: FileTree,
    dataset: Dataset,
    ignore: HasMatch,
    raw: bool,
    opaque: frozenset[str],
    subject: Subject | None,
    selection: _Selection | None,
) -> Iterator[Context]:
    """Yield the contexts below ``tree``: its files first, then each folder and its contents.

    Each context carries the :class:`Subject` of the enclosing ``sub-*`` folder. With a
    ``selection``, only selected files and folders are yielded, and a folder is entered
    only if it is selected or leads to something selected; every decision about what
    is visited stays the same.
    """
    if subject is None and tree.name.startswith('sub-'):
        subject = Subject(Sessions(tree))

    children = list(tree.children.values())
    for child in children:
        if not child.is_dir and _is_visited(child, ignore) and _selects(selection, child):
            yield Context(child, dataset, subject)

    for child in children:
        if not child.is_dir or not _is_visited(child, ignore):
            continue
        if raw and child.name == DERIVATIVES_DIR:
            continue  # a separate dataset with separate rules
        if _selects(selection, child):
            yield Context(child, dataset, subject)
        elif selection is None or not selection.leads_to(child):
            continue  # nothing asked for is in this folder
        if _is_recording(child, dataset.schema):
            continue  # one unit: its own name is checked, its contents are not
        if child.parent is dataset.tree and child.name in opaque:
            continue  # BIDS does not constrain what is inside
        yield from _walk(child, dataset, ignore, raw, opaque, subject, selection)


@attrs.frozen
class _Selection:
    """The files and folders a validation was asked to check, and the folders above them.

    Both are dataset paths (:func:`dataset_path`): ``targets`` as asked, ``above`` every
    folder a target lies in, which the walk has to pass through to reach it.
    """

    targets: frozenset[str]
    above: frozenset[str]

    @classmethod
    def of(cls, tree: FileTree, paths: Iterable[str | os.PathLike[str]]) -> _Selection:
        """Read the paths asked for, refusing any that is not in the dataset."""
        targets = frozenset(dataset_path(path) for path in paths)
        missing = sorted(path for path in targets if path and path not in tree)
        if missing:
            raise FileNotFoundError(
                f'not in the dataset {tree.path_obj}: {", ".join(missing)} '
                "(paths are relative to the dataset root, such as 'sub-01/anat')"
            )
        above = frozenset(folder for path in targets for folder in _folders_above(path))
        return cls(targets, above)

    def includes(self, node: FileTree) -> bool:
        """Whether the node was asked for, or lies in a folder that was."""
        path = dataset_path(node.relative_path)
        return path in self.targets or any(f in self.targets for f in _folders_above(path))

    def leads_to(self, node: FileTree) -> bool:
        """Whether something asked for lies inside this folder."""
        return dataset_path(node.relative_path) in self.above


def _selects(selection: _Selection | None, node: FileTree) -> bool:
    """Whether the walk yields this node: always without a selection."""
    return selection is None or selection.includes(node)


def _folders_above(path: str) -> Iterator[str]:
    """Yield the folders a dataset path lies in, nearest first, ending at the root.

    ``'a/b/c'`` gives ``'a/b'``, ``'a'`` and ``''``.
    """
    while path:
        path = path.rpartition('/')[0]
        yield path


def _is_visited(node: FileTree, ignore: HasMatch) -> bool:
    """Whether a file or folder is visited: not ignored, or the .bidsignore itself."""
    if node.relative_path == BIDSIGNORE:
        return True
    return not ignore.match(node.relative_path)


def _is_recording(node: FileTree, schema: Namespace) -> bool:
    """Whether a folder is a directory recording, by the reference validator's test.

    Its name must have at least one entity, a suffix, and an extension the schema
    lists with a trailing ``/`` (``.ds/``, ``.mefd/``, ``.ome.zarr/``, and ``/`` for a
    folder with no extension at all). A folder called ``old.ds`` with no entities is an
    ordinary folder.
    """
    if not node.is_dir:
        return False
    parts = FileParts.from_file(node)
    return bool(
        parts.entities and parts.suffix and parts.extension in _recording_extensions(schema)
    )


@once_per_schema
def _recording_extensions(schema: Namespace) -> frozenset[str]:
    """Return the schema's directory-recording extensions, with their trailing ``/``."""
    return frozenset(
        str(definition['value'])
        for definition in schema['objects']['extensions'].values()
        if str(definition.get('value', '')).endswith('/')
    )


@once_per_schema
def _opaque_folders(schema: Namespace) -> dict[str, frozenset[str]]:
    """Top-level folders the schema marks opaque, for each kind of dataset (raw, derivative)."""
    opaque: dict[str, frozenset[str]] = {}
    for kind, rules in schema['rules']['directories'].items():
        opaque[str(kind)] = frozenset(
            str(rules[key]['name'])
            for key in rules
            if rules[key].get('opaque') and 'name' in rules[key].keys()  # noqa: SIM118
        )
    return opaque
