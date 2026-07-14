import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

from flask import Flask, Response, jsonify, render_template, request, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
import redis

REQUEST_COUNT = Counter("http_requests_total", "Total HTTP requests", ["method", "endpoint", "status"])
REQUEST_LATENCY = Histogram("http_request_duration_seconds", "Request latency", ["endpoint"])

db = SQLAlchemy()


class Task(db.Model):
    __tablename__ = "tasks"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    done = db.Column(db.Boolean, default=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "done": self.done,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class JSONFormatter(logging.Formatter):
    def format(self, record):
        log_entry = {
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        if hasattr(record, "request_id"):
            log_entry["request_id"] = record.request_id
        return json.dumps(log_entry)


def create_app(test_config=None):
    app = Flask(__name__)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    app.logger = logging.getLogger("taskmanager")

    if test_config:
        app.config.update(test_config)
    else:
        db_user = os.getenv("POSTGRES_USER", "postgres")
        db_pass = os.getenv("POSTGRES_PASSWORD", "postgres")
        db_host = os.getenv("POSTGRES_HOST", "localhost")
        db_port = os.getenv("POSTGRES_PORT", "5432")
        db_name = os.getenv("POSTGRES_DB", "taskmanager")
        app.config["SQLALCHEMY_DATABASE_URI"] = (
            f"postgresql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}"
        )

    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(app)

    redis_host = os.getenv("REDIS_HOST", "")
    cache = None
    if redis_host:
        cache = redis.Redis(
            host=redis_host,
            port=int(os.getenv("REDIS_PORT", "6379")),
            db=0,
            decode_responses=True,
        )
        try:
            cache.ping()
            app.logger.info("Redis connected at %s", redis_host)
        except redis.ConnectionError:
            cache = None
            app.logger.warning("Redis unavailable, caching disabled")

    def cache_get(key):
        if cache:
            try:
                val = cache.get(key)
                if val:
                    return json.loads(val)
            except redis.RedisError:
                pass
        return None

    def cache_set(key, value, ttl=60):
        if cache:
            try:
                cache.setex(key, ttl, json.dumps(value))
            except redis.RedisError:
                pass

    def cache_invalidate(pattern):
        if cache:
            try:
                for key in cache.scan_iter(pattern):
                    cache.delete(key)
            except redis.RedisError:
                pass

    @app.before_request
    def _start_timer():
        request._prom_start = time.time()
        request._request_id = f"{request.method}-{request.path}-{int(time.time() * 1000)}"

    @app.after_request
    def _record_metrics(response):
        endpoint = request.endpoint or "unknown"
        latency = time.time() - getattr(request, "_prom_start", time.time())
        REQUEST_COUNT.labels(request.method, endpoint, response.status_code).inc()
        REQUEST_LATENCY.labels(endpoint).observe(latency)
        app.logger.info(
            "%s %s %s %.3fs",
            request.method, request.path, response.status_code, latency,
            extra={"request_id": getattr(request, "_request_id", "")},
        )
        return response

    @app.route("/metrics")
    def metrics():
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

    @app.route("/healthz")
    def healthz():
        checks = {"database": "ok", "redis": "ok"}
        try:
            db.session.execute(db.text("SELECT 1"))
        except Exception as e:
            checks["database"] = str(e)
        if cache:
            try:
                cache.ping()
            except redis.RedisError:
                checks["redis"] = "unavailable"
        else:
            checks["redis"] = "not configured"
        status = "ok" if checks["database"] == "ok" else "error"
        return jsonify({"status": status, "checks": checks}), 200 if status == "ok" else 500

    @app.route("/")
    def index():
        cached = cache_get("tasks:list")
        if cached is None:
            with db.session.no_autoflush:
                tasks = Task.query.order_by(Task.created_at.desc()).all()
                cached = [t.to_dict() for t in tasks]
            cache_set("tasks:list", cached, ttl=30)
        return render_template("index.html", tasks=cached)

    @app.route("/tasks", methods=["POST"])
    def create_task():
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        if not title:
            return redirect(url_for("index"))
        task = Task(title=title, description=description)
        db.session.add(task)
        db.session.commit()
        cache_invalidate("tasks:*")
        app.logger.info("Task created: %s", title)
        return redirect(url_for("index"))

    @app.route("/tasks/<int:task_id>/toggle", methods=["POST"])
    def toggle_task(task_id):
        task = Task.query.get_or_404(task_id)
        task.done = not task.done
        db.session.commit()
        cache_invalidate("tasks:*")
        app.logger.info("Task %d toggled: done=%s", task_id, task.done)
        return redirect(url_for("index"))

    @app.route("/tasks/<int:task_id>/delete", methods=["POST"])
    def delete_task(task_id):
        task = Task.query.get_or_404(task_id)
        db.session.delete(task)
        db.session.commit()
        cache_invalidate("tasks:*")
        app.logger.info("Task %d deleted", task_id)
        return redirect(url_for("index"))

    @app.route("/api/tasks", methods=["GET"])
    def api_list_tasks():
        cached = cache_get("api:tasks:list")
        if cached is None:
            with db.session.no_autoflush:
                tasks = Task.query.order_by(Task.created_at.desc()).all()
                cached = [t.to_dict() for t in tasks]
            cache_set("api:tasks:list", cached, ttl=30)
        return jsonify(cached)

    @app.route("/api/tasks", methods=["POST"])
    def api_create_task():
        data = request.get_json(force=True)
        title = data.get("title", "").strip()
        if not title:
            return jsonify({"error": "title is required"}), 400
        task = Task(title=title, description=data.get("description", ""))
        db.session.add(task)
        db.session.commit()
        cache_invalidate("tasks:*")
        app.logger.info("API task created: %s", title)
        return jsonify(task.to_dict()), 201

    @app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
    def api_delete_task(task_id):
        task = Task.query.get_or_404(task_id)
        db.session.delete(task)
        db.session.commit()
        cache_invalidate("tasks:*")
        app.logger.info("API task %d deleted", task_id)
        return jsonify({"deleted": True})

    return app


app = create_app()

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=True)
