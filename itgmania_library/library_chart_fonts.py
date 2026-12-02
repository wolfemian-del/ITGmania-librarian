"""Register the bundled Barlow fonts with matplotlib for the chart.

The distribution panel draws its chart with matplotlib, which has its
own font system: the Tk fonts the app loads at startup (library_fonts)
do not reach it. This module registers the bundled Barlow Condensed
files with matplotlib's font manager and takes "Barlow Condensed" as
the chart family, so the chart's row labels, counts, and message text
match the rest of the app (issue #267).

Tk-free and lazy: matplotlib is imported inside the function, so this
module stays importable (and cheap to import) when matplotlib is
absent. Best-effort throughout: a missing file, or a matplotlib that
cannot take the font, leaves the chart on DejaVu Sans — the same
fallback-by-design as the Tk fonts.
"""

from pathlib import Path

from itgmania_library import library_fonts

# The chart's family (issue #267): the bundled Barlow Condensed, matching
# the rest of the app. Taken only when the bundled files actually register
# with matplotlib; otherwise the chart keeps DejaVu Sans.
_CHART_FONT_FAMILY = "Barlow Condensed"


def register_chart_fonts():
    """Register the bundled Barlow files with matplotlib, best-effort.

    Returns True when the chart family is taken. Never raises: a missing
    file, or a matplotlib that cannot take the font, leaves the chart on
    DejaVu Sans. The font paths come from the loader's module-relative
    default, never a setting or a hardcoded path. Once the bundled files
    are registered, the family is taken whenever it resolves — whether
    the resolved file is one of ours or a system Barlow Condensed, both
    are Barlow Condensed, so the chart uses Barlow either way.
    """
    try:
        import matplotlib
        from matplotlib import font_manager
        paths = [Path(p) for p in library_fonts.barlow_font_files()]
        added = 0
        for path in paths:
            try:
                font_manager.fontManager.addfont(str(path))
                added += 1
            except Exception:
                pass
        if added == 0:
            return False
        try:
            font_manager.findfont(
                _CHART_FONT_FAMILY, fallback_to_default=False)
        except Exception:
            return False
        matplotlib.rcParams["font.family"] = _CHART_FONT_FAMILY
        return True
    except Exception:
        return False
