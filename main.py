import json
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from validation import validate, Bad
from engine import handle

app = FastAPI()

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
        if not isinstance(ev, dict):
            raise ValueError
    except Exception:
        return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)
    try:
        validate(ev)
    except Bad as b:
        return JSONResponse({"error": b.code}, status_code=b.status)
    status, body = await handle(ev)
    return JSONResponse(body, status_code=status)
