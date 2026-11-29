from fastapi import FastAPI

app = FastAPI(title="VeriPay Invoice Processing")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
