"""Place holograms. Looks a place up (OpenStreetMap Nominatim) and builds a 3D scene of the area around it
(OpenStreetMap Overpass): buildings with heights, roads, parks and water, shops and transit, and whatever is mapped
INSIDE the target building (levels, tenants, indoor rooms). Free public data, no key. It is community-made, so
the intel always says when something is not mapped instead of guessing.
"""
import json
import math
import re
import threading
import time

import httpx

from .db import db, log, now_iso

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
UA = "JarvisAssistant/1.0 (personal assistant; read-only lookups)"
LAST: dict = {"id": None}
_CACHE: dict = {}
_gate, _prev = threading.Lock(), [0.0]


class PlaceError(Exception):
    pass


def _throttle() -> None:                  # Nominatim's usage policy: at most one request per second
    with _gate:
        wait = 1.05 - (time.time() - _prev[0])
        if wait > 0:
            time.sleep(wait)
        _prev[0] = time.time()


def geocode(q: str) -> list[dict]:
    q = " ".join((q or "").split())[:200]
    if not q:
        raise PlaceError("Tell me which place to look up.")
    key = ("geo", q.lower())
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    _throttle()
    try:
        r = httpx.get(NOMINATIM, params={"q": q, "format": "jsonv2", "limit": 5, "addressdetails": 1, "extratags": 1},
                      headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=15)
    except httpx.HTTPError:
        raise PlaceError("Could not reach the map service (OpenStreetMap).")
    if r.status_code >= 300:
        raise PlaceError(f"The map service answered with an error ({r.status_code}).")
    out = []
    for it in r.json():
        try:
            lat, lon = float(it["lat"]), float(it["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        disp = it.get("display_name", "")
        out.append({"name": (it.get("name") or disp.split(",")[0]).strip(), "display": disp, "lat": lat, "lon": lon,
                    "osm_type": it.get("osm_type"), "osm_id": it.get("osm_id"), "cls": it.get("category") or it.get("class"),
                    "type": it.get("type"), "address": it.get("address") or {}, "extra": it.get("extratags") or {}})
    if not out:
        raise PlaceError(f"I could not find \u201c{q}\u201d on the map. Try adding the city or country.")
    _CACHE[key] = (time.time(), out)
    return out


def _overpass(query: str) -> list[dict]:
    for url in OVERPASS:
        try:
            r = httpx.post(url, data={"data": query}, headers={"User-Agent": UA}, timeout=40)
            if r.status_code == 200:
                return r.json().get("elements", [])
        except (httpx.HTTPError, ValueError):
            continue
    raise PlaceError("The map data service is busy right now. Try again in a minute.")


def build_query(lat: float, lon: float, r: int) -> str:
    a = f"(around:{r},{lat:.6f},{lon:.6f})"
    hw = "motorway|trunk|primary|secondary|tertiary|residential|unclassified|service|pedestrian|footway|living_street|cycleway|path"
    return f"""[out:json][timeout:25];
(
 way["building"]{a};
 way["highway"~"^({hw})$"]{a};
 way["leisure"~"^(park|garden|pitch|playground)$"]{a};
 way["landuse"~"^(grass|forest|recreation_ground)$"]{a};
 way["natural"~"^(water|wood)$"]{a};
 way["indoor"]{a};
 node["name"]["amenity"]{a};
 node["name"]["shop"]{a};
 node["name"]["tourism"]{a};
 node["name"]["office"]{a};
 node["name"]["leisure"]{a};
 node["public_transport"]{a};
 node["highway"="bus_stop"]{a};
 node["railway"~"^(station|subway_entrance|tram_stop)$"]{a};
);
out geom 1500;"""


# ------------------------------------------------------------------ geometry ----
def _xy(lat, lon, lat0, lon0):
    return round((lon - lon0) * 111320 * math.cos(math.radians(lat0)), 1), round((lat - lat0) * 110574, 1)


def _pts(el, lat0, lon0, cap=36):
    p = [_xy(n["lat"], n["lon"], lat0, lon0) for n in (el.get("geometry") or []) if "lat" in n]
    if len(p) > 1 and p[0] == p[-1]:
        p = p[:-1]
    if len(p) > cap:
        p = p[:: math.ceil(len(p) / cap)]
    return [list(a) for a in p]


def _inside(x, z, poly):
    c = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, zi, xj, zj = poly[i][0], poly[i][1], poly[j][0], poly[j][1]
        if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / ((zj - zi) or 1e-9) + xi:
            c = not c
        j = i
    return c


def _center(poly):
    return sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)


def _num(v):
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)", str(v or ""))
    return float(m.group(1).replace(",", ".")) if m else None


