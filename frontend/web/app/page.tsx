'use client'
import dynamic from 'next/dynamic'
import { useEffect, useMemo, useState } from 'react'

const MapContainer = dynamic(() => import('react-leaflet').then(m => m.MapContainer), { ssr: false })
const TileLayer = dynamic(() => import('react-leaflet').then(m => m.TileLayer), { ssr: false })
const Popup = dynamic(() => import('react-leaflet').then(m => m.Popup), { ssr: false })
const CircleMarker = dynamic(() => import('react-leaflet').then(m => m.CircleMarker), { ssr: false })
import { useMap, useMapEvents } from 'react-leaflet'

import 'leaflet/dist/leaflet.css'
// Avoid importing leaflet on the server. Load and patch icons only in the browser.
let L: any
if (typeof window !== 'undefined') {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  L = require('leaflet')
  // Fix default marker icons in Leaflet + Next
  // @ts-ignore
  delete L.Icon.Default.prototype._getIconUrl;
  L.Icon.Default.mergeOptions({
    iconRetinaUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png',
    iconUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png',
    shadowUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png',
  });
}

type RawSignal = {
  id: number
  source: string
  type: string
  timestamp: number
  coords?: { lat?: number; lon?: number } | null
  ingested_at: string
}

// Use 127.0.0.1 defaults to avoid IPv6 localhost (::1) mismatch issues on some macOS setups
const GW = process.env.NEXT_PUBLIC_GATEWAY_URL || 'http://127.0.0.1:8000'

