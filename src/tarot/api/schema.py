"""Prints the API schema, from which web/ generates its types."""

import json

from tarot.api.app import app

print(json.dumps(app.openapi()))
