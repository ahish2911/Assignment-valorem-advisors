import threading, time
from datetime import datetime
from flask import Flask, jsonify, render_template
from scraper import scrape_top_gainers

app = Flask(__name__)
CACHE_TTL = 30  # seconds; avoids launching a browser on every request
_lock = threading.Lock()
_cache = {"data": [], "ts": 0.0, "updated": None, "error": None}


def get_data(force=False):
    with _lock:
        if force or time.time() - _cache["ts"] > CACHE_TTL:
            try:
                _cache.update(data=scrape_top_gainers(), error=None,
                              updated=datetime.now().strftime("%d %b %Y, %H:%M:%S"))
            except Exception as e:
                _cache["error"] = str(e)
            _cache["ts"] = time.time()
        return dict(_cache)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/gainers")
def api():
    return jsonify(get_data())


@app.route("/api/refresh", methods=["POST"])
def refresh():
    return jsonify(get_data(force=True))


if __name__ == "__main__":
    app.run(debug=False, port=5000)
