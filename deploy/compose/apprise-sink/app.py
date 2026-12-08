"""Captures Apprise json:// notifications in memory for assertions in the e2e test."""

import threading

from flask import Flask, jsonify, request

app = Flask(__name__)
messages: list[dict] = []
lock = threading.Lock()


@app.post("/<path:path>")
def capture(path):
    body = request.get_json(silent=True) or {}
    with lock:
        messages.append({"path": "/" + path, **body})
    return "", 200


@app.get("/messages")
def list_messages():
    with lock:
        return jsonify(list(messages))


@app.delete("/messages")
def clear_messages():
    with lock:
        messages.clear()
    return "", 204


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, threaded=True)
