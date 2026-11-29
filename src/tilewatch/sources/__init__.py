"""Readers for the City's data. Each raises SourceUnavailable rather than return a partial answer."""


class SourceUnavailable(Exception):
    """The source could not be read in full; nothing it returned may be trusted this run."""
