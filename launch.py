"""Launcher for the ITGmania Librarian.

Run from the repository root: python launch.py
"""

if __name__ == "__main__":
    # Imported here, not at module top, so a spawn child re-importing
    # this file as __mp_main__ does not pull in the UI module (and its
    # guarded Tkinter import) — the child only needs the data modules
    # (ChatGPT-6 follow-up 1, Revision 1).
    import sys

    try:
        from itgmania_library.library_librarian import main
    except ImportError as exc:
        # Pillow is required since 1.5.0 (the banner strip and the song
        # page load images through it), so an environment set up for
        # 1.4.0 fails here with a bare ModuleNotFoundError. Say plainly
        # what to do instead of showing the traceback. Any other
        # missing module is not this case, so it keeps its traceback.
        if exc.name == "PIL":
            print(
                "Pillow is required since 1.5.0: run "
                "pip install -r requirements.txt and start the app again.",
                file=sys.stderr,
            )
            raise SystemExit(1) from None
        raise

    main()
