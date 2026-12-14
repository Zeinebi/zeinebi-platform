# Copy this whole file into the PythonAnywhere WSGI file
# (Web tab -> "WSGI configuration file"), replacing everything in it.
# Replace USERNAME (2 places) with your PythonAnywhere username.
import os
import sys

path = "/home/USERNAME/platform"
if path not in sys.path:
    sys.path.insert(0, path)

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
os.environ["DJANGO_DEBUG"] = "0"
os.environ["DJANGO_ALLOWED_HOSTS"] = "USERNAME.pythonanywhere.com"

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
