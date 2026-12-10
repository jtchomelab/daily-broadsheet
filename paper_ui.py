import json
import time
from datetime import datetime
from threading import Lock, Thread
from uuid import uuid4

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

from daily_paper import (
    EDITIONS_DIR,
    build_edition,
    feedback_rating,
    record_feedback,
    refresh_edition_scores,
    score_window,
)
from sports_desk import SPORTS_DESK_VERSION

app = Flask(__name__)
_SCORE_MIGRATION_LOCK = Lock()
_JOB_LOCK = Lock()
_JOBS: dict[str, dict] = {}
_ACTIVE_JOB_ID: str | None = None


def available_editions() -> list[str]:
    files = sorted(EDITIONS_DIR.glob("edition_*.json"), reverse=True)
    return [f.stem.replace("edition_", "") for f in files]


def load_edition(
    selected_date: str | None, build_if_missing: bool = True
) -> tuple[dict, list[str], str]:
    dates = available_editions()
    if not dates and build_if_missing:
        build_edition()
        dates = available_editions()
    if not dates:
        date_key = selected_date or datetime.now().strftime("%Y-%m-%d")
        try:
            display_date = datetime.strptime(date_key, "%Y-%m-%d").strftime("%A, %B %d, %Y")
        except ValueError:
            date_key = datetime.now().strftime("%Y-%m-%d")
            display_date = datetime.now().strftime("%A, %B %d, %Y")
        return (
            {
                "date": date_key,
                "display_date": display_date,
                "location": "Highland, California",
                "weather": None,
                "model_used": "Waiting for first edition",
                "generated_at": "Not yet typeset",
                "sections": [],
            },
            dates,
            date_key,
        )

    date_key = selected_date if selected_date in dates else dates[0]
    edition_file = EDITIONS_DIR / f"edition_{date_key}.json"
    expected_start, expected_end = score_window(date_key)
    expected_window = {
        "start": expected_start.isoformat(),
        "end": expected_end.isoformat(),
    }
    with _SCORE_MIGRATION_LOCK:
        edition = json.loads(edition_file.read_text(encoding="utf-8"))
        sports_section = next(
            (section for section in edition.get("sections", []) if section.get("id") == "sports"),
            None,
        )
        if sports_section and (
            sports_section.get("score_window") != expected_window
            or sports_section.get("sports_desk_version") != SPORTS_DESK_VERSION
            or edition.get("weather_date") != date_key
        ):
            refresh_edition_scores(edition, date_key)
            temporary_file = edition_file.with_suffix(".tmp")
            temporary_file.write_text(
                json.dumps(edition, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            temporary_file.replace(edition_file)
    return edition, dates, date_key


def _update_job(job_id: str, percentage: int, status: str, message: str) -> None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job["percentage"] = max(job["percentage"], min(100, max(0, percentage)))
        job["status"] = status
        job["messages"].append(message)
        job["messages"] = job["messages"][-60:]


def _format_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds >= 60:
        minutes, rem = divmod(seconds, 60)
        return f"{int(minutes)}m {rem:.1f}s"
    return f"{seconds:.1f}s"


def _run_generation(job_id: str, target_date: str) -> None:
    global _ACTIVE_JOB_ID
    with _JOB_LOCK:
        started_at = _JOBS.get(job_id, {}).get("started_at") or time.monotonic()

    try:
        build_edition(
            target_date,
            progress_callback=lambda percentage, status, message: _update_job(
                job_id, percentage, status, message
            ),
        )
    except Exception as exc:
        elapsed = round(max(0.0, time.monotonic() - started_at), 1)
        elapsed_display = _format_duration(elapsed)
        print(f"[!] Typesetting failed for {target_date}: {exc}")
        with _JOB_LOCK:
            job = _JOBS[job_id]
            job["status"] = "Failed"
            job["error"] = str(exc)
            job["complete"] = True
            job["elapsed_seconds"] = elapsed
            job["elapsed_display"] = elapsed_display
            job["messages"].append(f"Generation failed: {exc}")
            job["messages"].append(f"Generation time: {elapsed_display}.")
            _ACTIVE_JOB_ID = None
        return

    elapsed = round(max(0.0, time.monotonic() - started_at), 1)
    elapsed_display = _format_duration(elapsed)
    with _JOB_LOCK:
        job = _JOBS[job_id]
        job["percentage"] = 100
        job["status"] = "Complete"
        job["complete"] = True
        job["elapsed_seconds"] = elapsed
        job["elapsed_display"] = elapsed_display
        job["messages"].append("The edition is ready to read.")
        job["messages"].append(f"Generation time: {elapsed_display}.")
        _ACTIVE_JOB_ID = None


def _start_generation(target_date: str) -> str:
    global _ACTIVE_JOB_ID
    with _JOB_LOCK:
        if _ACTIVE_JOB_ID and not _JOBS[_ACTIVE_JOB_ID]["complete"]:
            return _ACTIVE_JOB_ID
        job_id = uuid4().hex
        _JOBS[job_id] = {
            "id": job_id,
            "target_date": target_date,
            "percentage": 0,
            "status": "Queued",
            "messages": ["Waiting for the typesetting worker."],
            "complete": False,
            "error": None,
            "started_at": time.monotonic(),
            "elapsed_seconds": None,
            "elapsed_display": None,
        }
        _ACTIVE_JOB_ID = job_id
        Thread(target=_run_generation, args=(job_id, target_date), daemon=True).start()
        return job_id


@app.route("/")
def index():
    selected_date = request.args.get("date")
    article_id = request.args.get("article")
    eink = request.args.get("mode") == "eink"
    edition, dates, date_key = load_edition(selected_date, build_if_missing=False)
    job_id = request.args.get("job_id")
    with _JOB_LOCK:
        job = _JOBS.get(job_id) if job_id else None
    job_target_date = job["target_date"] if job else date_key

    # If an article ID is requested, render the full in-app article sheet
    if article_id:
        for sec in edition.get("sections", []):
            for story in sec.get("stories", []):
                if story["id"] == article_id:
                    return render_template(
                        "broadsheet.html",
                        edition=edition,
                        dates=dates,
                        selected_date=date_key,
                        eink=eink,
                        active_section=sec,
                        active_story=story,
                        active_feedback=feedback_rating(date_key, story["id"]),
                        job_id=job_id if job else None,
                        job_target_date=job_target_date,
                    )

    return render_template(
        "broadsheet.html",
        edition=edition,
        dates=dates,
        selected_date=date_key,
        eink=eink,
        active_section=None,
        active_story=None,
        active_feedback=None,
        job_id=job_id if job else None,
        job_target_date=job_target_date,
    )


@app.route("/feedback", methods=["POST"])
def submit_feedback():
    selected_date = request.form.get("date", "")
    story_id = request.form.get("story_id", "")
    rating = request.form.get("rating", "")
    if rating not in {"up", "down"}:
        abort(400, description="Choose thumbs up or thumbs down.")
    if selected_date not in available_editions():
        abort(404)

    edition, _, date_key = load_edition(selected_date)
    for section in edition.get("sections", []):
        for story in section.get("stories", []):
            if story.get("id") == story_id:
                record_feedback(
                    date_key,
                    story_id,
                    section["id"],
                    rating,
                    story["headline"],
                    story["deck"],
                )
                mode = "eink" if request.form.get("mode") == "eink" else None
                return redirect(
                    url_for(
                        "index",
                        date=date_key,
                        article=story_id,
                        mode=mode,
                        _anchor="feedback-top",
                    )
                )
    abort(404)


@app.route("/refresh", methods=["POST"])
def refresh():
    today = datetime.now().strftime("%Y-%m-%d")
    job_id = _start_generation(today)
    mode = "eink" if request.args.get("mode") == "eink" else None
    return redirect(url_for("index", date=today, mode=mode, job_id=job_id))


@app.route("/refresh/status/<job_id>")
def refresh_status(job_id: str):
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            abort(404)
        status = dict(job)
        status["messages"] = list(job["messages"])
    return jsonify(status)


@app.route("/manifest.json")
def manifest():
    return jsonify(
        {
            "name": "The Daily Broadsheet",
            "short_name": "Broadsheet",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#FAF9F6",
            "theme_color": "#111111",
            "icons": [],
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5055, debug=False)