#!/usr/bin/env python3
"""
packgrabbarr — force-grabs season packs from Sonarr for aired episodes that
Sonarr refuses to auto-grab because the pack isn't an upgrade for *every*
episode it contains (Sonarr by design: Sonarr/Sonarr#6378).

Targets two kinds of episodes: MISSING (monitored, aired, no file) and
UPGRADE (has a file below the profile cutoff — native Sonarr won't touch
these from a pack either, so we only grab if it's a strict quality upgrade,
to avoid re-grab loops).

Replicates the manual "grab" action via the Sonarr API to bypass that rule,
then hands the release to episodeskiparr with the explicit episode list to keep,
and lets the rest of the pipeline (qBittorrent -> import -> Decluttarr) run
unchanged.

See README for environment variable configuration.
"""

import json
import os
import time
import urllib.request
import urllib.error
from urllib.parse import urlencode
from datetime import datetime, timezone, timedelta

from healthcheck import beat

SONARR_URL = os.environ.get("SONARR_URL", "http://sonarr:8989").rstrip("/")
EPISODESKIPARR_URL = os.environ.get("EPISODESKIPARR_URL", "")
API_KEY = os.environ.get("SONARR_API_KEY")
INTERVAL = int(os.environ.get("INTERVAL", "900"))
SEARCH_DELAY = float(os.environ.get("SEARCH_DELAY", "5"))
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"
RUN_ONCE = os.environ.get("RUN_ONCE", "false").lower() == "true"
MAX_AGE_DAYS = int(os.environ.get("MAX_AGE_DAYS", "0"))
SAFE_REJECTIONS = [s.strip().lower() for s in os.environ.get(
    "SAFE_REJECTIONS", "existing file,custom format,upgrade"
).split(",") if s.strip()]

if not API_KEY:
    raise SystemExit("SONARR_API_KEY is required")

API = f"{SONARR_URL}/api/v3"
HEADERS = {"X-Api-Key": API_KEY, "Content-Type": "application/json"}


def log(msg):
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def _req(method, path, params=None, body=None):
    url = f"{API}{path}"
    if params:
        url += "?" + urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=HEADERS, method=method)
    with urllib.request.urlopen(req, timeout=180) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def get(path, params=None):
    return _req("GET", path, params=params)


def post(path, body):
    return _req("POST", path, body=body)

def notify_episodeskiparr(name, season=None, episodes=None):
    if not EPISODESKIPARR_URL:
        return
    try:
        payload = {"name": name}
        if season is not None:
            payload["season"] = season
        if episodes:
            payload["episodes"] = sorted(episodes)
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            EPISODESKIPARR_URL, data=data,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = resp.read().decode(errors="replace")
        log(f"  episodeskiparr notified -> {resp.status}: {body[:200]}")
    except Exception as e:
        log(f"  WARN episodeskiparr notify failed: {e}")

def aired(ep):
    d = ep.get("airDateUtc")
    if not d:
        return False
    try:
        dt = datetime.fromisoformat(d.replace("Z", "+00:00"))
    except ValueError:
        return False
    now = datetime.now(timezone.utc)
    if dt > now:
        return False
    if MAX_AGE_DAYS and dt < now - timedelta(days=MAX_AGE_DAYS):
        return False
    return True


def rejection_is_safe(rel):
    """True if the release is not rejected, or every rejection is a 'soft' one."""
    if not rel.get("rejected"):
        return True
    reasons = rel.get("rejections") or []
    if not reasons:
        return True
    for r in reasons:
        rl = str(r).lower()
        if not any(s in rl for s in SAFE_REJECTIONS):
            return False
    return True


def covers(rel, season, ep_num):
    sn = rel.get("mappedSeasonNumber")
    if sn is None:
        sn = rel.get("seasonNumber")
    if sn != season:
        return False
    if rel.get("fullSeason"):
        return True
    eps = rel.get("mappedEpisodeNumbers") or rel.get("episodeNumbers") or []
    return ep_num in eps


def pick(cands):
    return sorted(
        cands,
        key=lambda r: (
            r.get("customFormatScore", 0) or 0,
            r.get("qualityWeight", 0) or 0,
            r.get("seeders", 0) or 0,
        ),
        reverse=True,
    )[0]


def queue_blocklist():
    """Episodes / (series, season) currently downloading, so we don't double-grab."""
    ep_ids, seasons = set(), set()
    try:
        q = get("/queue", {"pageSize": 1000, "includeEpisode": "true"})
    except Exception as e:
        log(f"WARN could not read queue: {e}")
        return ep_ids, seasons
    for rec in (q or {}).get("records", []):
        if rec.get("episodeId"):
            ep_ids.add(rec["episodeId"])
        sid = rec.get("seriesId")
        sn = (rec.get("episode") or {}).get("seasonNumber")
        if sid is not None and sn is not None:
            seasons.add((sid, sn))
    return ep_ids, seasons


def cutoff_unmet():
    """Episodes below Sonarr's own quality cutoff — same #6378 pack-rejection
    limitation applies to these too."""
    out = set()
    page = 1
    while True:
        try:
            r = get("/wanted/cutoff",
                    {"pageSize": 1000, "page": page,
                     "includeSeries": "false", "includeEpisode": "false"})
        except Exception as e:
            log(f"WARN could not read cutoff-unmet: {e}")
            break
        recs = (r or {}).get("records", [])
        for rec in recs:
            out.add((rec.get("seriesId"),
                     rec.get("seasonNumber"),
                     rec.get("episodeNumber")))
        total = (r or {}).get("totalRecords", 0)
        if not recs or page * 1000 >= total:
            break
        page += 1
    return out


