"""Data loaded by `manage.py seed` and `manage.py create_bureau`.

The real report data lives in private.py, which is kept out of git.
Without it (fresh clone), the fictional sample data in sample.py is used.
"""
try:
    from .private import *  # noqa: F401,F403
except ImportError:
    from .sample import *  # noqa: F401,F403