DEFAULT_H = {"house": 7, "detached": 7, "residential": 9, "apartments": 15, "commercial": 14, "retail": 6, "industrial": 9, "warehouse": 8,
             "church": 14, "cathedral": 30, "hospital": 18, "school": 10, "university": 14, "office": 20, "hotel": 22, "garage": 3, "shed": 3, "hut": 3}


def _height(t):
    h = _num(t.get("height"))
    if h:
        return max(3.0, min(300.0, h))
    lv = _num(t.get("building:levels"))
    if lv:
        return max(3.0, min(300.0, lv * 3.2 + 1))
    return float(DEFAULT_H.get(t.get("building"), 9))


def _cat(t):
    a = t.get("amenity")
    if a in ("restaurant", "cafe", "fast_food", "bar", "pub", "food_court", "ice_cream", "biergarten"):
        return "food"
    if a in ("bank", "atm", "bureau_de_change"):
        return "finance"
    if a in ("hospital", "clinic", "doctors", "pharmacy", "dentist"):
        return "health"
    if a in ("school", "university", "college", "kindergarten", "library"):
        return "education"
    if a == "place_of_worship":
        return "worship"
    if a in ("police", "fire_station", "townhall", "courthouse", "post_office"):
        return "civic"
    if a:
        return "service"
    for k, c in (("shop", "shop"), ("tourism", "tourism"), ("office", "office"), ("leisure", "leisure")):
        if t.get(k):
            return c
    if t.get("public_transport") or t.get("highway") == "bus_stop" or t.get("railway") in ("station", "subway_entrance", "tram_stop"):
        return "transit"
    return ""