def profile_rank_map(profile_id):
    """quality id -> rank (higher = better) from the quality profile's order.
    Qualities grouped together share the group's rank."""
    prof = get(f"/qualityprofile/{profile_id}") or {}
    ranks = {}
    for rank, item in enumerate(prof.get("items", [])):
        subs = item.get("items")
        if subs:
            for sub in subs:
                qid = (sub.get("quality") or {}).get("id")
                if qid is not None:
                    ranks[qid] = rank
        else:
            qid = (item.get("quality") or {}).get("id")
            if qid is not None:
                ranks[qid] = rank
    return ranks


def run_pass():
    series = get("/series") or []
    q_eps, q_seasons = queue_blocklist()
    upgrade_set = cutoff_unmet()
    handled = set()

    for s in series:
        if not s.get("monitored"):
            continue
        sid = s["id"]
        title = s.get("title", f"series {sid}")
        try:
            eps = get("/episode", {"seriesId": sid}) or []
        except Exception as e:
            log(f"WARN could not read episodes: {title}: {e}")
            continue

        # Per-series quality lookups, only when this series has upgrade candidates.
        has_upgrade = any(k[0] == sid for k in upgrade_set)
        file_qual = {}   # episodeFileId -> quality id
        rank = {}        # quality id -> rank (higher = better)
        if has_upgrade:
            try:
                for ef in (get("/episodefile", {"seriesId": sid}) or []):
                    file_qual[ef["id"]] = (
                        (ef.get("quality") or {}).get("quality") or {}).get("id")
            except Exception as e:
                log(f"WARN could not read episodefiles: {title}: {e}")
            try:
                rank = profile_rank_map(s.get("qualityProfileId"))
            except Exception as e:
                log(f"WARN could not read quality profile: {title}: {e}")

        want = {}          # season -> set of ep numbers to obtain (missing | upgrade)
        missing_eps = {}   # season -> set of purely-missing ep numbers
        upgrade_cur = {}   # season -> {ep number: current quality id}
        for ep in eps:
            sn = ep.get("seasonNumber", 0)
            if sn == 0 or not ep.get("monitored"):
                continue
            if not aired(ep) or ep["id"] in q_eps:
                continue
            en = ep["episodeNumber"]
            if not ep.get("hasFile"):
                want.setdefault(sn, set()).add(en)
                missing_eps.setdefault(sn, set()).add(en)
            elif (sid, sn, en) in upgrade_set:
                cq = file_qual.get(ep.get("episodeFileId"))
                if cq is None:
                    continue  # can't judge current quality -> don't risk a loop
                want.setdefault(sn, set()).add(en)
                upgrade_cur.setdefault(sn, {})[en] = cq

        for season, eps_want in sorted(want.items()):
            key = (sid, season)
            if key in q_seasons or key in handled:
                continue
            try:
                releases = get("/release", {"seriesId": sid, "seasonNumber": season}) or []
            except Exception as e:
                log(f"WARN search failed: {title} S{season:02d}: {e}")
                time.sleep(SEARCH_DELAY)
                continue

            season_upg = upgrade_cur.get(season, {})
            season_missing = missing_eps.get(season, set())

            def acceptable(rel):
                if not rejection_is_safe(rel):
                    return False
                covered = [n for n in eps_want if covers(rel, season, n)]
                if not covered:
                    return False
                # A genuinely missing episode justifies any safe release.
                if any(n in season_missing for n in covered):
                    return True
                # Upgrade-only: require a strictly higher quality than the file we
                # already have, so we never re-grab an equal/lower pack in a loop.
                rq = ((rel.get("quality") or {}).get("quality") or {}).get("id")
                rrank = rank.get(rq, -1)
                return any(
                    rrank > rank.get(season_upg[n], -1)
                    for n in covered if n in season_upg
                )

            cands = [r for r in releases if acceptable(r)]
            if not cands:
                time.sleep(SEARCH_DELAY)
                continue

            best = pick(cands)
            covered = sorted(n for n in eps_want if covers(best, season, n))
            label = best.get("title", "?")
            why = ", ".join(best.get("rejections") or []) or "no rejections"
            tag = f"{title} S{season:02d} (want {covered}) -> {label}"
            if DRY_RUN:
                log(f"DRY would grab: {tag}  [{why}]")
                handled.add(key)
            else:
                try:
                    post("/release", {"guid": best["guid"],
                                      "indexerId": best["indexerId"]})
                    log(f"GRABBED: {tag}")
                    notify_episodeskiparr(best["title"], season, covered)
                    handled.add(key)
                except Exception as e:
                    log(f"ERROR grab failed: {tag}: {e}")
            time.sleep(SEARCH_DELAY)


def main():
    log(f"packgrabbarr start | url={SONARR_URL} interval={INTERVAL}s "
        f"dry_run={DRY_RUN} max_age_days={MAX_AGE_DAYS or 'none'} "
        f"safe={SAFE_REJECTIONS}")
    while True:
        beat()  # heartbeat at the top of every pass — proves the loop is alive
        try:
            run_pass()
        except Exception as e:
            log(f"ERROR pass failed: {e}")
        if RUN_ONCE:
            break
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
