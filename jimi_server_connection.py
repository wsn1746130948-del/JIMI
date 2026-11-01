"""Built-in service entry shared by the JIMI Android apps."""
import os


DEFAULT_SERVER_URL = os.environ.get(
    "JIMITALK_SERVER_URL", "http://relay.example.invalid:5000"
).rstrip("/")