export default function Page() {
  const [signals, setSignals] = useState<RawSignal[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [info, setInfo] = useState<string | null>(null)
  // Fusion form state
  const [imgUrl, setImgUrl] = useState<string>('')
  const [text, setText] = useState<string>('')
  const [labels, setLabels] = useState<string>('incident, fire, flood, earthquake')
  const [baseline, setBaseline] = useState<string>('0.5')
  const [fusionResult, setFusionResult] = useState<any>(null)
  const [picked, setPicked] = useState<{ lat: number, lon: number } | null>(null)
  const [pickedWeather, setPickedWeather] = useState<any>(null)
  const [newsItems, setNewsItems] = useState<Array<{ title?: string; url?: string; source?: string | null; lang?: string | null }>>([])
  const [newsGeo, setNewsGeo] = useState<Array<{ lat: number; lon: number; title?: string; url?: string; source?: string | null }>>([])
  // FIRMS disabled due to upstream flakiness; buttons and markers removed
  const center = useMemo(() => ({ lat: 37.7749, lng: -122.4194 }), [])

  const points = useMemo(() =>
    signals
      .filter(s => s.coords && typeof s.coords?.lat === 'number' && typeof s.coords?.lon === 'number')
      .map(s => [s.coords!.lat as number, s.coords!.lon as number]) as [number, number][],
    [signals]
  )

  const colorForType = (t?: string) => {
    const k = (t || '').toLowerCase()
    if (k.includes('fire')) return '#e53935'
    if (k.includes('flood')) return '#00bcd4'
    if (k.includes('storm')) return '#ff9800'
    if (k.includes('earthquake') || k.includes('quake')) return '#3f51b5'
    return '#607d8b'
  }

  const windToDir = (deg: number) => {
    if (isNaN(deg)) return 'N/A'
    const dirs = ['N','NE','E','SE','S','SW','W','NW','N']
    const idx = Math.round(deg / 45)
    return dirs[idx] || 'N'
  }

  const domainOf = (u?: string) => {
    try { return u ? new URL(u).hostname : '' } catch { return '' }
  }

  useEffect(() => {
    const fetchSignals = async () => {
      setLoading(true)
      setError(null)
      try {
        const res = await fetch(`${GW}/signals/recent?limit=50`)
        if (!res.ok) {
          const text = await res.text().catch(() => '')
          throw new Error(`Recent failed: ${res.status} ${res.statusText} ${text}`)
        }
        const data = await res.json()
        setSignals(data.items || [])
      } catch (e: any) {
        setError(e?.message || 'Failed to load')
      } finally {
        setLoading(false)
      }
    }
    fetchSignals()
  }, [])

  const triggerUsgs = async (window: 'day' | 'week') => {
    setBusy(true)
    setError(null)
    setInfo(null)
    try {
      // Try ingestion -> persisted recent signals
      let usedFallback = false
      let persisted: RawSignal[] | null = null
      try {
        const ingRes = await fetch(`${GW}/admin/ingest/usgs?magnitude=all&window=${window}`, { method: 'GET' })
        if (!ingRes.ok) {
          throw new Error(`Ingest proxy ${ingRes.status} ${ingRes.statusText}`)
        }
        // If gateway handled fallback internally, use those items immediately
        const body = await ingRes.json().catch(() => null)
        if (body && body.fallback && Array.isArray(body.items)) {
          const items = body.items as any[]
          const mapped: RawSignal[] = items.map((it: any, idx: number) => ({
            id: idx,
            source: 'usgs-live',
            type: 'earthquake',
            timestamp: typeof it.time_ms === 'number' ? Math.floor(it.time_ms / 1000) : Math.floor(Date.now() / 1000),
            coords: (typeof it.lat === 'number' && typeof it.lon === 'number') ? { lat: it.lat, lon: it.lon } : null,
            ingested_at: new Date().toISOString(),
          }))
          setSignals(mapped)
          setInfo('Gateway fallback used (live feed, not persisted).')
          return
        }
        // Small delay to allow consumer to flush rows (best-effort)
        await new Promise(r => setTimeout(r, 1600))
        const recRes = await fetch(`${GW}/signals/recent?limit=50`)
        if (recRes.ok) {
          const recData = await recRes.json()
          persisted = recData.items || []
        }
      } catch (e) {
        usedFallback = true
      }

      if (persisted && persisted.length > 0) {
        setSignals(persisted)
        setInfo('Persisted results from database.')
      } else {
        // Fallback: live feed (bypasses ingestion/Kafka/DB)
        const liveRes = await fetch(`${GW}/signals/live/usgs?magnitude=all&window=${window}`)
        if (!liveRes.ok) {
          const text = await liveRes.text().catch(() => '')
          throw new Error(`Live feed failed: ${liveRes.status} ${liveRes.statusText} ${text}`)
        }
        const liveData = await liveRes.json()
        const items = (liveData.items || []) as any[]
        // Map live items to RawSignal shape with synthetic fields
        const mapped: RawSignal[] = items.map((it, idx) => ({
          id: idx, // synthetic sequential id (since not persisted)
          source: 'usgs-live',
          type: 'earthquake',
          timestamp: typeof it.time_ms === 'number' ? Math.floor(it.time_ms / 1000) : Math.floor(Date.now() / 1000),
          coords: (typeof it.lat === 'number' && typeof it.lon === 'number') ? { lat: it.lat, lon: it.lon } : null,
          ingested_at: new Date().toISOString(),
        }))
        setSignals(mapped)
        setInfo(usedFallback ? 'Ingestion unavailable. Showing live feed (not persisted).' : 'Live feed shown.')
      }
    } catch (e: any) {
      setError(e?.message || 'Trigger failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', height: '100vh' }}>
      <div style={{ position: 'relative' }}>
        {/* Map status badge overlay */}
        {info && (
          <div style={{
            position: 'absolute', top: 8, left: 8, zIndex: 1000,
            background: '#ffffffcc', backdropFilter: 'blur(4px)',
            border: '1px solid #e1e1e1', borderRadius: 6,
            padding: '6px 10px', fontSize: 12, color: '#333'
          }}>
            {info}
          </div>
        )}
        {/* Simple legend */}
        <div style={{ position: 'absolute', bottom: 8, left: 8, zIndex: 1000, background: '#fff', border: '1px solid #eee', borderRadius: 6, padding: '6px 10px', fontSize: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 20, background: '#7b1fa2' }} /> News · Geo
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 20, background: '#3f51b5' }} /> USGS · Earthquake
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 20, background: '#00bcd4' }} /> Flood
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 20, background: '#ff9800' }} /> Storm
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 20, background: '#e53935' }} /> Fire
          </div>
        </div>
        <MapContainer center={center} zoom={4} style={{ height: '100%', width: '100%' }}>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <ClickSelect onPick={async (lat, lon) => {
            setPicked({ lat, lon })
            setBusy(true); setError(null)
            try {
              const res = await fetch(`${GW}/signals/live/openweather?lat=${lat}&lon=${lon}`)
              if (!res.ok) throw new Error(`Weather live failed: ${res.status}`)
              const data = await res.json()
              const item = (data.items || [])[0]
              setPickedWeather(item || null)
              if (item) {
                const deg = item.wind_deg
                const dir = typeof deg === 'number' ? windToDir(deg) : 'N/A'
                setInfo(`Weather @ ${lat.toFixed(3)},${lon.toFixed(3)}: ${item.temp_c}°C, wind ${dir} ${item.wind_speed}m/s, ${item.conditions_desc || item.conditions || ''}`)
              } else {
                setInfo(`Weather @ ${lat.toFixed(3)},${lon.toFixed(3)}: veri yok`)
              }
            } catch (e: any) {
              setError(e?.message || 'Weather yüklenemedi')
            } finally { setBusy(false) }
          }} />
          <FitToMarkers points={points} />
          {picked && (
            <CircleMarker
              center={[picked.lat, picked.lon]}
              radius={7}
              pathOptions={{ color: '#2e7d32', fillColor: '#2e7d32', fillOpacity: 0.85 }}
            >
              <Popup>
                <div style={{ fontSize: 12 }}>
                  <div><b>coords</b>: {picked.lat.toFixed(4)}, {picked.lon.toFixed(4)}</div>
                  {pickedWeather && (
                    <>
                      <div><b>temp</b>: {pickedWeather.temp_c} °C</div>
                      <div><b>wind</b>: {pickedWeather.wind_speed} m/s ({typeof pickedWeather.wind_deg === 'number' ? windToDir(pickedWeather.wind_deg) : 'N/A'})</div>
                      <div><b>cond</b>: {pickedWeather.conditions_desc || pickedWeather.conditions || '-'}</div>
                    </>
                  )}
                </div>
              </Popup>
            </CircleMarker>
          )}
          {signals
            .filter((s: RawSignal) => s.coords && typeof s.coords?.lat === 'number' && typeof s.coords?.lon === 'number')
            .map((s: RawSignal) => (
              <CircleMarker
                key={s.id}
                center={[s.coords!.lat as number, s.coords!.lon as number]}
                radius={6}
                pathOptions={{ color: colorForType(s.type), fillColor: colorForType(s.type), fillOpacity: 0.8 }}
              >
                <Popup>
                  <div style={{ fontSize: 12 }}>
                    <div><b>source</b>: {s.source}</div>
                    <div><b>type</b>: {s.type}</div>
                    <div><b>ts</b>: {s.timestamp}</div>
                    <div><b>ingested</b>: {new Date(s.ingested_at).toLocaleString()}</div>
                  </div>
                </Popup>
              </CircleMarker>
            ))}
          {newsGeo.map((p, idx) => (
            <CircleMarker
              key={`newsgeo-${idx}`}
              center={[p.lat, p.lon]}
              radius={5}
              pathOptions={{ color: '#7b1fa2', fillColor: '#7b1fa2', fillOpacity: 0.85 }}
            >
              <Popup>
                <div style={{ fontSize: 12 }}>
                  <div><b>news</b>: {p.title || p.url}</div>
                  {p.source && (<div><b>source</b>: {p.source}</div>)}
                  {p.url && (
                    <div><a href={p.url} target="_blank" rel="noopener noreferrer">Open</a></div>
                  )}
                </div>
              </Popup>
            </CircleMarker>
          ))}

        </MapContainer>
      </div>
      <div style={{ padding: 16, overflow: 'auto', borderLeft: '1px solid #eee' }}>
        <h2 style={{ marginTop: 0 }}>Recent signals</h2>
        <div style={{ display: 'flex', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const r = await fetch(`${GW}/signals/recent?type=news&with_coords=true&limit=200`)
              if (!r.ok) throw new Error(`Persisted News Geo failed: ${r.status}`)
              const data = await r.json()
              const rows = (data.items || []) as any[]
              const pins = rows
                .map(row => ({ lat: row?.coords?.lat, lon: row?.coords?.lon, title: row?.payload?.data?.title, url: row?.payload?.data?.url, source: row?.source }))
                .filter(p => typeof p.lat === 'number' && typeof p.lon === 'number')
              setNewsGeo(pins)
              setInfo(`Persisted · News Geo pins: ${pins.length}`)
              if (!pins.length && data?.warning) setError(String(data.warning))
            } catch (e: any) {
              setError(e?.message || 'Persisted News Geo yüklenemedi')
            } finally { setBusy(false) }
          }}>Persisted · News Geo</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const r = await fetch(`${GW}/signals/recent?type=fire&source=eonet&with_coords=true&limit=200`)
              if (!r.ok) throw new Error(`Persisted EONET failed: ${r.status}`)
              const data = await r.json()
              const rows = (data.items || []) as any[]
              const mapped: RawSignal[] = rows.map((row: any, idx: number) => ({
                id: row.id ?? idx,
                source: row.source ?? 'eonet',
                type: row.type ?? 'event',
                timestamp: row.timestamp ?? Math.floor(Date.now()/1000),
                coords: row.coords ?? null,
                ingested_at: row.ingested_at ?? new Date().toISOString(),
              }))
              setSignals(mapped)
              setInfo(`Persisted · EONET with coords: ${mapped.length}`)
              if (!mapped.length && data?.warning) setError(String(data.warning))
            } catch (e: any) {
              setError(e?.message || 'Persisted EONET yüklenemedi')
            } finally { setBusy(false) }
          }}>Persisted · EONET</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              // Live articles for quick UI (use broad default query)
              const baseQuery = '(incident OR disaster OR earthquake OR flood OR fire OR storm)'
              const q = encodeURIComponent(baseQuery)
              let live = await fetch(`${GW}/signals/live/news?hours=6&max_items=50&query=${q}`)
              if (!live.ok) throw new Error(`News live failed: ${live.status}`)
              let data = await live.json()
              let items = (data.items || []) as any[]
              // If nothing came back (rate limit or empty), surface warning and retry with broader window
              if (!items.length) {
                if (data?.warning) setError(String(data.warning))
                const retry = await fetch(`${GW}/signals/live/news?hours=24&max_items=50&query=${q}`)
                if (retry.ok) {
                  const d2 = await retry.json()
                  const items2 = (d2.items || []) as any[]
                  if (items2.length) {
                    items = items2
                    data = d2
                  }
                }
              }
              setNewsItems(items)
              setInfo(`News (GDELT) articles loaded: ${items.length}`)
            } catch (e: any) {
              setError(e?.message || 'News yüklenemedi')
            } finally { setBusy(false) }
          }}>News · Timeline</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const baseQuery = '(incident OR disaster OR earthquake OR flood OR fire OR storm)'
              const q = encodeURIComponent(baseQuery)
              const r = await fetch(`${GW}/signals/live/news?hours=24&max_items=100&query=${q}`)
              if (!r.ok) throw new Error(`News 24h failed: ${r.status}`)
              const data = await r.json()
              const items = (data.items || []) as any[]
              setNewsItems(items)
              setInfo(`News 24h loaded: ${items.length}`)
              if (!items.length && data?.warning) setError(String(data.warning))
            } catch (e: any) {
              setError(e?.message || 'News 24h yüklenemedi')
            } finally { setBusy(false) }
          }}>News · 24h</button>
          <button disabled={busy} onClick={() => { setNewsItems([]); setInfo('News list cleared') }}>Clear · News</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const baseQuery = '(incident OR disaster OR earthquake OR flood OR fire OR storm)'
              const q = encodeURIComponent(baseQuery)
              const r = await fetch(`${GW}/signals/live/news_geo?hours=6&max_items=200&query=${q}`)
              if (!r.ok) throw new Error(`News Geo failed: ${r.status}`)
              const data = await r.json()
              const items = (data.items || []) as any[]
              const pins = items.filter(it => typeof it.lat === 'number' && typeof it.lon === 'number')
              setNewsGeo(pins)
              setInfo(`News · Geo pins: ${pins.length}`)
              if (!pins.length && data?.warning) setError(String(data.warning))
            } catch (e: any) {
              setError(e?.message || 'News Geo yüklenemedi')
            } finally { setBusy(false) }
          }}>News · Geo Pins</button>
          <button disabled={busy} onClick={() => { setNewsGeo([]); setInfo('Geo pins cleared') }}>Clear · Geo</button>
          {/* FIRMS buttons removed */}
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const centerLat = center.lat
              const centerLon = center.lng
              const live = await fetch(`${GW}/signals/live/openweather?lat=${centerLat}&lon=${centerLon}`)
              if (!live.ok) throw new Error(`Weather live failed: ${live.status}`)
              const data = await live.json()
              const item = (data.items || [])[0]
              if (item) {
                const deg = item.wind_deg
                const dir = typeof deg === 'number' ? windToDir(deg) : 'N/A'
                setInfo(`Weather: ${item.temp_c}°C, wind ${dir} ${item.wind_speed}m/s, ${item.conditions_desc || item.conditions || ''}`)
              } else {
                setInfo('Weather data yok')
              }
            } catch (e: any) {
              setError(e?.message || 'Weather yüklenemedi')
            } finally { setBusy(false) }
          }}>Weather · Current</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              // Trigger ingestion (best-effort)
              await fetch(`${GW}/admin/ingest/eonet?status=open&days=30&limit=100`)
              // Live fallback for instant markers
              const live = await fetch(`${GW}/signals/live/eonet?status=open&days=30&limit=200`)
              if (!live.ok) throw new Error(`EONET live failed: ${live.status}`)
              const data = await live.json()
              const items = (data.items || []) as any[]
              const mapped: RawSignal[] = items.map((it, idx) => ({
                id: idx,
                source: 'eonet',
                type: typeof it.type === 'string' ? it.type : 'event',
                timestamp: Math.floor(Date.now() / 1000),
                coords: (typeof it.lat === 'number' && typeof it.lon === 'number') ? { lat: it.lat, lon: it.lon } : null,
                ingested_at: new Date().toISOString(),
              }))
              setSignals(mapped)
              setInfo('EONET events (live) gösteriliyor. Ingestion tetiklendi.')
            } catch (e: any) {
              setError(e?.message || 'EONET yüklenemedi')
            } finally { setBusy(false) }
          }}>EONET · Events</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const liveRes = await fetch(`${GW}/signals/live/usgs?magnitude=all&window=hour`)
              if (!liveRes.ok) throw new Error(`Live hour failed: ${liveRes.status}`)
              const liveData = await liveRes.json()
              const items = (liveData.items || []) as any[]
              const mapped: RawSignal[] = items.map((it, idx) => ({
                id: idx,
                source: 'usgs-live',
                type: 'earthquake',
                timestamp: typeof it.time_ms === 'number' ? Math.floor(it.time_ms / 1000) : Math.floor(Date.now() / 1000),
                coords: (typeof it.lat === 'number' && typeof it.lon === 'number') ? { lat: it.lat, lon: it.lon } : null,
                ingested_at: new Date().toISOString(),
              }))
              setSignals(mapped)
              setInfo('Live hour feed shown (not persisted).')
            } catch (e: any) {
              setError(e?.message || 'Live hour failed')
            } finally { setBusy(false) }
          }}>USGS · Live Hour</button>
          <button disabled={busy} onClick={() => triggerUsgs('day')}>USGS · Day</button>
          <button disabled={busy} onClick={() => triggerUsgs('week')}>USGS · Week</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              const liveRes = await fetch(`${GW}/signals/live/usgs?magnitude=all&window=week`)
              if (!liveRes.ok) throw new Error(`Live week failed: ${liveRes.status}`)
              const liveData = await liveRes.json()
              const items = (liveData.items || []) as any[]
              const mapped: RawSignal[] = items.map((it, idx) => ({
                id: idx,
                source: 'usgs-live',
                type: 'earthquake',
                timestamp: typeof it.time_ms === 'number' ? Math.floor(it.time_ms / 1000) : Math.floor(Date.now() / 1000),
                coords: (typeof it.lat === 'number' && typeof it.lon === 'number') ? { lat: it.lat, lon: it.lon } : null,
                ingested_at: new Date().toISOString(),
              }))
              setSignals(mapped)
              setInfo('Live week feed shown (not persisted).')
            } catch (e: any) {
              setError(e?.message || 'Live week failed')
            } finally { setBusy(false) }
          }}>USGS · Live Week</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true); setError(null); setInfo(null)
            try {
              // Load persisted earthquakes from DB
              const r = await fetch(`${GW}/signals/recent?type=earthquake&with_coords=true&limit=200`)
              if (!r.ok) throw new Error(`Persisted USGS failed: ${r.status}`)
              const data = await r.json()
              const rows = (data.items || []) as any[]
              const mapped: RawSignal[] = rows.map((row: any, idx: number) => ({
                id: row.id ?? idx,
                source: row.source ?? 'usgs',
                type: row.type ?? 'earthquake',
                timestamp: row.timestamp ?? Math.floor(Date.now()/1000),
                coords: row.coords ?? null,
                ingested_at: row.ingested_at ?? new Date().toISOString(),
              }))
              setSignals(mapped)
              setInfo(`Persisted · USGS with coords: ${mapped.length}`)
              if (!mapped.length && data?.warning) setError(String(data.warning))
            } catch (e: any) {
              setError(e?.message || 'Persisted USGS yüklenemedi')
            } finally { setBusy(false) }
          }}>Persisted · USGS</button>
          <button disabled={busy} onClick={() => {
            // Direct live feed (no attempt to ingest/persist)
            (async () => {
              setBusy(true); setError(null)
              try {
                const liveRes = await fetch(`${GW}/signals/live/usgs?magnitude=all&window=day`)
                if (!liveRes.ok) throw new Error(`Live day failed: ${liveRes.status}`)
                const liveData = await liveRes.json()
                const items = (liveData.items || []) as any[]
                const mapped: RawSignal[] = items.map((it, idx) => ({
                  id: idx,
                  source: 'usgs-live',
                  type: 'earthquake',
                  timestamp: typeof it.time_ms === 'number' ? Math.floor(it.time_ms / 1000) : Math.floor(Date.now() / 1000),
                  coords: (typeof it.lat === 'number' && typeof it.lon === 'number') ? { lat: it.lat, lon: it.lon } : null,
                  ingested_at: new Date().toISOString(),
                }))
                setSignals(mapped)
                setInfo('Live day feed shown (not persisted).')
              } catch (e: any) {
                setError(e?.message || 'Live day failed')
              } finally { setBusy(false) }
            })()
          }}>USGS · Live Day</button>
          <button disabled={busy} onClick={async () => {
            setBusy(true)
            setError(null)
            setInfo(null)
            try {
              const r = await fetch(`${GW}/signals/recent?limit=50`)
              if (!r.ok) {
                const text = await r.text().catch(() => '')
                throw new Error(`Recent failed: ${r.status} ${r.statusText} ${text}`)
              }
              const d = await r.json()
              setSignals(d.items || [])
              setInfo('Persisted results from database.')
            } catch (e: any) {
              setError(e?.message || 'Refresh failed')
            } finally {
              setBusy(false)
            }
          }}>Refresh</button>
        </div>
        {info && <div style={{ color: '#0366d6', marginBottom: 8 }}>{info}</div>}
        {busy && <div style={{ color: '#333' }}>Working…</div>}
        {loading && <div>Loading…</div>}
        {error && <div style={{ color: 'red' }}>{error}</div>}
        <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {signals.map(s => (
            <li key={s.id} style={{ padding: '8px 0', borderBottom: '1px solid #f0f0f0' }}>
              <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 20, background: colorForType(s.type) }} />
                {s.source} · {s.type}
              </div>
              <div style={{ fontSize: 12, color: '#666' }}>{new Date(s.ingested_at).toLocaleString()}</div>
            </li>
          ))}
        </ul>

        <h2 style={{ marginTop: 16 }}>News</h2>
        {newsItems.length === 0 && (
          <div style={{ color: '#666', fontSize: 13, marginBottom: 8 }}>Henüz haber yüklenmedi. "News · Timeline" ile getir.</div>
        )}
        <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {newsItems.map((n, idx) => (
            <li key={idx} style={{ padding: '8px 0', borderBottom: '1px solid #f0f0f0' }}>
              <a href={n.url} target="_blank" rel="noopener noreferrer" style={{ textDecoration: 'none', color: '#0366d6' }}>
                {n.title || n.url}
              </a>
              <div style={{ fontSize: 12, color: '#666' }}>
                {n.source || domainOf(n.url)}{n.lang ? ` · ${n.lang}` : ''}
              </div>
            </li>
          ))}
        </ul>

        <h3 style={{ marginTop: 12 }}>News · Geo pins</h3>
        {newsGeo.length === 0 && (
          <div style={{ color: '#666', fontSize: 13, marginBottom: 8 }}>Haritada geo pin yok. "News · Geo Pins" ile getir.</div>
        )}
        <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {newsGeo.map((p, idx) => (
            <li key={`ng-${idx}`} style={{ padding: '6px 0', borderBottom: '1px solid #f7f7f7' }}>
              <a href={p.url} target="_blank" rel="noopener noreferrer" style={{ textDecoration: 'none', color: '#6a1b9a' }}>
                {p.title || p.url}
              </a>
              <div style={{ fontSize: 12, color: '#666' }}>{p.source || domainOf(p.url)}</div>
            </li>
          ))}
        </ul>

        <h2 style={{ marginTop: 16 }}>Fusion score</h2>
        <div style={{ display: 'grid', gap: 8, gridTemplateColumns: '1fr' }}>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Image URL (optional)</span>
            <input value={imgUrl} onChange={e => setImgUrl(e.target.value)} placeholder="https://..." />
          </label>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Text (optional)</span>
            <textarea value={text} onChange={e => setText(e.target.value)} rows={3} placeholder="Describe the situation" />
          </label>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Candidate labels (comma-separated)</span>
            <input value={labels} onChange={e => setLabels(e.target.value)} />
          </label>
          <label style={{ display: 'grid', gap: 4 }}>
            <span>Baseline risk (0-1)</span>
            <input value={baseline} onChange={e => setBaseline(e.target.value)} />
          </label>
          <div>
            <button disabled={busy} onClick={async () => {
              setBusy(true)
              setError(null)
              setFusionResult(null)
              try {
                const candidate_labels = labels.split(',').map(s => s.trim()).filter(Boolean)
                const payload: any = {
                  image_url: imgUrl || undefined,
                  text: text || undefined,
                  candidate_labels: candidate_labels.length ? candidate_labels : undefined,
                  prediction_baseline: baseline ? parseFloat(baseline) : undefined,
                }
                const r = await fetch(`${GW}/orchestrate/score`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify(payload),
                })
                if (!r.ok) {
                  const t = await r.text().catch(() => '')
                  throw new Error(`Fusion request failed: ${r.status} ${r.statusText} ${t}`)
                }
                const data = await r.json()
                setFusionResult(data)
              } catch (e: any) {
                setError(e?.message || 'Fusion request failed')
              } finally {
                setBusy(false)
              }
            }}>Run fusion</button>
          </div>
          {fusionResult && (
            <pre style={{ background: '#f7f7f7', padding: 10, borderRadius: 6, overflow: 'auto' }}>
{JSON.stringify(fusionResult, null, 2)}
            </pre>
          )}
        </div>
      </div>
    </div>
  )
}

function FitToMarkers({ points }: { points: [number, number][] }) {
  const map = useMap()
  useEffect(() => {
    if (!map) return
    if (!points || points.length === 0) return
    const bounds = L.latLngBounds(points)
    // Sık yakınlaştırma-uzaklaştırma sıçramalarını önlemek için min/max zoom sınırı koyuyoruz
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 6 })
  }, [map, points])
  return null
}

function ClickSelect({ onPick }: { onPick: (lat: number, lon: number) => void }) {
  useMapEvents({
    click(e) {
      onPick(e.latlng.lat, e.latlng.lng)
    }
  })
  return null
}
