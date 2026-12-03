# ruff: noqa: D100
# ruff: noqa: D103
# (The two lines above tell the linter not to ask for a docstring on this module, D100,
# or on its functions, D103. This file is what runs for ``bids-validator <dataset>``, and
# for ``bids-validator <dataset> <path> ...``, which checks only those files and folders.)

# typer is an optional dependency (``pip install bids_validator[cli]``): the library can
# be used without it, so its absence is reported in a sentence, not a traceback.
try:
    import typer
except ImportError:
    print('⚠️ CLI dependencies are not installed. Install "bids_validator[cli]"')
    raise SystemExit(1) from None

import sys
from pathlib import Path
from typing import Annotated

from bidsschematools.schema import load_schema
from bidsschematools.types.namespace import Namespace

from bids_validator.checks import collect_issues
from bids_validator.checks.walk import unvisited_paths
from bids_validator.context import Dataset
from bids_validator.issues import DatasetIssues, Severity
from bids_validator.types.files import FileTree

# The command-line application. ``@app.command()`` below turns ``main``'s parameters into
# the command's arguments and options; ``app()`` at the bottom runs it.
app = typer.Typer()


def validate(
    tree: FileTree,
    schema: Namespace,
    verbose: bool = False,
    paths: list[str] | None = None,
) -> DatasetIssues:
    """Run every check on the dataset, or on some of its files, and report what is wrong.

    The walk and every check come from :func:`~bids_validator.checks.collect_issues`
    (reading, inheritance, names and places, the schema's rules), so the CLI and any
    library caller run exactly the same checks.

    Parameters
    ----------
    tree : FileTree
        Full FileTree object to iterate over and check
    schema : Namespace
        Schema object to validate dataset against
    verbose : bool
        Also print the schema rule each finding came from
    paths : list of str, optional
        Check only these files and folders, relative to the dataset root. A path a
        validation never visits (an ignored file, for example) is named as not checked,
        so that it is not mistaken for a clean one.

    Returns
    -------
    DatasetIssues
        Every finding, so the caller can set an exit code.

    Raises
    ------
    FileNotFoundError
        If a path is not in the dataset.

    """
    issues = collect_issues(tree, schema, paths=paths)
    if paths:
        for path in unvisited_paths(Dataset(tree, schema), paths):
            print(f'not checked: {path}')
            print(
                '    A validation of the dataset does not visit it: it is ignored, or it '
                'lies inside a directory recording, an opaque folder or derivatives.'
            )

    for issue in issues:
        print(f'{issue.severity.value}: {issue.code}: {issue.location or "(dataset)"}')
        if issue.message:
            print(f'    {issue.message}')
        if verbose and issue.rule:
            print(f'    rule: {issue.rule}')

    errors = len(issues.by_severity(Severity.ERROR))
    warnings = len(issues.by_severity(Severity.WARNING))
    if issues:
        print(f'\n{errors} error(s), {warnings} warning(s)')
    else:
        print('No problems found')

    return issues


def show_version() -> None:
    """Show bids-validator version."""
    from . import __version__

    print(f'bids-validator {__version__} (Python {sys.version.split()[0]})')


def version_callback(value: bool) -> None:
    """Run the callback for CLI version flag.

    Parameters
    ----------
    value : bool
        value received from --version flag

    Raises
    ------
    typer.Exit
        Exit without any errors

    """
    if value:
        show_version()
        raise typer.Exit()


def dataset_relative(root: Path, path: str) -> str:
    """Return a path given on the command line relative to the dataset root.

    It can be written as it is inside the dataset (``sub-01/anat``), or as a path on disk
    that lies inside the dataset (``my_dataset/sub-01/anat``, or an absolute path), which
    is what a shell's tab completion gives. Anything else is returned unchanged, and
    :func:`~bids_validator.checks.collect_issues` refuses it if the dataset does not
    have it.
    """
    on_disk = Path(path)
    if on_disk.exists():
        try:
            return on_disk.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass  # on disk, but outside the dataset: read it as a path inside the dataset
    return path


# ``@app.command()`` registers ``main`` as the command. typer reads its parameters:
# ``bids_path`` (no default) becomes the required argument, ``paths`` the optional
# arguments after it (any number), ``schema_path`` the option ``--schema-path``, and
# ``Annotated[..., typer.Option(...)]`` attaches the flag names and help text to
# ``verbose`` and ``version``. ``is_eager`` runs ``--version`` before anything else, and
# its callback exits.
@app.command()
def main(
    bids_path: str,
    paths: Annotated[
        list[str] | None,
        typer.Argument(
            help='Check only these files or folders of the dataset (and everything in a '
            'folder): relative to the dataset, or paths on disk inside it.',
            show_default=False,
        ),
    ] = None,
    schema_path: str | None = None,
    verbose: Annotated[bool, typer.Option('--verbose', '-v', help='Show verbose output')] = False,
    version: Annotated[
        bool,
        typer.Option(
            '--version',
            help='Show version',
            callback=version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    if verbose:
        show_version()

    root_path = FileTree.read_from_filesystem(bids_path)

    schema = load_schema(schema_path)

    if paths:
        paths = [dataset_relative(Path(bids_path), path) for path in paths]
    try:
        issues = validate(root_path, schema, verbose=verbose, paths=paths)
    except FileNotFoundError as error:
        # A path the dataset does not have is a mistake on the command line: exit code
        # 2, as for any other usage error, not 1, which means "the dataset has errors".
        print(f'error: {error}', file=sys.stderr)
        raise typer.Exit(code=2) from None

    # A validator is normally run from a script or CI job, so the outcome has to be
    # readable from the exit code, not only from the printed text.
    if issues.has_errors:
        raise typer.Exit(code=1)


# True only when the file is run as a program (``python -m bids_validator``), not when it
# is imported by a test.
if __name__ == '__main__':
    app()
