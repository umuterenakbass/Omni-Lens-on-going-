from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import os
import httpx
import psycopg2
import psycopg2.extras
from urllib.parse import urlparse
import time
from typing import Optional, List

from backend.common.config import get_settings, Settings
from .models import HealthResponse, ConfigSnapshot, IncidentListResponse, Incident, OrchestrateRequest

GATEWAY_VERSION = "0.1.0"


def create_app() -> FastAPI:
    app = FastAPI(title="OmniLens Gateway", version=GATEWAY_VERSION)

    # Enable CORS for local frontend development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # tighten in prod
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health():
        return HealthResponse(status="ok", version=GATEWAY_VERSION, time=time.time())

    @app.get("/config", response_model=ConfigSnapshot, tags=["system"])
    def config(settings: Settings = Depends(get_settings)):
        # expose only non-sensitive fields
        return ConfigSnapshot(
            app_env=settings.app_env,
            app_name=settings.app_name,
            log_level=settings.log_level,
            vision_zero_shot_model=settings.vision_zero_shot_model,
            text_summary_model=settings.text_summary_model,
            zero_shot_text_model=settings.zero_shot_text_model,
            sentence_embed_model=settings.sentence_embed_model,
            asr_model=settings.asr_model,
            audio_event_model=settings.audio_event_model,
            default_forecast_horizon_minutes=settings.default_forecast_horizon_minutes,
            request_timeout_seconds=settings.request_timeout_seconds,
            max_concurrent_inference=settings.max_concurrent_inference,
        )

    @app.get("/incidents", response_model=IncidentListResponse, tags=["incidents"])
    def list_incidents():
        # Placeholder: later query DB
        sample: list[Incident] = []
        return IncidentListResponse(incidents=sample, count=len(sample))

    @app.post("/orchestrate/score", tags=["orchestrate"])
    async def orchestrate_score(req: OrchestrateRequest):
        """
        Calls internal services (vision, NLP, prediction) and fuses results via Fusion.
        Any missing modality is skipped.
        """
        image_url = req.image_url
        text = req.text
        candidate_labels = req.candidate_labels
        prediction_baseline = req.prediction_baseline

        vision_labels = None
        nlp_labels = None
        audio_events = None  # future: call audio service
        pred_risk = None

        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        async with httpx.AsyncClient(timeout=timeout) as client:
            # Vision
            if image_url and candidate_labels:
                try:
                    vresp = await client.post(
                        os.getenv("VISION_URL", "http://vision:8010") + "/classify-image",
                        json={"image_url": image_url, "candidate_labels": candidate_labels},
                    )
                    vresp.raise_for_status()
                    data = vresp.json()
                    vision_labels = data.get("labels")
                except Exception:
                    vision_labels = None

            # NLP
            if text and candidate_labels:
                try:
                    nresp = await client.post(
                        os.getenv("NLP_URL", "http://nlp:8020") + "/classify-text",
                        json={"text": text, "candidate_labels": candidate_labels},
                    )
                    nresp.raise_for_status()
                    data = nresp.json()
                    nlp_labels = data.get("labels")
                except Exception:
                    nlp_labels = None

            # Prediction (use provided baseline for now)
            if prediction_baseline is not None:
                pred_risk = prediction_baseline

            # Fusion
            try:
                fresp = await client.post(
                    os.getenv("FUSION_URL", "http://fusion:8040") + "/score",
                    json={
                        "vision_labels": vision_labels,
                        "nlp_labels": nlp_labels,
                        "audio_events": audio_events,
                        "prediction_risk": pred_risk,
                    },
                )
                fresp.raise_for_status()
                return fresp.json()
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"Fusion error: {str(e)}")

    @app.get("/", include_in_schema=False)
    def root():
        return JSONResponse({"service": "omnilens-gateway", "version": GATEWAY_VERSION})

    @app.get("/admin/ingest/usgs", tags=["admin"])
    async def admin_ingest_usgs(magnitude: str = "all", window: str = "day"):
        """Proxy to ingestion service to trigger USGS ingest from the backend (avoids browser CORS)."""
        mag = magnitude if magnitude in {"significant", "4.5", "2.5", "1.0", "all"} else "all"
        win = window if window in {"hour", "day", "week", "month"} else "day"
        base = os.getenv("INGESTION_URL", "http://127.0.0.1:8050")
        url = f"{base}/ingest/usgs-earthquakes?magnitude={mag}&window={win}"
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError as e:
            # Fallback: fetch USGS directly so the frontend gets 200 and can proceed, even if ingestion is down.
            feed_url = f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{mag}_{win}.geojson"
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    fresp = await client.get(feed_url)
                    fresp.raise_for_status()
                    data = fresp.json()
            except httpx.HTTPError as fe:
                err_type = type(fe).__name__
                detail = getattr(fe, "message", None) or str(fe) or "unknown"
                raise HTTPException(status_code=502, detail=f"USGS fetch error ({err_type}): {detail}")

            features = (data or {}).get("features", []) or []
            items = []
            for f in features:
                try:
                    props = (f or {}).get("properties") or {}
                    geom = (f or {}).get("geometry") or {}
                    coords = (geom.get("coordinates") or [])
                    lon, lat = None, None
                    if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                        lon, lat = float(coords[0]), float(coords[1])
                    items.append({
                        "id": f.get("id"),
                        "mag": props.get("mag"),
                        "place": props.get("place"),
                        "time_ms": props.get("time"),
                        "lat": lat,
                        "lon": lon,
                    })
                except Exception:
                    continue
            return {"fallback": True, "count": len(items), "items": items, "feed": feed_url}

    @app.get("/admin/ingest/firms", tags=["admin"])
    async def admin_ingest_firms(
        source: str = "viirs",
        provider: str = "geojson",  # geojson | area-csv
        dataset: str = "VIIRS_SNPP_NRT",
        area: str = "world",
        days: int = 7,
    ):
        """Proxy to ingestion service to trigger FIRMS wildfires ingest; falls back to direct fetch if down.

        When provider=area-csv, the ingestion service will use FIRMS area CSV with env FIRMS_API_KEY.
        """
        src = source if source in {"viirs", "modis"} else "viirs"
        base = os.getenv("INGESTION_URL", "http://127.0.0.1:8050")
        q = f"source={src}&provider={provider}&dataset={dataset}&area={area}&days={max(1, min(days, 10))}"
        url = f"{base}/ingest/firms-wildfires?{q}"
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError:
            # Fallback: fetch FIRMS CSV directly and return simplified items
            firms_urls = [
                (
                    "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMGTDL_NRT_Global_24h.geojson"
                    if src == "viirs"
                    else "https://firms.modaps.eosdis.nasa.gov/active_fire/c6/geojson/MODIS_C6_Global_24h.geojson"
                ),
            ]
            # Try alternate daily feeds if 24h is unavailable
            firms_urls.append(
                "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMGTDL_NRT_Global_7d.geojson"
                if src == "viirs"
                else "https://firms.modaps.eosdis.nasa.gov/active_fire/c6/geojson/MODIS_C6_Global_7d.geojson"
            )
            try:
                # Preflight TCP connectivity (fail fast)
                import socket
                with socket.create_connection(("firms.modaps.eosdis.nasa.gov", 443), timeout=5):
                    pass
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                    data = None
                    used_url = None
                    last_err = None
                    for u in firms_urls:
                        try:
                            r = await client.get(u)
                            r.raise_for_status()
                            data = r.json()
                            used_url = u
                            break
                        except httpx.HTTPError as e:
                            last_err = e
                            continue
                    if data is None:
                        raise last_err or HTTPException(status_code=502, detail="FIRMS fetch failed")
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"FIRMS fetch error: {str(e)}")
            features = (data or {}).get("features", []) or []
            items = []
            for f in features:
                try:
                    geom = (f or {}).get("geometry") or {}
                    coords = (geom.get("coordinates") or [])
                    lon, lat = None, None
                    if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                        lon, lat = float(coords[0]), float(coords[1])
                    props = (f or {}).get("properties") or {}
                    items.append({
                        "lat": lat, "lon": lon,
                        "acq_date": props.get("acq_date"),
                        "acq_time": props.get("acq_time"),
                        "confidence": props.get("confidence"),
                        "brightness": props.get("brightness") or props.get("bright_ti4"),
                    })
                except Exception:
                    continue
            return {"fallback": True, "count": len(items), "items": items, "feed": used_url}

    @app.get("/admin/ingest/eonet", tags=["admin"])
    async def admin_ingest_eonet(status: str = "open", days: int = 30, limit: int = 200, category: Optional[str] = None):
        """Proxy to ingestion to trigger EONET ingest; fallback to direct fetch if ingestion is down."""
        base = os.getenv("INGESTION_URL", "http://127.0.0.1:8050")
        q = f"status={status}&days={max(1, min(days, 365))}&limit={max(1, min(limit, 2000))}"
        if category:
            q += f"&category={category}"
        url = f"{base}/ingest/eonet-events?{q}"
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError:
            # Fallback: fetch EONET directly
            api = "https://eonet.gsfc.nasa.gov/api/v3/events"
            params = {"status": status, "days": max(1, min(days, 365)), "limit": max(1, min(limit, 2000))}
            if category:
                params["category"] = category
            try:
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                    r = await client.get(api, params=params)
                    r.raise_for_status()
                    data = r.json()
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"EONET fetch error: {str(e)}")
            events = (data or {}).get("events", []) or []
            items = []
            for ev in events:
                try:
                    cats = ev.get("categories", []) or []
                    typ = (cats[0].get("id") or cats[0].get("title")).lower() if cats else "event"
                    type_map = {"wildfires": "fire", "wildfire": "fire", "floods": "flood", "flood": "flood", "severestorms": "storm"}
                    canonical = type_map.get(typ.replace(" ", ""), typ)
                    geoms = ev.get("geometry", []) or []
                    for g in geoms:
                        coords = g.get("coordinates")
                        lat = lon = None
                        if isinstance(coords, (list, tuple)):
                            if len(coords) >= 2 and isinstance(coords[0], (int, float)):
                                lon = float(coords[0]); lat = float(coords[1])
                            elif len(coords) > 0 and isinstance(coords[0], (list, tuple)) and len(coords[0]) > 0:
                                first = coords[0][0]
                                if isinstance(first, (list, tuple)) and len(first) >= 2:
                                    lon = float(first[0]); lat = float(first[1])
                        items.append({
                            "lat": lat, "lon": lon, "title": ev.get("title"), "type": canonical,
                            "date": g.get("date"),
                        })
                except Exception:
                    continue
            return {"fallback": True, "count": len(items), "items": items}

    @app.get("/signals/live/eonet", tags=["signals"])
    async def signals_live_eonet(status: str = "open", days: int = 30, limit: int = 200, category: Optional[str] = None):
        """Fetch EONET events directly for UI testing."""
        api = "https://eonet.gsfc.nasa.gov/api/v3/events"
        params = {"status": status, "days": max(1, min(days, 365)), "limit": max(1, min(limit, 2000))}
        if category:
            params["category"] = category
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                r = await client.get(api, params=params)
                r.raise_for_status()
                data = r.json()
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"EONET fetch error: {str(e)}")
        events = (data or {}).get("events", []) or []
        items = []
        for ev in events:
            try:
                cats = ev.get("categories", []) or []
                typ = (cats[0].get("id") or cats[0].get("title")).lower() if cats else "event"
                type_map = {"wildfires": "fire", "wildfire": "fire", "floods": "flood", "flood": "flood", "severestorms": "storm"}
                canonical = type_map.get(typ.replace(" ", ""), typ)
                geoms = ev.get("geometry", []) or []
                for g in geoms:
                    coords = g.get("coordinates")
                    lat = lon = None
                    if isinstance(coords, (list, tuple)):
                        if len(coords) >= 2 and isinstance(coords[0], (int, float)):
                            lon = float(coords[0]); lat = float(coords[1])
                        elif len(coords) > 0 and isinstance(coords[0], (list, tuple)) and len(coords[0]) > 0:
                            first = coords[0][0]
                            if isinstance(first, (list, tuple)) and len(first) >= 2:
                                lon = float(first[0]); lat = float(first[1])
                    items.append({
                        "lat": lat, "lon": lon, "title": ev.get("title"), "type": canonical,
                        "date": g.get("date"),
                    })
            except Exception:
                continue
        return {"count": len(items), "items": items}

    @app.post("/admin/persist/eonet", tags=["admin"])
    async def admin_persist_eonet(status: str = "open", days: int = 30, limit: int = 200, category: Optional[str] = None, source: str = "eonet"):
        """Fetch EONET events and persist normalized rows directly to Postgres raw_signals.

        Normalization:
        - type: canonicalized from category (wildfires->fire, floods->flood, severestorms->storm)
        - coords: if a simple point is present, use it; if polygon/linestring, compute a simple centroid of first ring
        - timestamp: use geometry date (ISO) if available, else now
        """
        # 1) Fetch live items using existing function
        live = await signals_live_eonet(status=status, days=days, limit=limit, category=category)
        items = live.get("items", []) if isinstance(live, dict) else []

        # 2) Prepare DB helpers
        def _pg_conn_from_settings(settings: Settings):
            dsn = settings.database_url
            parsed = urlparse(dsn)
            user = parsed.username
            password = parsed.password
            host = parsed.hostname or "postgres"
            port = parsed.port or 5432
            db = (parsed.path or "/omnilens").lstrip("/")
            return psycopg2.connect(host=host, port=port, user=user, password=password, dbname=db)

        TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS raw_signals (
            id BIGSERIAL PRIMARY KEY,
            source TEXT,
            type TEXT,
            timestamp BIGINT,
            coords JSONB,
            payload JSONB NOT NULL,
            ingested_at TIMESTAMPTZ DEFAULT NOW()
        );
        """
        INSERT_SQL = """
        INSERT INTO raw_signals (source, type, timestamp, coords, payload)
        VALUES (%s, %s, %s, %s, %s);
        """

        def _centroid_from_payload(it: dict) -> Optional[dict]:
            """Compute a simple centroid if lat/lon missing but payload contains polygon-like coordinates.
            Expected shapes: payload.geometry.coordinates ([[[lon,lat], ...]]) or similar.
            """
            # If lat/lon already present, return directly
            lat = it.get("lat"); lon = it.get("lon")
            if lat is not None and lon is not None:
                try:
                    return {"lat": float(lat), "lon": float(lon)}
                except Exception:
                    return None
            # Try common nested coordinate shapes from EONET
            coords = None
            g = it.get("geometry") or {}
            coords = g.get("coordinates") if isinstance(g, dict) else it.get("coordinates")
            if isinstance(coords, (list, tuple)) and coords:
                # Case A: [lon, lat]
                first = coords
                if len(first) >= 2 and isinstance(first[0], (int, float)):
                    try:
                        return {"lat": float(first[1]), "lon": float(first[0])}
                    except Exception:
                        pass
                # Case B: [[[lon,lat], ...]] polygon ring
                try:
                    ring = None
                    if isinstance(coords[0], (list, tuple)) and len(coords[0]) > 0:
                        # Could be [ [lon,lat], ... ] or [ [ [lon,lat], ... ] ]
                        if isinstance(coords[0][0], (list, tuple)):
                            ring = coords[0]
                        else:
                            ring = coords
                    if ring:
                        xs = [float(p[0]) for p in ring if isinstance(p, (list, tuple)) and len(p) >= 2]
                        ys = [float(p[1]) for p in ring if isinstance(p, (list, tuple)) and len(p) >= 2]
                        if xs and ys:
                            cx = sum(xs) / len(xs); cy = sum(ys) / len(ys)
                            return {"lat": cy, "lon": cx}
                except Exception:
                    pass
            return None

        # 3) Insert
        persisted = 0
        warnings: list[str] = []
        try:
            settings: Settings = get_settings()
            conn = _pg_conn_from_settings(settings)
            cur = conn.cursor()
            cur.execute(TABLE_SQL)
            conn.commit()
            for it in items:
                try:
                    # Determine type
                    typ = (it.get("type") or "event").lower()
                    type_map = {"wildfires": "fire", "wildfire": "fire", "floods": "flood", "flood": "flood", "severestorms": "storm"}
                    canonical = type_map.get(typ.replace(" ", ""), typ)

                    # coords
                    c = _centroid_from_payload(it)
                    coords_json = psycopg2.extras.Json(c) if c else None

                    # timestamp: try item date string
                    ts_val = int(time.time() * 1000)
                    try:
                        import datetime
                        dstr = it.get("date") or it.get("time")
                        if dstr:
                            # Accept ISO formats
                            dt = datetime.datetime.fromisoformat(dstr.replace("Z", "+00:00"))
                            ts_val = int(dt.timestamp() * 1000)
                    except Exception:
                        pass

                    payload = psycopg2.extras.Json(it)
                    cur.execute(INSERT_SQL, (source, canonical, ts_val, coords_json if coords_json is not None else None, payload))
                    persisted += 1
                except Exception as row_err:
                    warnings.append(f"row-insert-failed: {row_err}")
            conn.commit()
            cur.close(); conn.close()
        except Exception as e:
            return {"written": 0, "warning": f"DB persist failed: {e}", "fetched": len(items)}

        return {"written": persisted, "fetched": len(items), "warnings": warnings}

    @app.get("/admin/ingest/news", tags=["admin"]) 
    async def admin_ingest_news(query: Optional[str] = None, hours: int = 6, max_items: int = 100):
        """Proxy to ingestion to trigger GDELT-based news ingest; fallback: call GDELT JSON directly."""
        # Normalize GDELT query syntax: if OR terms are present without grouping, wrap in parentheses
        def _normalize_gdelt_query(q: Optional[str]) -> Optional[str]:
            if not q:
                return q
            uq = q.strip()
            # Check case-insensitively for OR with no parentheses present
            if " OR " in uq.upper() and "(" not in uq and ")" not in uq:
                return f"({uq})"
            return uq
        query = _normalize_gdelt_query(query)
        base = os.getenv("INGESTION_URL", "http://127.0.0.1:8050")
        q = f"hours={max(1, min(hours, 24))}&max_items={max(1, min(max_items, 1000))}"
        if query:
            q += f"&query={query}"
        url = f"{base}/ingest/gdelt-news?{q}"
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError:
            # Fallback: fetch GDELT DOC JSON (ArtList) directly
            gdelt = "https://api.gdeltproject.org/api/v2/doc/doc"
            params = {
                "format": "json",
                "mode": "ArtList",
                "timespan": f"{max(1, min(hours, 24))}h",
                "sort": "DateDesc",
                "maxrecords": str(max(1, min(max_items, 250))),
            }
            if query:
                params["query"] = query
            try:
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                    r = await client.get(gdelt, params=params)
                    r.raise_for_status()
                    # Some GDELT servers send text/plain
                    data = r.json() if "application/json" in (r.headers.get("Content-Type", "").lower()) else __import__("json").loads(r.text)
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"GDELT fetch error: {str(e)}")
            except Exception as e:
                raise HTTPException(status_code=502, detail=f"GDELT parse error: {str(e)}")
            return {"fallback": True, "items": (data or {}).get("articles", [])}

    @app.get("/signals/live/news", tags=["signals"])
    async def signals_live_news(query: Optional[str] = None, hours: int = 6, max_items: int = 100):
        """Fetch recent news via GDELT (multiple endpoints) and return simple article items.

        Strategy:
        1) Try DOC ArtList JSON
        2) Fallback to Events Search JSON
        3) Fallback to DOC API JSON
        If all fail, return an empty list with a warning instead of 502.
        """
        # Normalize GDELT query syntax: wrap ungrouped OR expressions in parentheses
        def _normalize_gdelt_query(q: Optional[str]) -> str:
            if not q:
                return "(incident OR disaster OR earthquake OR flood OR fire OR storm)"
            uq = q.strip()
            if " OR " in uq.upper() and "(" not in uq and ")" not in uq:
                return f"({uq})"
            return uq
        effective_query = _normalize_gdelt_query(query)
        timespan = f"{max(1, min(hours, 24))}h"
        maxrecs = str(max(1, min(max_items, 250)))

        candidates = [
            ("https://api.gdeltproject.org/api/v2/doc/doc", {
                "format": "json", "mode": "ArtList", "timespan": timespan, "sort": "DateDesc",
                "maxrecords": maxrecs, "query": effective_query,
            }, "articles"),
        ]

        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        items: list[dict] = []
        last_error: Optional[str] = None
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
            for url, params, key in candidates:
                try:
                    r = await client.get(url, params=params)
                    r.raise_for_status()
                    ct = r.headers.get("Content-Type", "")
                    text = r.text
                    data = None
                    if "application/json" in ct.lower():
                        data = r.json()
                    else:
                        try:
                            import json as _json
                            data = _json.loads(text)
                        except Exception:
                            last_error = f"Non-JSON from {url}: {text[:160]}"
                            continue
                    rows = (data or {}).get(key, []) or []
                    # Normalize to common fields
                    for a in rows[:max(1, min(max_items, 1000))]:
                        title = a.get("title") or a.get("DocumentTitle") or a.get("EventRootCode") or "news"
                        urlf = a.get("url") or a.get("SourceURL")
                        src = a.get("source") or a.get("domain") or a.get("SourceCommonName")
                        lang = a.get("lang") or a.get("language")
                        items.append({
                            "title": title,
                            "url": urlf,
                            "source": src,
                            "lang": lang,
                            "type": "news",
                        })
                    if items:
                        break
                except httpx.HTTPError as e:
                    # Avoid leaking full URL noise to clients; keep a concise hint
                    last_error = f"GDELT error: {e.__class__.__name__}"
                    continue

        if not items:
            # Second chance: broaden window to 24h for ArtList only
            try:
                broader = {"format": "json", "mode": "ArtList", "timespan": "24h", "sort": "DateDesc", "maxrecords": maxrecs, "query": effective_query}
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                    r2 = await client.get("https://api.gdeltproject.org/api/v2/doc/doc", params=broader)
                    r2.raise_for_status()
                    data2 = r2.json() if "application/json" in (r2.headers.get("Content-Type", "").lower()) else __import__("json").loads(r2.text)
                    rows2 = (data2 or {}).get("articles", []) or []
                    for a in rows2[:max(1, min(max_items, 1000))]:
                        title = a.get("title") or a.get("DocumentTitle") or "news"
                        urlf = a.get("url") or a.get("SourceURL")
                        src = a.get("source") or a.get("domain") or a.get("SourceCommonName")
                        lang = a.get("lang") or a.get("language")
                        items.append({"title": title, "url": urlf, "source": src, "lang": lang, "type": "news"})
            except Exception:
                pass
        if not items:
            # Gracefully return empty list with warning to avoid UI errors
            warn = last_error or "No news items returned from GDELT"
            return {"count": 0, "items": [], "warning": warn}
        return {"count": len(items), "items": items}

    @app.get("/signals/live/news_geo", tags=["signals"])
    async def signals_live_news_geo(query: Optional[str] = None, hours: int = 6, max_items: int = 200):
        """Fetch geo-tagged news as pins using GDELT Geo API (GeoJSON) and return normalized items.

        Endpoint: https://api.gdeltproject.org/api/v2/geo/geo
        Params: query, timespan=Nh, format=GeoJSON, maxrecords
        We normalize to: {lat, lon, title, url, source}
        """
        # Normalize OR queries
        def _normalize_gdelt_query(q: Optional[str]) -> str:
            if not q:
                return "(incident OR disaster OR earthquake OR flood OR fire OR storm)"
            uq = q.strip()
            if " OR " in uq.upper() and "(" not in uq and ")" not in uq:
                return f"({uq})"
            return uq

        effective_query = _normalize_gdelt_query(query)
        timespan = f"{max(1, min(hours, 24))}h"
        maxrecs = str(max(1, min(max_items, 500)))

        url = "https://api.gdeltproject.org/api/v2/geo/geo"
        params = {"query": effective_query, "timespan": timespan, "format": "GeoJSON", "maxrecords": maxrecs}
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))

        async def _fetch_geo(p):
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                r = await client.get(url, params=p)
                r.raise_for_status()
                # Some responses might be text/plain
                return r.json() if "application/json" in (r.headers.get("Content-Type", "").lower()) else __import__("json").loads(r.text)

        data = None
        last_err = None
        try:
            data = await _fetch_geo(params)
        except Exception as e:
            last_err = e

        # If empty or error, broaden to 24h once
        features = (data or {}).get("features", []) if isinstance(data, dict) else []
        if not features:
            try:
                broader = dict(params)
                broader["timespan"] = "24h"
                data = await _fetch_geo(broader)
                features = (data or {}).get("features", []) if isinstance(data, dict) else []
            except Exception as e:
                last_err = e

        items: List[dict] = []
        for f in (features or [])[:max(1, min(max_items, 1000))]:
            try:
                geom = f.get("geometry") or {}
                coords = geom.get("coordinates") or []
                lon = float(coords[0]) if isinstance(coords, (list, tuple)) and len(coords) >= 2 else None
                lat = float(coords[1]) if isinstance(coords, (list, tuple)) and len(coords) >= 2 else None
                props = f.get("properties") or {}
                title = props.get("title") or props.get("DocumentTitle") or props.get("name") or "news"
                urlf = props.get("url") or props.get("SourceURL")
                src = props.get("source") or props.get("domain") or props.get("SourceCommonName")
                items.append({"lat": lat, "lon": lon, "title": title, "url": urlf, "source": src, "type": "news"})
            except Exception:
                continue

        if not items:
            warn = f"No geo news items. {last_err}" if last_err else "No geo news items returned from GDELT"
            return {"count": 0, "items": [], "warning": warn}
        return {"count": len(items), "items": items}

    @app.post("/admin/persist/news_geo", tags=["admin"])
    async def admin_persist_news_geo(query: Optional[str] = None, hours: int = 6, max_items: int = 200, source: str = "gdelt"):
        """Fetch geo-tagged news (like /signals/live/news_geo) and persist directly into Postgres raw_signals.

        This bypasses Kafka/Redpanda for local development. It will auto-create raw_signals if missing.
        """
        # 1) Fetch items via the same logic as signals_live_news_geo
        live = await signals_live_news_geo(query=query, hours=hours, max_items=max_items)
        items = live.get("items", []) if isinstance(live, dict) else []

        # 2) Connect to Postgres using DATABASE_URL from settings and ensure table exists
        def _pg_conn_from_settings(settings: Settings):
            dsn = settings.database_url
            parsed = urlparse(dsn)
            user = parsed.username
            password = parsed.password
            host = parsed.hostname or "postgres"
            port = parsed.port or 5432
            db = (parsed.path or "/omnilens").lstrip("/")
            return psycopg2.connect(host=host, port=port, user=user, password=password, dbname=db)

        TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS raw_signals (
            id BIGSERIAL PRIMARY KEY,
            source TEXT,
            type TEXT,
            timestamp BIGINT,
            coords JSONB,
            payload JSONB NOT NULL,
            ingested_at TIMESTAMPTZ DEFAULT NOW()
        );
        """
        INSERT_SQL = """
        INSERT INTO raw_signals (source, type, timestamp, coords, payload)
        VALUES (%s, %s, %s, %s, %s);
        """

        persisted = 0
        warnings: list[str] = []
        try:
            settings: Settings = get_settings()
            conn = _pg_conn_from_settings(settings)
            cur = conn.cursor()
            cur.execute(TABLE_SQL)
            conn.commit()
            # 3) Normalize and insert rows
            for it in items:
                try:
                    lat = it.get("lat")
                    lon = it.get("lon")
                    coords = None
                    if lat is not None and lon is not None:
                        coords = psycopg2.extras.Json({"lat": lat, "lon": lon})
                    payload = psycopg2.extras.Json(it)
                    # Use current time as timestamp if not present
                    ts = int(time.time() * 1000)
                    cur.execute(INSERT_SQL, (source, "news", ts, coords if coords is not None else None, payload))
                    persisted += 1
                except Exception as row_err:
                    warnings.append(f"row-insert-failed: {row_err}")
            conn.commit()
            cur.close(); conn.close()
        except Exception as e:
            return {"written": 0, "warning": f"DB persist failed: {e}", "fetched": len(items)}

        return {"written": persisted, "fetched": len(items), "warnings": warnings}

    @app.get("/signals/live/firms", tags=["signals"])
    async def signals_live_firms(
        source: str = "viirs",
        provider: str = "geojson",  # geojson | area-csv
        dataset: str = "VIIRS_SNPP_NRT",
        area: str = "world",
        days: int = 7,
    ):
        """Fetch FIRMS wildfire hotspots directly for UI testing (bypass ingestion/Kafka).

        Supports two providers:
        - geojson (public, flaky): tries multiple global 24h/7d feeds
        - area-csv (authenticated): uses FIRMS API key and returns reliable CSV results
        """
        src = source if source in {"viirs", "modis"} else "viirs"
        prov = provider.lower() if provider else "geojson"

        # Branch A: Authenticated Area CSV (preferred when FIRMS_API_KEY is set)
        if prov == "area-csv":
            api_key = os.getenv("FIRMS_API_KEY")
            base = os.getenv("FIRMS_AREA_BASE_URL", "https://firms.modaps.eosdis.nasa.gov/api/area/csv")
            if not api_key:
                raise HTTPException(status_code=400, detail="FIRMS_API_KEY not set")
            d = dataset or ("VIIRS_SNPP_NRT" if src == "viirs" else "MODIS_NRT")
            a = area or "world"
            day_window = max(1, min(int(days or 7), 10))
            url = f"{base}/{api_key}/{d}/{a}/{day_window}"
            timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
            try:
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                    r = await client.get(url)
                    r.raise_for_status()
                    csv_text = r.text
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"FIRMS area CSV error: {str(e)}")
            # Parse CSV
            import csv
            from io import StringIO
            reader = csv.DictReader(StringIO(csv_text))
            items: list[dict] = []
            for row in reader:
                try:
                    lat = float(row.get("latitude")) if row.get("latitude") else None
                    lon = float(row.get("longitude")) if row.get("longitude") else None
                    items.append({
                        "lat": lat, "lon": lon,
                        "acq_date": row.get("acq_date"),
                        "acq_time": row.get("acq_time"),
                        "confidence": row.get("confidence"),
                        "brightness": row.get("brightness") or row.get("bright_ti4"),
                    })
                except Exception:
                    continue
            return {"count": len(items), "items": items, "provider": "area-csv", "feed": url}

        # Branch B: Public GeoJSON (no token)
        firms_urls: list[str] = []
        if src == "viirs":
            # Common VIIRS product names (some mirrors use VNP14IMGTDL_NRT, others VNP14IMG_NRT)
            firms_urls += [
                "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMGTDL_NRT_Global_24h.geojson",
                "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMG_NRT_Global_24h.geojson",
                "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMGTDL_NRT_Global_7d.geojson",
                "https://firms.modaps.eosdis.nasa.gov/active_fire/viirs/geojson/VNP14IMG_NRT_Global_7d.geojson",
            ]
        else:
            firms_urls += [
                "https://firms.modaps.eosdis.nasa.gov/active_fire/c6/geojson/MODIS_C6_Global_24h.geojson",
                "https://firms.modaps.eosdis.nasa.gov/active_fire/c6/geojson/MODIS_C6_Global_7d.geojson",
            ]
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        data = None
        used_url = None
        last_err = None
        attempted: list[str] = []
        # Try fetch without hard failing on connectivity issues; return warning if unreachable
        try:
            # Optional: preflight TCP connectivity (non-fatal)
            try:
                import socket
                with socket.create_connection(("firms.modaps.eosdis.nasa.gov", 443), timeout=5):
                    pass
            except Exception as preflight_err:
                last_err = preflight_err

            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "OmniLens-Gateway/0.1"}) as client:
                for u in firms_urls:
                    try:
                        attempted.append(u)
                        r = await client.get(u)
                        r.raise_for_status()
                        # Some servers may return text/plain
                        ct = r.headers.get("Content-Type", "").lower()
                        if "application/json" in ct:
                            data = r.json()
                        else:
                            import json as _json
                            data = _json.loads(r.text)
                        used_url = u
                        break
                    except Exception as e:
                        last_err = e
                        continue
        except Exception as e:
            last_err = e

        features = (data or {}).get("features", []) or []
        items = []
        for f in features:
            try:
                geom = (f or {}).get("geometry") or {}
                coords = (geom.get("coordinates") or [])
                lon, lat = None, None
                if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                    lon, lat = float(coords[0]), float(coords[1])
                props = (f or {}).get("properties") or {}
                items.append({
                    "lat": lat, "lon": lon,
                    "acq_date": props.get("acq_date"),
                    "acq_time": props.get("acq_time"),
                    "confidence": props.get("confidence"),
                    "brightness": props.get("brightness") or props.get("bright_ti4"),
                })
            except Exception:
                continue
        # Graceful response: if fetch failed or empty, return warning instead of 502
        if not items:
            warn = f"FIRMS unreachable or empty: {last_err}" if last_err else "No FIRMS items returned"
            return {"count": 0, "items": [], "warning": warn, "feed": used_url, "attempted": attempted}
        return {"count": len(items), "items": items, "feed": used_url, "attempted": attempted}

    @app.get("/signals/recent", tags=["signals"])
    def signals_recent(
        limit: int = 50,
        type: Optional[str] = None,
        source: Optional[str] = None,
        with_coords: bool = False,
        settings: Settings = Depends(get_settings),
    ):
        # Parse DATABASE_URL for psycopg2 connection
        try:
            dsn = settings.database_url
            parsed = urlparse(dsn)
            user = parsed.username
            password = parsed.password
            host = parsed.hostname or "postgres"
            port = parsed.port or 5432
            db = (parsed.path or "/omnilens").lstrip("/")
            conn = psycopg2.connect(host=host, port=port, user=user, password=password, dbname=db)
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            # Build WHERE clause dynamically for optional filters
            where = []
            params: list = []
            if type:
                where.append("type = %s")
                params.append(type)
            if source:
                where.append("source = %s")
                params.append(source)
            if with_coords:
                where.append("coords IS NOT NULL")
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            params.append(max(1, min(limit, 500)))
            cur.execute(
                f"""
                SELECT id, source, type, timestamp, coords, ingested_at
                FROM raw_signals
                {where_sql}
                ORDER BY id DESC
                LIMIT %s
                """,
                tuple(params),
            )
            rows = cur.fetchall()
            cur.close()
            conn.close()
        except Exception as e:
            # Return graceful empty list to avoid breaking the UI when DB isn't configured or reachable
            return {
                "count": 0,
                "items": [],
                "warning": f"DB unavailable: {e}"
            }
        return {"count": len(rows), "items": rows}

    @app.get("/signals/aggregate/grid", tags=["signals"])
    def signals_aggregate_grid(
        min_lat: float = -90.0,
        max_lat: float = 90.0,
        min_lon: float = -180.0,
        max_lon: float = 180.0,
        cell_deg: float = 1.0,
        days: int = 30,
        type: Optional[str] = None,
        source: Optional[str] = None,
        settings: Settings = Depends(get_settings),
    ):
        """Aggregate counts into a lat/lon grid (no PostGIS).

        Inputs:
        - bbox: min_lat, max_lat, min_lon, max_lon
        - cell_deg: grid cell size in degrees (e.g., 1.0, 0.5)
        - days: lookback window based on timestamp (ms)
        - optional type/source filters

        Output:
        - origin (min_lat/min_lon), cell_deg
        - cells: [{ lat, lon, total, by_type: { fire: n, earthquake: m, ... } }]
        """
        cell_deg = max(0.05, min(float(cell_deg or 1.0), 30.0))
        days = max(1, min(int(days or 30), 3650))
        cutoff_ms = int(time.time() * 1000) - days * 24 * 3600 * 1000

        # Connect
        try:
            dsn = settings.database_url
            parsed = urlparse(dsn)
            conn = psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            where = [
                "coords IS NOT NULL",
                "(coords->>'lat')::double precision BETWEEN %s AND %s",
                "(coords->>'lon')::double precision BETWEEN %s AND %s",
                "timestamp >= %s",
            ]
            params: list = [min_lat, max_lat, min_lon, max_lon, cutoff_ms]
            if type:
                where.append("type = %s"); params.append(type)
            if source:
                where.append("source = %s"); params.append(source)

            # Grid index (gx, gy) based on origin at (min_lat, min_lon)
            where_sql = " AND ".join(where)
            sql = """
            SELECT
              floor(((coords->>'lat')::double precision - %s) / %s)::int AS gy,
              floor(((coords->>'lon')::double precision - %s) / %s)::int AS gx,
              type,
              COUNT(*) AS cnt
            FROM raw_signals
            WHERE {where_sql}
            GROUP BY gy, gx, type
            HAVING gy IS NOT NULL AND gx IS NOT NULL
            ORDER BY gy, gx
            """.format(where_sql=where_sql)
            params2 = [min_lat, cell_deg, min_lon, cell_deg] + params
            cur.execute(sql, tuple(params2))
            rows = cur.fetchall()
            cur.close(); conn.close()
        except Exception as e:
            return {"cells": [], "cell_deg": cell_deg, "origin": {"lat": min_lat, "lon": min_lon}, "total": 0, "warning": str(e)}

        # Fold into cells by (gx, gy)
        cells: dict[tuple[int, int], dict] = {}
        total = 0
        for r in rows:
            gx = r.get("gx"); gy = r.get("gy"); t = (r.get("type") or "unknown").lower(); c = int(r.get("cnt") or 0)
            if gx is None or gy is None:
                continue
            key = (gx, gy)
            if key not in cells:
                # center of the cell
                lat_c = float(min_lat) + (gy + 0.5) * cell_deg
                lon_c = float(min_lon) + (gx + 0.5) * cell_deg
                cells[key] = {"lat": lat_c, "lon": lon_c, "total": 0, "by_type": {}}
            bucket = cells[key]
            bucket["total"] += c
            bucket["by_type"][t] = bucket["by_type"].get(t, 0) + c
            total += c

        return {
            "cell_deg": cell_deg,
            "origin": {"lat": min_lat, "lon": min_lon},
            "total": total,
            "cells": list(cells.values()),
            "filters": {"days": days, "type": type, "source": source},
        }

    @app.get("/signals/live/usgs", tags=["signals"])
    async def signals_live_usgs(magnitude: str = "all", window: str = "day"):
        """Fetch USGS earthquakes directly (bypass ingestion/Kafka) for quick UI testing.

        Returns simplified list: [ {id, mag, place, time_ms, lat, lon} ]
        """
        mag = magnitude if magnitude in {"significant", "4.5", "2.5", "1.0", "all"} else "all"
        win = window if window in {"hour", "day", "week", "month"} else "day"
        feed_url = f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{mag}_{win}.geojson"
        try:
            timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(feed_url)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as e:
            err_type = type(e).__name__
            detail = getattr(e, "message", None) or str(e) or "unknown"
            raise HTTPException(status_code=502, detail=f"USGS fetch error ({err_type}): {detail}")

        features = (data or {}).get("features", []) or []
        items: list[dict] = []
        for f in features:
            try:
                props = (f or {}).get("properties") or {}
                geom = (f or {}).get("geometry") or {}
                coords = (geom.get("coordinates") or [])
                lon, lat = None, None
                if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                    lon, lat = float(coords[0]), float(coords[1])
                items.append({
                    "id": f.get("id"),
                    "mag": props.get("mag"),
                    "place": props.get("place"),
                    "time_ms": props.get("time"),
                    "lat": lat,
                    "lon": lon,
                })
            except Exception:
                continue
        return {"count": len(items), "items": items, "feed": feed_url}

    @app.post("/admin/persist/usgs", tags=["admin"])
    async def admin_persist_usgs(magnitude: str = "all", window: str = "day", source: str = "usgs"):
        """Fetch USGS earthquakes and persist normalized rows directly to Postgres raw_signals.

        Normalization:
        - type: "earthquake"
        - coords: point from GeoJSON
        - timestamp: use USGS properties.time (ms) when available
        """
        # 1) Fetch via live helper
        live = await signals_live_usgs(magnitude=magnitude, window=window)
        items = live.get("items", []) if isinstance(live, dict) else []

        # 2) DB helpers
        def _pg_conn_from_settings(settings: Settings):
            dsn = settings.database_url
            parsed = urlparse(dsn)
            user = parsed.username
            password = parsed.password
            host = parsed.hostname or "postgres"
            port = parsed.port or 5432
            db = (parsed.path or "/omnilens").lstrip("/")
            return psycopg2.connect(host=host, port=port, user=user, password=password, dbname=db)

        TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS raw_signals (
            id BIGSERIAL PRIMARY KEY,
            source TEXT,
            type TEXT,
            timestamp BIGINT,
            coords JSONB,
            payload JSONB NOT NULL,
            ingested_at TIMESTAMPTZ DEFAULT NOW()
        );
        """
        INSERT_SQL = """
        INSERT INTO raw_signals (source, type, timestamp, coords, payload)
        VALUES (%s, %s, %s, %s, %s);
        """

        persisted = 0
        warnings: list[str] = []
        try:
            settings: Settings = get_settings()
            conn = _pg_conn_from_settings(settings)
            cur = conn.cursor()
            cur.execute(TABLE_SQL)
            conn.commit()
            for it in items:
                try:
                    lat = it.get("lat"); lon = it.get("lon")
                    coords_json = None
                    if lat is not None and lon is not None:
                        coords_json = psycopg2.extras.Json({"lat": float(lat), "lon": float(lon)})
                    ts_ms = None
                    try:
                        tm = it.get("time_ms")
                        if isinstance(tm, (int, float)):
                            ts_ms = int(tm)
                    except Exception:
                        ts_ms = None
                    if ts_ms is None:
                        import time as _t
                        ts_ms = int(_t.time() * 1000)
                    payload = psycopg2.extras.Json(it)
                    cur.execute(INSERT_SQL, (source, "earthquake", ts_ms, coords_json if coords_json is not None else None, payload))
                    persisted += 1
                except Exception as row_err:
                    warnings.append(f"row-insert-failed: {row_err}")
            conn.commit()
            cur.close(); conn.close()
        except Exception as e:
            return {"written": 0, "warning": f"DB persist failed: {e}", "fetched": len(items)}

        return {"written": persisted, "fetched": len(items), "warnings": warnings}

    # --- OpenWeather (admin proxy + live direct) ---
    @app.get("/admin/ingest/openweather", tags=["admin"])
    async def admin_ingest_openweather(lat: float = 37.7749, lon: float = -122.4194):
        """Proxy to ingestion service for OpenWeather current conditions; fallback to direct fetch if ingestion down."""
        base = os.getenv("INGESTION_URL", "http://127.0.0.1:8050")
        url = f"{base}/ingest/openweather-current?lat={lat}&lon={lon}"
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError:
            api_key = os.getenv("OPENWEATHER_API_KEY")
            if not api_key:
                raise HTTPException(status_code=400, detail="OPENWEATHER_API_KEY not set")
            params = {"lat": lat, "lon": lon, "appid": api_key, "units": "metric"}
            ow_url = "https://api.openweathermap.org/data/2.5/weather"
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    r = await client.get(ow_url, params=params)
                    r.raise_for_status()
                    data = r.json()
            except httpx.HTTPError as e:
                raise HTTPException(status_code=502, detail=f"OpenWeather fetch error: {str(e)}")
            wx = data.get("weather", [])
            main = data.get("main", {})
            wind = data.get("wind", {})
            return {
                "fallback": True,
                "location": data.get("name"),
                "temp_c": main.get("temp"),
                "humidity": main.get("humidity"),
                "wind_speed": wind.get("speed"),
                "wind_deg": wind.get("deg"),
                "conditions": wx[0].get("description") if wx else None,
            }

    @app.get("/signals/live/openweather", tags=["signals"])
    async def signals_live_openweather(lat: float = 37.7749, lon: float = -122.4194):
        """Fetch current weather directly from OpenWeather (bypass ingestion)."""
        api_key = os.getenv("OPENWEATHER_API_KEY")
        if not api_key:
            raise HTTPException(status_code=400, detail="OPENWEATHER_API_KEY not set")
        params = {"lat": lat, "lon": lon, "appid": api_key, "units": "metric"}
        timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.get("https://api.openweathermap.org/data/2.5/weather", params=params)
                r.raise_for_status()
                data = r.json()
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"OpenWeather fetch error: {str(e)}")
        wx = data.get("weather", [])
        main = data.get("main", {})
        wind = data.get("wind", {})
        return {
            "count": 1,
            "items": [{
                "lat": lat,
                "lon": lon,
                "temp_c": main.get("temp"),
                "feels_like_c": main.get("feels_like"),
                "humidity": main.get("humidity"),
                "pressure": main.get("pressure"),
                "wind_speed": wind.get("speed"),
                "wind_deg": wind.get("deg"),
                "conditions": wx[0].get("main") if wx else None,
                "conditions_desc": wx[0].get("description") if wx else None,
                "city": data.get("name"),
            }]
        }

    @app.get("/debug/routes", tags=["system"])
    def debug_routes():
        """List all registered route paths (diagnostic)."""
        paths = []
        for r in app.router.routes:
            try:
                paths.append(getattr(r, "path", None))
            except Exception:
                continue
        return {"count": len(paths), "paths": paths}

    # -------------------- Admin · Data layer utilities --------------------
    @app.post("/admin/db/create_indexes", tags=["admin"])
    def admin_db_create_indexes(settings: Settings = Depends(get_settings)):
        """Create helpful indexes on raw_signals for faster queries.

        - (type, source, timestamp DESC)
        - (timestamp DESC)
        - Partial index for coords IS NOT NULL (uses id to keep it simple without PostGIS)
        """
        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )

        stmts = [
            """
            CREATE INDEX IF NOT EXISTS idx_raw_signals_type_source_ts
            ON raw_signals (type, source, timestamp DESC);
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_raw_signals_ts_desc
            ON raw_signals (timestamp DESC);
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_raw_signals_coords_not_null
            ON raw_signals (id) WHERE coords IS NOT NULL;
            """,
        ]
        applied = 0
        try:
            conn = _pg(); cur = conn.cursor()
            for s in stmts:
                cur.execute(s)
                applied += 1
            conn.commit(); cur.close(); conn.close()
            return {"ok": True, "applied": applied}
        except Exception as e:
            return {"ok": False, "applied": applied, "error": str(e)}

    @app.post("/admin/db/retention", tags=["admin"])
    def admin_db_retention(
        older_than_days: int = 90,
        type: Optional[str] = None,
        source: Optional[str] = None,
        settings: Settings = Depends(get_settings),
    ):
        """Delete old rows from raw_signals, optionally filtered by type/source.

        Example: older_than_days=90 keeps ~3 months of data.
        """
        older_than_days = max(1, min(int(older_than_days or 90), 10000))
        cutoff_ms = int(time.time() * 1000) - older_than_days * 24 * 3600 * 1000

        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )

        where = ["timestamp < %s"]; params: list = [cutoff_ms]
        if type:
            where.append("type = %s"); params.append(type)
        if source:
            where.append("source = %s"); params.append(source)
        where_sql = " AND ".join(where)
        sql = f"DELETE FROM raw_signals WHERE {where_sql}"

        deleted = 0
        try:
            conn = _pg(); cur = conn.cursor()
            cur.execute(sql, tuple(params))
            deleted = cur.rowcount or 0
            conn.commit(); cur.close(); conn.close()
            return {"ok": True, "deleted": deleted, "older_than_days": older_than_days}
        except Exception as e:
            return {"ok": False, "deleted": deleted, "error": str(e)}

    @app.get("/admin/db/stats", tags=["admin"])
    def admin_db_stats(settings: Settings = Depends(get_settings)):
        """Basic stats: total rows, with coords, counts by type/source."""
        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )
        try:
            conn = _pg(); cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute("SELECT COUNT(*) AS total FROM raw_signals;"); total = cur.fetchone()["total"]
            cur.execute("SELECT COUNT(*) AS with_coords FROM raw_signals WHERE coords IS NOT NULL;"); with_coords = cur.fetchone()["with_coords"]
            cur.execute("SELECT type, source, COUNT(*) AS cnt FROM raw_signals GROUP BY type, source ORDER BY cnt DESC LIMIT 50;");
            by_type_source = cur.fetchall()
            cur.close(); conn.close()
            return {"total": total, "with_coords": with_coords, "by_type_source": by_type_source}
        except Exception as e:
            return {"total": 0, "with_coords": 0, "by_type_source": [], "warning": str(e)}

    @app.post("/admin/db/dedup/prepare", tags=["admin"])
    def admin_db_dedup_prepare(settings: Settings = Depends(get_settings)):
        """Prepare table for de-duplication by adding a fingerprint column (if missing)."""
        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )
        try:
            conn = _pg(); cur = conn.cursor()
            cur.execute("ALTER TABLE raw_signals ADD COLUMN IF NOT EXISTS fingerprint TEXT;")
            conn.commit(); cur.close(); conn.close()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/admin/db/dedup/backfill", tags=["admin"])
    def admin_db_dedup_backfill(settings: Settings = Depends(get_settings)):
        """Backfill fingerprint for rows where it's NULL using a stable md5 over key fields."""
        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )
        sql = """
        UPDATE raw_signals
        SET fingerprint = md5(
            coalesce(source,'') || '|' ||
            coalesce(type,'') || '|' ||
            coalesce(timestamp::text,'') || '|' ||
            coalesce((coords->>'lat'),'') || '|' ||
            coalesce((coords->>'lon'),'') || '|' ||
            coalesce((payload->>'url'),'') || '|' ||
            coalesce((payload->>'title'),'')
        )
        WHERE fingerprint IS NULL;
        """
        try:
            conn = _pg(); cur = conn.cursor()
            cur.execute(sql)
            affected = cur.rowcount or 0
            conn.commit(); cur.close(); conn.close()
            return {"ok": True, "updated": affected}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/admin/db/dedup/compact", tags=["admin"])
    def admin_db_dedup_compact(settings: Settings = Depends(get_settings)):
        """Remove duplicate rows keeping the newest id per fingerprint, then enforce uniqueness."""
        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )
        deleted = 0
        created_index = False
        try:
            conn = _pg(); cur = conn.cursor()
            # Delete duplicates (keep max id)
            cur.execute(
                """
                DELETE FROM raw_signals a
                USING raw_signals b
                WHERE a.fingerprint IS NOT NULL
                  AND b.fingerprint = a.fingerprint
                  AND a.id < b.id;
                """
            )
            deleted = cur.rowcount or 0
            conn.commit()
            # Try to create a unique index to prevent future duplicates
            try:
                cur.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uniq_raw_signals_fingerprint
                    ON raw_signals (fingerprint)
                    WHERE fingerprint IS NOT NULL;
                    """
                )
                created_index = True
                conn.commit()
            except Exception:
                # If it fails (residual dups), ignore and report
                conn.rollback()
            cur.close(); conn.close()
            return {"ok": True, "deleted": deleted, "unique_index": created_index}
        except Exception as e:
            return {"ok": False, "deleted": deleted, "error": str(e)}

    @app.get("/admin/db/dedup/stats", tags=["admin"])
    def admin_db_dedup_stats(settings: Settings = Depends(get_settings)):
        """Report fingerprint null count and estimated duplicate rows."""
        def _pg():
            dsn = settings.database_url
            parsed = urlparse(dsn)
            return psycopg2.connect(
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                user=parsed.username,
                password=parsed.password,
                dbname=(parsed.path or "/omnilens").lstrip("/"),
            )
        try:
            conn = _pg(); cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute("SELECT COUNT(*) AS null_fp FROM raw_signals WHERE fingerprint IS NULL;");
            null_fp = cur.fetchone()["null_fp"]
            cur.execute(
                """
                SELECT COALESCE(SUM(cnt - 1), 0) AS dup_rows
                FROM (
                    SELECT fingerprint, COUNT(*) AS cnt
                    FROM raw_signals
                    WHERE fingerprint IS NOT NULL
                    GROUP BY fingerprint
                    HAVING COUNT(*) > 1
                ) t;
                """
            )
            dup_rows = cur.fetchone()["dup_rows"]
            cur.close(); conn.close()
            return {"null_fingerprint": null_fp, "duplicate_rows": dup_rows}
        except Exception as e:
            return {"null_fingerprint": 0, "duplicate_rows": 0, "warning": str(e)}

    return app

app = create_app()