def _compass(dx, dz):
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int(((math.degrees(math.atan2(dx, dz)) + 360 + 22.5) % 360) // 45)]


def _near(x, z, tx=0.0, tz=0.0):
    return int(round(math.hypot(x - tx, z - tz))), _compass(x - tx, z - tz)


ROAD_RANK = {"motorway": 0, "trunk": 1, "primary": 2, "secondary": 3, "tertiary": 4, "residential": 5, "unclassified": 5, "living_street": 5, "service": 6}


def build(res: dict, elements: list[dict], r: int) -> dict:
    lat0, lon0 = res["lat"], res["lon"]
    blds, roads, green, water, pois, indoor = [], [], [], [], [], []
    for el in elements:
        t, typ = el.get("tags") or {}, el.get("type")
        if typ == "way" and el.get("geometry"):
            p = _pts(el, lat0, lon0)
            if len(p) < 2:
                continue
            if "building" in t and len(p) >= 3:
                blds.append({"id": el.get("id"), "pts": p, "tags": t})
            elif "indoor" in t:
                indoor.append({"pts": p, "tags": t})
            elif "highway" in t:
                roads.append({"pts": p, "c": t["highway"], "n": t.get("name", "")})
            elif t.get("natural") == "water" and len(p) >= 3:
                water.append(p)
            elif (t.get("leisure") or t.get("landuse") or t.get("natural") == "wood") and len(p) >= 3:
                green.append(p)
        elif typ == "node" and "lat" in el:
            c = _cat(t)
            if c:
                x, z = _xy(el["lat"], el["lon"], lat0, lon0)
                pois.append({"x": x, "z": z, "n": t.get("name", ""), "c": c, "lv": t.get("level") or t.get("addr:floor") or "", "t": t})
    target = None
    if res.get("osm_type") == "way":
        target = next((b for b in blds if b["id"] == res.get("osm_id")), None)
    if not target:
        target = next((b for b in blds if _inside(0, 0, b["pts"])), None)
    if not target and blds:
        best = min(blds, key=lambda b: math.hypot(*_center(b["pts"])))
        if math.hypot(*_center(best["pts"])) < 70:
            target = best
    blds.sort(key=lambda b: (b is not target, math.hypot(*_center(b["pts"]))))
    blds = blds[:220]
    if target and target not in blds:
        blds.append(target)
    tags_t = (target or {}).get("tags", {})
    inside_pois = [p for p in pois if target and _inside(p["x"], p["z"], target["pts"])]
    t_indoor = [i for i in indoor if target and _inside(*_center(i["pts"]), target["pts"])][:300]
    roads.sort(key=lambda a: ROAD_RANK.get(a["c"], 7))
    scene = {
        "center": {"lat": lat0, "lon": lon0}, "radius": r,
        "buildings": [{"pts": b["pts"], "h": round(_height(b["tags"]), 1), "t": 1 if b is target else 0, "n": b["tags"].get("name", ""),
                       "k": b["tags"].get("building", "yes")} for b in blds],
        "roads": [{"pts": a["pts"], "c": a["c"], "n": a["n"]} for a in roads[:260]],
        "green": green[:60], "water": water[:30],
        "pois": [{"x": p["x"], "z": p["z"], "n": p["n"], "c": p["c"], "lv": p["lv"], "in": p in inside_pois} for p in sorted(pois, key=lambda p: math.hypot(p["x"], p["z"]))[:90]],
        "indoor": [{"lv": str(i["tags"].get("level") or i["tags"].get("repeat_on") or "0"), "k": i["tags"].get("indoor", ""), "n": i["tags"].get("name") or i["tags"].get("ref") or "", "pts": i["pts"]} for i in t_indoor],
        "target": None,
    }
    if target:
        lv, under = _num(tags_t.get("building:levels")), _num(tags_t.get("building:levels:underground"))
        scene["target"] = {"pts": target["pts"], "h": round(_height(tags_t), 1), "levels": int(lv) if lv else max(1, round(_height(tags_t) / 3.2)),
                           "levels_known": bool(lv), "under": int(under) if under else 0, "name": tags_t.get("name") or res["name"]}
    return {"scene": scene, "intel": _intel(res, scene, pois, blds, roads, tags_t, inside_pois, t_indoor, r)}


def _intel(res, scene, pois, blds, roads, tags_t, inside_pois, t_indoor, r):
    out, ins, notes = [], [], ["Map data is OpenStreetMap: made by volunteers, so it can be incomplete or out of date."]
    out.append(f"Address: {res['display']}")
    hs = [_height(b["tags"]) for b in blds]
    if hs:
        tall = max(blds, key=lambda b: _height(b["tags"]))
        out.append(f"Within {r} m: {len(blds)} buildings, about {sum(hs) / len(hs):.0f} m tall on average; tallest "
                   f"{_height(tall['tags']):.0f} m{' (' + tall['tags']['name'] + ')' if tall['tags'].get('name') else ''}.")
    names = {"food": "Food and drink", "shop": "Shops", "transit": "Transit stops", "health": "Health", "education": "Education", "finance": "Banks",
             "worship": "Places of worship", "civic": "Civic", "tourism": "Tourism", "office": "Offices", "leisure": "Leisure", "service": "Services"}
    counts = {}
    for p in pois:
        counts[p["c"]] = counts.get(p["c"], 0) + 1
    if counts:
        out.append(" \u00b7 ".join(f"{names.get(k, k)}: {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    transit = sorted((p for p in pois if p["c"] == "transit"), key=lambda p: math.hypot(p["x"], p["z"]))
    if transit:
        d, c = _near(transit[0]["x"], transit[0]["z"])
        out.append(f"Nearest transit: {transit[0]['n'] or 'a stop'}, {d} m {c}.")
    else:
        out.append("No transit stops are mapped nearby.")
    near = [p for p in sorted(pois, key=lambda p: math.hypot(p["x"], p["z"])) if p["n"] and p["c"] != "transit" and not p in inside_pois][:6]
    if near:
        out.append("Nearest named places: " + "; ".join(f"{p['n']} ({p['c']}, {_near(p['x'], p['z'])[0]} m {_near(p['x'], p['z'])[1]})" for p in near) + ".")
    rn = []
    for a in roads:
        if a["n"] and a["n"] not in rn:
            rn.append(a["n"])
    if rn:
        out.append("Streets: " + ", ".join(rn[:5]) + ".")
    gw = []
    if scene["green"]:
        gw.append(f"{len(scene['green'])} green area(s)")
    if scene["water"]:
        gw.append(f"{len(scene['water'])} water feature(s)")
    if gw:
        out.append("Nature: " + " and ".join(gw) + ".")
    tg = scene["target"]
    if not tg:
        ins.append("This looks like an area or a point, not a single mapped building, so there is no interior to show.")
        return {"outside": out, "inside": ins, "notes": notes}
    ex = {**(res.get("extra") or {}), **{k: v for k, v in tags_t.items() if k in ("opening_hours", "operator", "brand", "phone", "website", "wheelchair", "contact:phone", "contact:website")}}
    ins.append(f"{tg['name']}: a {tags_t.get('building', 'building')} about {tg['h']:.0f} m tall, "
               + (f"{tg['levels']} level(s) above ground" if tg["levels_known"] else f"roughly {tg['levels']} level(s) (estimated from its height)")
               + (f" and {tg['under']} underground" if tg["under"] else "") + ".")
    if tags_t.get("roof:shape"):
        ins.append(f"Roof: {tags_t['roof:shape']}.")
    for k, label in (("operator", "Operator"), ("brand", "Brand"), ("opening_hours", "Opening hours"), ("phone", "Phone"), ("contact:phone", "Phone"),
                     ("website", "Website"), ("contact:website", "Website"), ("wheelchair", "Wheelchair access")):
        if ex.get(k):
            ins.append(f"{label}: {ex[k]}")
    if inside_pois:
        by = {}
        for p in inside_pois:
            by.setdefault(p["lv"] or "level not mapped", []).append(p["n"] or p["c"])
        for lv, items in sorted(by.items()):
            ins.append(("Level " + lv if lv != "level not mapped" else "Inside the building") + ": " + ", ".join(items[:8]) + ".")
    else:
        ins.append("No shops or services are mapped inside this building.")
    if t_indoor:
        lvls = sorted({i["tags"].get("level") or i["tags"].get("repeat_on") or "0" for i in t_indoor})
        ins.append(f"Indoor floor plan: {len(t_indoor)} mapped rooms and corridors on level(s) {', '.join(lvls)}.")
    else:
        ins.append("No indoor floor plan is mapped for this building. Ask me to research it on the web for floors, tenants and visitor tips.")
    return {"outside": out, "inside": ins, "notes": notes}


# ------------------------------------------------------------------- public ----
def search(query: str, radius: int = 200, pick: int = 0) -> dict:
    r = max(80, min(400, int(radius or 200)))
    alts = geocode(query)
    res = alts[max(0, min(pick, len(alts) - 1))]
    key = ("scene", res["osm_type"], res["osm_id"], round(res["lat"], 5), round(res["lon"], 5), r)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 3600:
        built = hit[1]
    else:
        built = build(res, _overpass(build_query(res["lat"], res["lon"], r)), r)
        _CACHE[key] = (time.time(), built)
    data = {"query": query, "place": {k: res[k] for k in ("name", "display", "lat", "lon")}, "radius": r, **built,
            "alternatives": [{"i": i, "name": a["name"], "display": a["display"]} for i, a in enumerate(alts)], "picked": alts.index(res)}
    with db() as c:
        cur = c.execute("INSERT INTO places(query,name,lat,lon,data,created_at) VALUES (?,?,?,?,?,?)",
                        (query[:200], res["name"], res["lat"], res["lon"], json.dumps(data), now_iso()))
        data["id"] = cur.lastrowid
    LAST["id"] = data["id"]
    log("web_place", res["name"])
    return data


def get(pid: int) -> dict | None:
    with db() as c:
        row = c.execute("SELECT id, data FROM places WHERE id=?", (pid,)).fetchone()
    return {**json.loads(row["data"]), "id": row["id"]} if row else None


def recent(n: int = 8) -> list[dict]:
    with db() as c:
        return [dict(r) for r in c.execute("SELECT id, name, query, created_at FROM places ORDER BY id DESC LIMIT ?", (n,))]


def load_last() -> None:
    r = recent(1)
    LAST["id"] = r[0]["id"] if r else None


def intel_text(d: dict) -> str:
    i = d["intel"]
    return (f"PLACE: {d['place']['name']} (shown to the owner as a 3D hologram)\nOUTSIDE:\n- " + "\n- ".join(i["outside"])
            + "\nINSIDE:\n- " + "\n- ".join(i["inside"]) + "\nNOTE: " + " ".join(i["notes"]))
