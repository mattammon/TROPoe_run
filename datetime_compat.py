"""UTC catalog timestamps on both older retrieval and newer dashboard pandas."""
from functools import lru_cache

import pandas as pd


@lru_cache(maxsize=16384)
def _utc_string(value, errors):
    # Cache repeated inventory timestamps across completion checks. Scalar
    # parsing supports mixed precision without version-specific format sentinels
    # or accidental timezone inference from another row in a mixed collection.
    return pd.to_datetime(value, utc=True, errors=errors)


def utc_times(values, *, errors='raise'):
    """Parse a 1-D timestamp collection, preserving a Series' index and name.

    Whole/fractional seconds, UTC offsets, naive UTC dates and datetime objects
    may coexist. Parse strings individually so no inferred format/timezone from
    one row is imposed on another. Do not change invalid-date handling.
    """
    if errors not in ('raise', 'coerce'):
        raise ValueError("errors must be 'raise' or 'coerce'")
    if pd.api.types.is_datetime64_any_dtype(getattr(values, 'dtype', None)):
        return pd.to_datetime(values, utc=True, errors=errors)
    parsed = pd.DatetimeIndex([
        _utc_string(value, errors) if isinstance(value, str)
        else pd.to_datetime(value, utc=True, errors=errors) for value in values
    ], dtype='datetime64[ns, UTC]')
    if isinstance(values, pd.Series):
        return pd.Series(parsed, index=values.index, name=values.name)
    return parsed


def utc_nanoseconds(values):
    """Strict UTC nanoseconds, without the pandas >= 2-only as_unit method."""
    times = pd.DatetimeIndex(utc_times(values))
    if times.isna().any():
        raise ValueError('Invalid retrieval timestamp')
    # astype is available in pandas 1.x; explicit units also handle pandas 3's
    # preserved microsecond/millisecond resolution before reading integer values.
    return times.astype('datetime64[ns, UTC]').asi8
