import json
import os
import time
from typing import Optional

import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

INGESTION_VERSION = "0.1.0"
_app: Optional[FastAPI] = None

KAFKA_BROKER = os.getenv("KAFKA_BROKER", "redpanda:9092")
KAFKA_TOPIC = os.getenv("INGEST_TOPIC", "signals.raw")

def _try_publish(payload: dict) -> bool:
    """Publish to Kafka (Redpanda). Returns True on success, False otherwise."""
    try:
        from kafka import KafkaProducer  # kafka-python
        producer = KafkaProducer(
            bootstrap_servers=KAFKA_BROKER,
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
            linger_ms=50,
        )
        producer.send(KAFKA_TOPIC, payload)
        producer.flush(timeout=2)
        producer.close()
        return True
    except Exception:
        return False

def create_app() -> FastAPI:
    global _app
    if _app is not None:
        return _app

    app = FastAPI(title="OmniLens Ingestion Service", version=INGESTION_VERSION)

    # Enable CORS for browser-triggered ingest during development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # tighten in prod
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok", "version": INGESTION_VERSION, "time": time.time()}

    @app.get("/ingest/usgs-earthquakes", tags=["ingest"])
    def ingest_usgs_earthquakes(magnitude: str = "all", window: str = "hour"):
        """Fetch recent earthquakes from USGS GeoJSON feed and publish each event.

        Query params:
        - magnitude: one of [significant, 4.5, 2.5, 1.0, all] (default: all)
        - window: one of [hour, day, week, month] (default: hour)
        """
        mag = magnitude if magnitude in {"significant", "4.5", "2.5", "1.0", "all"} else "all"
        win = window if window in {"hour", "day", "week", "month"} else "hour"
        url = f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{mag}_{win}.geojson"
        # Some macOS setups with LibreSSL/urllib3 v2 can hang; add a connectivity pre-check and retries
        headers = {"User-Agent": "OmniLens-Ingestion/0.1 (+https://example.com)"}
        last_err = None
        for attempt in range(3):
            try:
                # Preflight TCP connectivity check to fail fast if network/DNS issues
                import socket
                with socket.create_connection(("earthquake.usgs.gov", 443), timeout=5):
                    pass
                resp = requests.get(url, timeout=8, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as e:
                last_err = e
                time.sleep(0.6)
        else:
            raise HTTPException(status_code=502, detail=f"USGS fetch error: {last_err}")

        features = data.get("features", []) or []
        published_count = 0
        for f in features:
            try:
                geom = (f or {}).get("geometry") or {}
                coords = (geom.get("coordinates") or [])
                lon, lat = None, None
                if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                    lon, lat = float(coords[0]), float(coords[1])
                props = (f or {}).get("properties") or {}
                ts_ms = props.get("time")
                ts = int(ts_ms / 1000) if isinstance(ts_ms, (int, float)) else int(time.time())
                payload = {
                    "source": "usgs",
                    "type": "earthquake",
                    "timestamp": ts,
                    "coords": {"lat": lat, "lon": lon} if (lat is not None and lon is not None) else None,
                    "data": {
                        "id": f.get("id"),
                        "mag": props.get("mag"),
                        "place": props.get("place"),
                        "time_ms": ts_ms,
                        "url": props.get("url"),
                    },
                }
                if _try_publish(payload):
                    published_count += 1
            except Exception:
                # Skip malformed entry
                continue

        return {
            "published": published_count > 0,
            "published_count": published_count,
            "count": len(features),
        }

    @app.get("/ingest/firms-wildfires", tags=["ingest"])
    def ingest_firms_wildfires(
        source: str = "viirs",
        region: str = "global",
        provider: str = "geojson",
        dataset: str = "VIIRS_SNPP_NRT",
        area: str = "world",
        days: int = 7,
    ):
        """Fetch active wildfire hotspots from NASA FIRMS and publish as fire signals.

        Params:
        - source: 'viirs' (375m) or 'modis' (1km)
        - region: 'global' or region code (e.g., 'USA') depending on FIRMS dataset
        Note: Using public CSV endpoint; in production, consider authenticated API with API key.
        """
        # Dataset mapping (simplified global 24h)
        # References: https://firms.modaps.eosdis.nasa.gov/download/
        src = source.lower() if source.lower() in {"viirs", "modis"} else "viirs"
        provider = (provider or "geojson").lower()
        headers = {"User-Agent": "OmniLens-Ingestion/0.1"}

        # Branch 1: Tokened area CSV (preferred when available)
        if provider == "area-csv":
            api_key = os.getenv("FIRMS_API_KEY")
            base = os.getenv("FIRMS_AREA_BASE_URL", "https://firms.modaps.eosdis.nasa.gov/api/area/csv")
            if not api_key:
                raise HTTPException(status_code=400, detail="FIRMS_API_KEY not set")
            d = dataset or ("VIIRS_SNPP_NRT" if src == "viirs" else "MODIS_NRT")
            a = area or "world"
            day_window = max(1, min(int(days or 7), 10))
            url = f"{base}/{api_key}/{d}/{a}/{day_window}"

            last_err = None
            csv_text = None
            for attempt in range(3):
                try:
                    resp = requests.get(url, timeout=12, headers=headers)
                    resp.raise_for_status()
                    csv_text = resp.text
                    break
                except Exception as e:
                    last_err = e
                    time.sleep(0.6)
            else:
                raise HTTPException(status_code=502, detail=f"FIRMS area CSV error: {last_err}")

            import csv
            from io import StringIO
            reader = csv.DictReader(StringIO(csv_text))
            published_count = 0
            for row in reader:
                try:
                    lat = float(row.get("latitude")) if row.get("latitude") else None
                    lon = float(row.get("longitude")) if row.get("longitude") else None
                    acq_date = row.get("acq_date")
                    acq_time = row.get("acq_time")
                    ts = int(time.time())
                    if acq_date and acq_time and len(acq_time) >= 3:
                        try:
                            hh = int(acq_time[:-2]); mm = int(acq_time[-2:])
                            from datetime import datetime
                            dt = datetime.strptime(acq_date, "%Y-%m-%d").replace(hour=hh, minute=mm)
                            ts = int(dt.timestamp())
                        except Exception:
                            pass
                    payload = {
                        "source": f"firms-{d.lower()}",
                        "type": "fire",
                        "timestamp": ts,
                        "coords": {"lat": lat, "lon": lon} if (lat is not None and lon is not None) else None,
                        "data": {
                            "brightness": row.get("brightness") or row.get("bright_ti4"),
                            "confidence": row.get("confidence"),
                            "scan": row.get("scan"),
                            "track": row.get("track"),
                            "frp": row.get("frp"),
                            "satellite": row.get("satellite"),
                            "instrument": d,
                            "acq_date": acq_date,
                            "acq_time": acq_time,
                        },
                    }
                    if _try_publish(payload):
                        published_count += 1
                except Exception:
                    continue
            return {"published": published_count > 0, "published_count": published_count}

        # Branch 2: Public GeoJSON (no token)
        if src == "viirs":
            url = "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMGTDL_NRT_Global_24h.geojson"
            fallback_url = "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMGTDL_NRT_Global_7d.geojson"
        else:
            url = "https://firms.modaps.eosdis.nasa.gov/active_fire/c6/geojson/MODIS_C6_Global_24h.geojson"
            fallback_url = "https://firms.modaps.eosdis.nasa.gov/active_fire/c6/geojson/MODIS_C6_Global_7d.geojson"

        last_err = None
        data = None
        for attempt in range(3):
            try:
                resp = requests.get(url, timeout=10, headers=headers)
                if resp.status_code == 404:
                    # Try fallback 7d
                    resp = requests.get(fallback_url, timeout=10, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as e:
                last_err = e
                time.sleep(0.6)
        else:
            raise HTTPException(status_code=502, detail=f"FIRMS fetch error: {last_err}")

        features = (data or {}).get("features", []) or []
        published_count = 0
        for f in features:
            try:
                geom = (f or {}).get("geometry") or {}
                coords = (geom.get("coordinates") or [])
                lon, lat = None, None
                if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                    lon, lat = float(coords[0]), float(coords[1])
                props = (f or {}).get("properties") or {}
                acq_date = props.get("acq_date")  # YYYY-MM-DD
                acq_time = props.get("acq_time")  # HHMM
                # Build timestamp from acq_date and acq_time (UTC assumed)
                ts = int(time.time())
                if acq_date and acq_time and len(acq_time) >= 3:
                    try:
                        hh = int(acq_time[:-2])
                        mm = int(acq_time[-2:])
                        from datetime import datetime
                        dt = datetime.strptime(acq_date, "%Y-%m-%d").replace(hour=hh, minute=mm)
                        ts = int(dt.timestamp())
                    except Exception:
                        pass
                payload = {
                    "source": f"firms-{src}",
                    "type": "fire",
                    "timestamp": ts,
                    "coords": {"lat": lat, "lon": lon} if (lat is not None and lon is not None) else None,
                    "data": {
                        "brightness": props.get("brightness") or props.get("bright_ti4"),
                        "confidence": props.get("confidence"),
                        "scan": props.get("scan"),
                        "track": props.get("track"),
                        "frp": props.get("frp"),
                        "satellite": props.get("satellite"),
                        "instrument": src,
                        "acq_date": acq_date,
                        "acq_time": acq_time,
                    },
                }
                if _try_publish(payload):
                    published_count += 1
            except Exception:
                continue

        return {"published": published_count > 0, "published_count": published_count}

    @app.get("/ingest/openweather-current", tags=["ingest"])
    def ingest_openweather_current(lat: float, lon: float):
        """Fetch current weather from OpenWeather for given lat/lon and optionally publish."""
        api_key = os.getenv("OPENWEATHER_API_KEY")
        if not api_key:
            raise HTTPException(status_code=400, detail="OPENWEATHER_API_KEY not set")

        url = "https://api.openweathermap.org/data/2.5/weather"
        params = {"lat": lat, "lon": lon, "appid": api_key, "units": "metric"}
        try:
            resp = requests.get(url, params=params, timeout=10)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            raise HTTPException(status_code=502, detail=f"OpenWeather fetch error: {str(e)}")

        payload = {
            "source": "openweather",
            "type": "current",
            "timestamp": int(time.time()),
            "coords": {"lat": lat, "lon": lon},
            "data": data,
        }
        published = _try_publish(payload)
        return {"published": published, "city": data.get("name"), "weather": data.get("weather", [])}

    @app.get("/ingest/openmeteo-current", tags=["ingest"])
    def ingest_openmeteo_current(lat: float, lon: float):
        """
        Fetch current weather from Open-Meteo (free, no API key) and optionally publish.
        Docs: https://open-meteo.com/en/docs
        """
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": lat,
            "longitude": lon,
            "current_weather": True,
            "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_gusts_10m",
        }
        try:
            resp = requests.get(url, params=params, timeout=10)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            raise HTTPException(status_code=502, detail=f"Open-Meteo fetch error: {str(e)}")

        payload = {
            "source": "open-meteo",
            "type": "current",
            "timestamp": int(time.time()),
            "coords": {"lat": lat, "lon": lon},
            "data": data,
        }
        published = _try_publish(payload)
        current = data.get("current_weather", {})
        return {
            "published": published,
            "temperature_c": current.get("temperature"),
            "windspeed_mps": current.get("windspeed"),
            "time": current.get("time"),
        }

    @app.get("/ingest/eonet-events", tags=["ingest"])
    def ingest_eonet_events(status: str = "open", days: int = 30, limit: int = 200, category: Optional[str] = None):
        """
        Fetch events from NASA EONET v3 and publish each geometry as a signal.
        - status: open | closed | all
        - days: lookback window
        - limit: max events
        - category: optional category filter (e.g., wildfire, flood, severeStorms)
        Docs: https://eonet.gsfc.nasa.gov/docs/v3
        """
        import requests
        base = "https://eonet.gsfc.nasa.gov/api/v3/events"
        params = {"status": status, "days": max(1, min(days, 365)), "limit": max(1, min(limit, 2000))}
        if category:
            params["category"] = category
        headers = {"User-Agent": "OmniLens-Ingestion/0.1"}
        last_err = None
        data = None
        for attempt in range(3):
            try:
                resp = requests.get(base, params=params, headers=headers, timeout=12)
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as e:
                last_err = e
                time.sleep(0.6)
        else:
            raise HTTPException(status_code=502, detail=f"EONET fetch error: {last_err}")

        events = (data or {}).get("events", []) or []
        written = 0
        for ev in events:
            try:
                cats = ev.get("categories", []) or []
                typ = (cats[0].get("id") or cats[0].get("title")).lower() if cats else "event"
                # Map some common categories to our canonical types
                type_map = {
                    "wildfires": "fire",
                    "wildfire": "fire",
                    "floods": "flood",
                    "flood": "flood",
                    "severestorms": "storm",
                    "severe storms": "storm",
                }
                canonical = type_map.get(typ.replace(" ", ""), typ)
                geoms = ev.get("geometry", []) or []
                for g in geoms:
                    coords = g.get("coordinates")
                    lat = lon = None
                    if isinstance(coords, (list, tuple)):
                        # Point [lon, lat]
                        if len(coords) >= 2 and isinstance(coords[0], (int, float)):
                            lon = float(coords[0]); lat = float(coords[1])
                        # Polygon [[[lon, lat], ...]] -> pick first
                        elif len(coords) > 0 and isinstance(coords[0], (list, tuple)) and len(coords[0]) > 0:
                            first = coords[0][0]
                            if isinstance(first, (list, tuple)) and len(first) >= 2:
                                lon = float(first[0]); lat = float(first[1])
                    ts_iso = g.get("date")
                    ts = int(time.time())
                    if ts_iso:
                        try:
                            from datetime import datetime
                            ts = int(datetime.fromisoformat(ts_iso.replace("Z", "+00:00")).timestamp())
                        except Exception:
                            pass
                    payload = {
                        "source": "eonet",
                        "type": canonical,
                        "timestamp": ts,
                        "coords": {"lat": lat, "lon": lon} if (lat is not None and lon is not None) else None,
                        "data": {
                            "id": ev.get("id"),
                            "title": ev.get("title"),
                            "categories": cats,
                            "link": ev.get("link"),
                        },
                    }
                    if _try_publish(payload):
                        written += 1
            except Exception:
                continue
        return {"published": written > 0, "published_count": written, "events": len(events)}

    @app.get("/ingest/gdelt-news", tags=["ingest"])
    def ingest_gdelt_news(query: Optional[str] = None, hours: int = 6, max_items: int = 100):
        """
        Fetch recent global news using GDELT 2.0 DOC API (JSON) and publish per-article summaries.
        Docs: https://blog.gdeltproject.org/gdelt-2-0-api-debuts/
        """
        # GDELT DOC API ArtList JSON
        base = "https://api.gdeltproject.org/api/v2/doc/doc"
        params = {
            "format": "json",
            "mode": "ArtList",
            "timespan": f"{max(1, min(hours, 24))}h",
            "sort": "DateDesc",
            "maxrecords": str(max(1, min(max_items, 250))),
        }
        if query:
            params["query"] = query
        headers = {"User-Agent": "OmniLens-Ingestion/0.1"}
        last_err = None
        data = None
        for attempt in range(3):
            try:
                resp = requests.get(base, params=params, timeout=12, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as e:
                last_err = e
                time.sleep(0.6)
        else:
            raise HTTPException(status_code=502, detail=f"GDELT JSON fetch error: {last_err}")

        articles = (data or {}).get("articles", []) or []
        published_count = 0
        for art in articles[:max(1, min(max_items, 1000))]:
            try:
                title = art.get("title")
                url = art.get("url")
                source = art.get("source")
                lang = art.get("lang")
                ts = int(time.time())
                payload = {
                    "source": "gdelt",
                    "type": "news",
                    "timestamp": ts,
                    "coords": None,
                    "data": {
                        "title": title,
                        "url": url,
                        "source": source,
                        "lang": lang,
                        "query": query,
                    },
                }
                if _try_publish(payload):
                    published_count += 1
            except Exception:
                continue
        return {"published": published_count > 0, "published_count": published_count, "articles": len(articles)}

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": "omnilens-ingestion", "version": INGESTION_VERSION}

    _app = app
    return app

app = create_app()
