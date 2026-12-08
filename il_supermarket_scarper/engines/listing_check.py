"""Checks that a chain's listing still looks the way our scraper expects (#268).

A chain can change its listing protocol at any time: a JSON list becomes
``{"data": [...]}`` (#266), a table column is renamed, a file-name scheme
changes. Each step that reads the protocol used to swallow such a mismatch,
so the chain listed nothing and the scrape still "succeeded".

These checks run at each listing step and raise ListingFormatError when the
page no longer fits at all. A partial mismatch is one warning with a count.
See .cursor/rules/chain-protocol-drift.mdc.
"""

from typing import Any, List, Sequence

from il_supermarket_scarper.utils import FileEntry, FileTypesFilters, Logger

DRIFT_MARKER = "LISTING_FORMAT_DRIFT"
EXAMPLES = 3


class ListingFormatError(ValueError):
    """The chain's listing no longer has the format the scraper expects."""


def _describe(value: Any) -> str:
    """A short description of what we got instead of a list of rows."""
    if isinstance(value, dict):
        return f"an object with keys {sorted(value)[:10]}"
    return f"a {type(value).__name__}"


# ------------------------------------------------------------------ step 1
def expect_rows(rows: Any, where: str) -> List[Any]:
    """The parsed page must be a list of rows (not an object, string, None)."""
    if isinstance(rows, (str, bytes, dict)) or not isinstance(rows, Sequence):
        raise ListingFormatError(
            f"{where}: expected a list of rows, got {_describe(rows)}"
        )
    return list(rows)


# ------------------------------------------------------------------ step 2
def expect_rows_became_files(row_count: int, entries: Sequence[FileEntry], where: str):
    """Rows on the page must turn into files: none at all is drift."""
    if row_count and not entries:
        raise ListingFormatError(
            f"{where}: {row_count} rows on the page, none could be read as a file"
        )
    if len(entries) < row_count:
        Logger.warning(
            f"{where}: {row_count - len(entries)} of {row_count} rows "
            "could not be read as a file"
        )


# ------------------------------------------------------------------ step 3
def expect_known_file_types(entries: Sequence[FileEntry], where: str):
    """Listed file names must be the law's file types: none at all is drift."""
    unknown = [
        entry.name
        for entry in entries
        if FileTypesFilters.get_type_from_file(entry.name) is None
    ]
    if entries and len(unknown) == len(entries):
        raise ListingFormatError(
            f"{where}: none of the {len(entries)} listed file names is a known "
            f"file type, e.g. {unknown[:EXAMPLES]}"
        )
    if unknown:
        Logger.warning(
            f"{where}: {len(unknown)} of {len(entries)} listed file names are "
            f"not a known file type, e.g. {unknown[:EXAMPLES]}"
        )


# ------------------------------------------------------------- steps 2 + 3
def check_listing(
    row_count: int, entries: Sequence[FileEntry], where: str
) -> Sequence[FileEntry]:
    """Run steps 2 and 3 on one listing page; return the entries unchanged."""
    expect_rows_became_files(row_count, entries, where)
    expect_known_file_types(entries, where)
    return entries
