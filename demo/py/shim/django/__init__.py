"""Stand-in for the one thing the real queue rules need from Django.

`clinic/domain.py` imports `django.db.models` only for `TextChoices`. This folder provides a tiny
replacement so the real, unmodified `clinic/domain.py` can run in the browser and in plain CPython
without installing Django. It is never used by the Django project itself.
"""
