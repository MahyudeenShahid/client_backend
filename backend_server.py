import asyncio
import base64
import json
import os
import sqlite3
import threading
import uuid
import shutil
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import (
    FastAPI,
    WebSocket,
    WebSocketDisconnect,
    HTTPException,
    Header,
    UploadFile,
    File,
    Form,
    Depends,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse

from client_backend.background_capture_service import BackgroundCaptureService
from client_backend.window_selector import WindowSelector
from client_backend.trade_simulator import TradeSimulator

DB_PATH = "backend_data.db"
UPLOADS_DIR = "uploads"
# API key for simple auth
API_KEY = os.environ.get("BACKEND_API_KEY", "devkey")

# simple threading lock to protect sqlite writes from concurrent threads
DB_LOCK = threading.Lock()

app = FastAPI(title="Local Screenshot Backend")

# serve uploaded files
app.mount("/uploads", StaticFiles(directory=UPLOADS_DIR), name="uploads")
# serve new mobile-responsive static UI from `web_ui/` under /static
WEB_UI_DIR = "web_ui"
if os.path.isdir(WEB_UI_DIR):
    # mount static assets at /static to avoid catching websocket scopes
    app.mount("/static", StaticFiles(directory=WEB_UI_DIR), name="webui_static")

    # serve the SPA index at root
    @app.get("/")
    def serve_index():
        index_path = os.path.join(WEB_UI_DIR, "index.html")
        if not os.path.exists(index_path):
            return JSONResponse(status_code=404, content={"detail": "UI not found"})
        return FileResponse(index_path)


def require_api_key(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    key = authorization.split(" ", 1)[1].strip()
    if key != API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API key")
    return True


def _row_to_dict(row: sqlite3.Row):
    return {k: row[k] for k in row.keys()}


def query_records(sql: str, params: tuple = ()): 
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall()
    conn.close()
    return [_row_to_dict(r) for r in rows]


def get_latest_record():
    rows = query_records("SELECT * FROM records ORDER BY ts DESC LIMIT 1")
    return rows[0] if rows else None


# allow requests from any origin (Netlify frontend will connect)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectionManager:
    def __init__(self):
        self.active: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active.append(websocket)

    def disconnect(self, websocket: WebSocket):
        try:
            self.active.remove(websocket)
        except ValueError:
            pass

    async def broadcast(self, message: str):
        to_remove = []
        for ws in list(self.active):
            try:
                await ws.send_text(message)
            except Exception:
                to_remove.append(ws)
        for ws in to_remove:
            self.disconnect(ws)


manager = ConnectionManager()

# Service components
service = BackgroundCaptureService()
selector = WindowSelector()
trader = TradeSimulator()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            image_path TEXT,
            name TEXT,
            ticker TEXT,
            price TEXT,
            trend TEXT
        )
        """
    )
    # new records table for ingested observations
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            image_path TEXT,
            name TEXT,
            ticker TEXT,
            price TEXT,
            trend TEXT,
            meta TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            ticker TEXT,
            action TEXT,
            qty REAL,
            price REAL,
            profit REAL,
            meta TEXT
        )
        """
    )
    conn.commit()
    conn.close()

    # ensure uploads dir exists
    os.makedirs(UPLOADS_DIR, exist_ok=True)


def save_observation(obs: dict):
    # write into `records` table (thread-safe)
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO records (ts, image_path, name, ticker, price, trend, meta) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                obs.get("ts"),
                obs.get("image_path"),
                obs.get("name"),
                obs.get("ticker"),
                obs.get("price"),
                obs.get("trend"),
                json.dumps(obs.get("meta", {})) if obs.get("meta") is not None else None,
            ),
        )
        conn.commit()
        # prune older than 7 days
        cutoff = datetime.utcnow() - timedelta(days=7)
        cur.execute("DELETE FROM records WHERE ts < ?", (cutoff.isoformat(),))
        conn.commit()
        conn.close()


async def broadcaster_loop():
    while True:
        try:
            status = service.get_status()
            last = status.get("last_result") or {}

            image_b64 = None
            img_path = last.get("image_path")
            if img_path and os.path.exists(img_path):
                try:
                    with open(img_path, "rb") as f:
                        data = f.read()
                        image_b64 = base64.b64encode(data).decode("ascii")
                except Exception:
                    image_b64 = None

            # update trader auto signals based on trend/price
            try:
                trend = last.get("trend") or ""
                price = last.get("price") or last.get('price_value') or None
                ticker = last.get("ticker") or None
                # let trader process the signal (auto trading)
                trader.on_signal(trend, price, ticker, auto=True)
            except Exception:
                pass

            payload = {
                "timestamp": datetime.utcnow().isoformat(),
                "status": status,
                "trade_summary": trader.summary(),
                "screenshot_b64": image_b64,
            }

            # save a compact observation
            obs = {
                "ts": datetime.utcnow().isoformat(),
                "image_path": img_path,
                "name": last.get("name"),
                "ticker": last.get("ticker"),
                "price": last.get("price"),
                "trend": last.get("trend"),
            }
            save_observation(obs)

            # delete all screenshots except latest
            try:
                service.capture.clear_screenshots(keep_last_n=1)
            except Exception:
                pass

            await manager.broadcast(json.dumps(payload))
        except Exception as e:
            # don't crash the loop
            print("Broadcaster loop error:", e)
        await asyncio.sleep(1)


