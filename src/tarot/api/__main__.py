import uvicorn

from tarot.api.app import app

# there are no accounts, so the API must not be reachable from another machine
uvicorn.run(app, host="127.0.0.1", port=8010)  # 8000 is the model server
