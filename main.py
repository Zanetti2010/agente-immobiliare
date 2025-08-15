from __future__ import annotations
import csv, pathlib, asyncio, os, math
from typing import List, Optional, Dict, Iterable
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import httpx

OMI_LOCAL_CSV = pathlib.Path(__file__).parent / "data" / "omi_values.csv"
OMI_API_URL = os.getenv("OMI_API_URL", "https://3eurotools.it/api/omi/values")
REFRESH_HOURS = int(os.getenv("OMI_REFRESH_HOURS", "24"))

class SearchConfig(BaseModel):
    scope: str = Field("milano", pattern="^(milano|italia)$")
    cities: List[str] = ["Milano"]
    milano_quartieri: Optional[List[str]] = None
    budget_min: float = 80_000
    budget_max: float = 300_000
    strategy: str = Field("mixed", pattern="^(buy_to_let|flip|mixed)$")

class Property(BaseModel):
    id: str
    title: str
    city: str
    zone: Optional[str] = None
    surface_sqm: float
    price_eur: float
    amenities_score: Optional[float] = None
    transport_score: Optional[float] = None
    layout_quality: Optional[float] = None
    rent_market_per_sqm: Optional[float] = None
    omi_price_max: Optional[float] = None

class PropertyWithKPI(Property):
    cap_rate_gross: float
    roi_net_rent: float
    roi_flip: float
    score: float
    listing_per_sqm: float

OMI_CACHE: List[Dict[str, str]] = []

async def refresh_omi_from_api():
    global OMI_CACHE
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(OMI_API_URL)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and 'data' in data:
                data = data['data']
            if isinstance(data, list):
                OMI_CACHE = data
                print(f"[OMI] updated from API: {len(data)} rows")
                return True
    except Exception as e:
        print("[OMI] API refresh failed:", e)
    return False

def load_omi_from_csv():
    global OMI_CACHE
    if not OMI_LOCAL_CSV.exists():
        return False
    with OMI_LOCAL_CSV.open("r", newline="", encoding="utf-8") as f:
        OMI_CACHE = list(csv.DictReader(f))
    print(f"[OMI] loaded from CSV: {len(OMI_CACHE)} rows")
    return bool(OMI_CACHE)

def sem_key(s: str) -> tuple[int,int]:
    try:
        year = int(s[:4]); half = 1 if s.upper().endswith("S1") else 2
        return (year, half)
    except Exception:
        return (0,0)

def omi_lookup(city: str, zone: Optional[str]) -> Optional[Dict[str, float]]:
    rows = [r for r in OMI_CACHE if r.get("city","").strip().lower() == city.lower()]
    if not rows:
        return None
    exact = [r for r in rows if zone and zone.lower() in r.get("zone","").lower()] or rows
    latest = max(exact, key=lambda r: sem_key(r.get("sem","0000S1")))
    return {
        "price_min": float(latest.get("price_min", 0) or 0),
        "price_max": float(latest.get("price_max", 0) or 0),
        "rent_max": float(latest.get("rent_max", 0) or 0),
    }

def provider_iter(cfg: SearchConfig) -> Iterable[Property]:
    if cfg.scope == "italia":
        cities = ["Milano", "Roma", "Torino", "Bologna", "Napoli"] if (cfg.cities == ["*"] or not cfg.cities) else cfg.cities
        zones = ["Centrale", "Periferia Est", "Università"]
    else:
        cities = [cfg.cities[0] if cfg.cities else "Milano"]
        zones = (cfg.milano_quartieri or ["Centro Storico","Porta Venezia","Isola"])[:3]
    i = 0
    for city in cities:
        for zone in zones:
            i += 1
            price = 230_000 if ("Centro" in zone or zone=="Centrale") else 160_000
            surface = 50 if ("Centro" in zone or zone=="Centrale") else 70
            amenities = 0.85 if ("Centro" in zone) else 0.65
            transport = 0.9 if ("Centro" in zone) else 0.7
            rent_psqm = 22.0 if (city == "Milano" and ("Centro" in zone or zone=="Centrale")) else 18.0
            omi = omi_lookup(city, zone) or {}
            yield Property(
                id=f"P-{i}", title=f"Appartamento {zone}", city=city, zone=zone,
                surface_sqm=surface, price_eur=price,
                amenities_score=amenities, transport_score=transport,
                layout_quality=0.75, rent_market_per_sqm=rent_psqm,
                omi_price_max=omi.get("price_max") or None
            )

def clamp01(x: float) -> float: return max(0.0, min(1.0, x))
def norm(x: float, mid: float, scale: float) -> float:
    return 1 / (1 + math.exp(-(x - mid) / max(scale, 1e-6)))

def compute_kpis(p: Property) -> PropertyWithKPI:
    rent_psqm = p.rent_market_per_sqm or 18.0
    gross_rent_year = rent_psqm * p.surface_sqm * 12
    acquisto_costs = 0.06 * p.price_eur
    manut = 0.01 * p.price_eur
    imu = 0.0
    gestione = 0.06 * gross_rent_year
    vacancy = 0.06 * gross_rent_year
    noi = gross_rent_year - (gestione + vacancy + manut + imu + 1000)
    cedolare = 0.21 * max(noi, 0)
    net_income = noi - cedolare

    cap_rate_gross = gross_rent_year / p.price_eur
    roi_net = net_income / (p.price_eur + acquisto_costs)
    listing_per_sqm = p.price_eur / max(p.surface_sqm, 1)
    resale_price = p.price_eur * 1.02
    roi_flip = (resale_price - (p.price_eur + acquisto_costs)) / (p.price_eur + acquisto_costs)
    discount_vs_omi = 0.0
    if p.omi_price_max:
        discount_vs_omi = (p.omi_price_max - listing_per_sqm) / p.omi_price_max

    score = 0.45 * norm(roi_net * 100, 10, 12) + 0.15 * norm(roi_flip * 100, 5, 8) \
            + 0.15 * (p.amenities_score or 0) + 0.10 * (p.transport_score or 0) \
            + 0.10 * (p.layout_quality or 0) + 0.05 * clamp01(discount_vs_omi)

    return PropertyWithKPI(**p.dict(), cap_rate_gross=cap_rate_gross, roi_net_rent=roi_net, roi_flip=roi_flip, score=score, listing_per_sqm=listing_per_sqm)

app = FastAPI(title="Agente Immobiliare")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

static_dir = pathlib.Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

@app.on_event("startup")
async def startup_event():
    ok = await refresh_omi_from_api()
    if not ok:
        load_omi_from_csv()
    scheduler = AsyncIOScheduler()
    scheduler.add_job(lambda: asyncio.create_task(refresh_omi_from_api()), 'interval', hours=REFRESH_HOURS)
    scheduler.start()

@app.post("/api/search", response_model=list[PropertyWithKPI])
def search(cfg: SearchConfig):
    items = []
    for p in provider_iter(cfg):
        if cfg.budget_min <= p.price_eur <= cfg.budget_max:
            items.append(compute_kpis(p))
    items.sort(key=lambda x: x.score, reverse=True)
    return items

@app.get("/api/refresh")
async def refresh_now():
    ok = await refresh_omi_from_api()
    return {"refreshed": bool(ok), "source": "api" if ok else "csv"}

@app.get("/api/health")
def health():
    return {"status": "ok", "omi_rows": len(OMI_CACHE)}