@app.on_event("startup")
async def startup_event():
    init_db()
    # start broadcaster
    asyncio.create_task(broadcaster_loop())


@app.get("/windows")
def list_windows():
    wins = selector.enumerate_windows()
    return [{"hwnd": int(h), "title": t, "process": p} for (h, t, p) in wins]


@app.post("/ingest")
async def ingest(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    ticker: Optional[str] = Form(None),
    price: Optional[str] = Form(None),
    trend: Optional[str] = Form(None),
    meta: Optional[str] = Form(None),
    _auth: bool = Depends(require_api_key),
):
    """Accepts multipart/form-data with an image file and optional metadata. Returns stored record info."""
    ts = datetime.utcnow().isoformat()
    # save file
    filename = f"{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:8]}_{os.path.basename(file.filename)}"
    dest = os.path.join(UPLOADS_DIR, filename)
    try:
        with open(dest, "wb") as out:
            shutil.copyfileobj(file.file, out)
    finally:
        try:
            file.file.close()
        except Exception:
            pass

    record = {
        "ts": ts,
        "image_path": dest,
        "name": name,
        "ticker": ticker,
        "price": price,
        "trend": trend,
        "meta": json.loads(meta) if meta else {},
    }
    # persist
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO records (ts, image_path, name, ticker, price, trend, meta) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                record["ts"],
                record["image_path"],
                record["name"],
                record["ticker"],
                record["price"],
                record["trend"],
                json.dumps(record["meta"]),
            ),
        )
        rid = cur.lastrowid
        conn.commit()
        conn.close()

    return {"id": rid, "image_url": f"/uploads/{filename}", "ts": ts}


@app.get("/latest")
def api_latest():
    rec = get_latest_record()
    if not rec:
        return JSONResponse(status_code=404, content={"detail": "no records"})
    # convert image_path to public URL if possible
    if rec.get("image_path"):
        rec["image_url"] = "/uploads/" + os.path.basename(rec["image_path"])
    return rec


@app.get("/history")
def api_history(
    days: int = 7,
    ticker: Optional[str] = None,
    start_ts: Optional[str] = None,
    end_ts: Optional[str] = None,
    trend: Optional[str] = None,
    limit: Optional[int] = 100,
):
    """Return history with optional filters.

    Query parameters:
    - `days`: fallback window in days if `start_ts` not provided
    - `ticker`: exact ticker match
    - `start_ts` / `end_ts`: ISO timestamps to bound the query
    - `trend`: match the `trend` field
    - `limit`: max rows to return
    """
    try:
        days = int(days)
    except Exception:
        days = 7

    params: List[object] = []
    clauses: List[str] = []

    if start_ts:
        clauses.append("ts >= ?")
        params.append(start_ts)
    else:
        cutoff = datetime.utcnow() - timedelta(days=days)
        clauses.append("ts >= ?")
        params.append(cutoff.isoformat())

    if end_ts:
        clauses.append("ts <= ?")
        params.append(end_ts)

    if ticker:
        clauses.append("ticker = ?")
        params.append(ticker)

    if trend:
        clauses.append("trend = ?")
        params.append(trend)

    where = " AND ".join(clauses) if clauses else "1=1"
    sql = f"SELECT * FROM records WHERE {where} ORDER BY ts DESC LIMIT ?"
    params.append(int(limit) if limit is not None else 100)

    rows = query_records(sql, tuple(params))
    for r in rows:
        if r.get("image_path"):
            r["image_url"] = "/uploads/" + os.path.basename(r["image_path"])
    return rows


@app.get("/uploads/{filename:path}")
def api_uploads(filename: str):
    path = os.path.join(UPLOADS_DIR, filename)
    if not os.path.exists(path):
        return JSONResponse(status_code=404, content={"detail": "file not found"})
    return FileResponse(path)


@app.get("/trades")
def api_trades(_auth: bool = Depends(require_api_key)):
    # return a snapshot of the trade simulator
    try:
        return trader.summary()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/start")
def api_start(hwnd: int = None, interval: float = 1.0):
    if hwnd is None:
        raise HTTPException(status_code=400, detail="hwnd is required")
    if not selector.is_window_valid(hwnd):
        raise HTTPException(status_code=400, detail="Window handle invalid")
    service.capture.set_output_folder("screenshots")
    service.set_interval(max(0.5, float(interval)))
    if not service.set_target_window(hwnd):
        raise HTTPException(status_code=500, detail="Failed to set target window")
    started = service.start()
    return {"started": started}


@app.post("/settings/line_detect")
def api_set_line_detect(enabled: bool, _auth: bool = Depends(require_api_key)):
    """Toggle line detector on/off. Requires API key."""
    try:
        service.set_enable_line_detect(bool(enabled))
        return {"enabled": service.enable_line_detect}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/stop")
def api_stop():
    service.stop()
    return {"stopped": True}


@app.get("/status")
def api_status():
    return service.get_status()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # keep connection alive; no need to receive messages
            await asyncio.sleep(10)
    except WebSocketDisconnect:
        manager.disconnect(websocket)
