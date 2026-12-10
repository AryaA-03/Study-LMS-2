"""Run the regular Study LMS app with synthetic data and restricted routes."""

import os
import re
import sys
import wave
from pathlib import Path


def main() -> None:
    scratch = Path(os.environ.get("STUDY_DEMO_ROOT", "")).resolve()
    data_dir = Path(os.environ.get("DATA_DIR", "")).resolve()
    if (scratch.parent != Path("/tmp").resolve() or not scratch.name.startswith("study-lms-demo.")
            or data_dir != scratch / "data" or not data_dir.is_dir() or any(data_dir.iterdir())
            or os.environ.get("STUDY_LMS_SKIP_ENV_FILE") != "1"
            or os.environ.get("AUTH_MODE") != "local"):
        raise SystemExit("Start the demo with scripts/launch-demo.sh.")
    port = int(sys.argv[1])
    if not 1024 <= port <= 65535:
        raise SystemExit("Use a port from 1024 to 65535.")

    import httpx
    import uvicorn
    from fastapi import Request
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

    from backend.database import get_db_context
    from backend.main import STATIC_DIR, app
    from backend.migrations.runner import apply_migrations
    from backend.routers.schedule import generate_course_schedule
    from backend.scheduler.engine import default_clock
    from datetime import timedelta

    async def block_outbound(self, request, *args, **kwargs):
        raise httpx.RequestError("Network providers are disabled in the synthetic demo.")

    httpx.AsyncClient.send = block_outbound
    apply_migrations()
    samples = (
        ("sensor", "Sensor Offset", "Calibration", "synthetic01", [
            (20, "Subtract 4 from a raw sensor reading of 29 to get a corrected reading of 25."),
            (65, "Verify two reference readings after zeroing to check for drift."),
        ]),
        ("tank", "Reservoir Inspection", "Inspection", "synthetic02", [
            (12, "The inlet valve opens at 17 degrees."),
            (42, "The pressure hold lasts 73 seconds."),
            (80, "The final filter mesh measures 31 micrometres."),
        ]),
    )
    with get_db_context() as db:
        target = (default_clock() + timedelta(days=7)).isoformat()
        db.execute(
            "INSERT INTO courses(id,title,goal_query,target_date,rest_days,schedule_strategy) "
            "VALUES('demo','Synthetic Calibration Lab','Review synthetic lessons',?,'[]','fixed')", (target,),
        )
        db.execute(
            "INSERT INTO sources(id,course_id,source_type,title,is_approved) "
            "VALUES('demo-source','demo','manual_text','Made-up training clips',1)"
        )
        for order, (lesson, title, module, video, chunks) in enumerate(samples):
            db.execute(
                "INSERT INTO lessons(id,course_id,source_id,title,chapter_title,video_id,start_sec,end_sec,"
                "raw_duration_sec,order_index) VALUES(?,'demo','demo-source',?,?,?,0,110,110,?)",
                (lesson, title, module, video, order),
            )
            db.executemany(
                "INSERT INTO chunks(id,course_id,source_id,lesson_id,chunk_index,content,start_sec,end_sec) "
                "VALUES(?,'demo','demo-source',?,?,?,?,?)",
                [(f"{lesson}-{i}", lesson, i, text, sec, sec + 12) for i, (sec, text) in enumerate(chunks)],
            )
        generate_course_schedule("demo", db)

    timeline = scratch / "timeline.wav"
    with wave.open(str(timeline), "wb") as audio:
        audio.setparams((1, 1, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes([128]) * 8000 * 115)

    allowed_api = re.compile(
        r"/api/(?:courses|settings|jobs(?:/[a-zA-Z0-9_-]+/events)?"
        r"|lessons/(?:sensor|tank)/(?:notes(?:/personal|/regenerate)?|screenshots)"
        r"|courses/demo/(?:lessons|sources|notes/overview|qa|schedule(?:/allocations/[a-zA-Z0-9_-]+/toggle)?"
        r"|cram-sheet(?:/generate|/generate-full-async)?|quizzes(?:/[a-zA-Z0-9_-]+(?:/submit)?)?"
        r"|flashcards(?:/(?:due|counts|lessons/(?:sensor|tank)/generate))?))"
    )

    @app.middleware("http")
    async def demo_guard(request: Request, call_next):
        path = request.url.path
        if path == "/" and request.method == "GET":
            index = (STATIC_DIR / "dist" / "index.html").read_text(encoding="utf-8")
            return HTMLResponse(index.replace("</head>", '<script src="/demo/player.js"></script></head>'))
        if path in {"/healthz", "/demo/player.js", "/demo/timeline.wav"} or path.startswith("/static/dist/"):
            return await call_next(request)
        if not allowed_api.fullmatch(path) or request.method not in {"GET", "POST", "PUT"}:
            return JSONResponse({"detail": "This action is disabled in the synthetic demo."}, status_code=403)
        if request.method != "GET" and path in {"/api/courses", "/api/settings", "/api/jobs"}:
            return JSONResponse({"detail": "This action is disabled in the synthetic demo."}, status_code=403)
        return await call_next(request)

    @app.get("/demo/player.js")
    def player_script():
        return FileResponse(Path(__file__).with_name("demo-player.js"), media_type="text/javascript")

    @app.get("/demo/timeline.wav")
    def player_timeline():
        return FileResponse(timeline, media_type="audio/wav")

    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    main()
