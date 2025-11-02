#!/usr/bin/env python3

import random
from dotenv import load_dotenv
import os
import requests
import hashlib
import csv
import time
import math
import threading
import json
from pathlib import Path
from typing import List, Dict, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
from swiftshadow import QuickProxy

load_dotenv()


# this function was added because of google map behavior, if you run
# this script with different proxies and locations, google map likely returns some result specific to that location that you are live,
# so we need to filtere them
def filter_results_by_bbox(csv_path: Path, bbox: Dict) -> None:
    filtered_rows = []
    try:
        with open(csv_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames
            if not fieldnames:
                return

            for row in reader:
                try:
                    lat = float(row.get("lat", row.get("latitude", 0)))
                    lon = float(row.get("lng", row.get("longitude", 0)))
                except ValueError:
                    continue

                if (
                    bbox["min_lat"] <= lat <= bbox["max_lat"]
                    and bbox["min_lon"] <= lon <= bbox["max_lon"]
                ):
                    filtered_rows.append(row)

        # Overwrite the CSV with filtered results
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(filtered_rows)

    except Exception as e:
        print(f"⚠️ Failed to filter CSV {csv_path.name}: {e}")


def get_bounding_box_of_city(city="", country=""):
    open_street_map_url = "https://nominatim.openstreetmap.org/search"
    params = {"city": city, "country": country, "format": "json", "limit": 1}
    headers = {"User-Agent": "BoundingBoxExample/1.0"}
    response = requests.get(open_street_map_url, params=params, headers=headers)
    data = response.json()[0]
    south, north, west, east = map(float, data["boundingbox"])
    return {"min_lat": south, "max_lat": north, "min_lon": west, "max_lon": east}


def get_list_of_proxy():
    print("fetching list of proxies...")
    proxies = []
    for _ in range(10):
        p = QuickProxy().as_string()
        if p not in proxies:
            proxies.append(p)

    print("proxies:", proxies)
    return proxies


def make_query_id(lat: float, lon: float, radius: int, zoom: int, depth: int) -> str:
    raw = f"{lat:.6f}_{lon:.6f}_{radius}_{zoom}_{depth}"
    return hashlib.md5(raw.encode()).hexdigest()


city = os.getenv("CITY", "Tehran")
country = os.getenv("COUNTRY", "Iran")

CONFIG = {
    "api_base": "http://localhost:8080/api/v1",
    "city_bbox": get_bounding_box_of_city(city, country),
    "search_query": "restaurants",
    "lang": "fa",
    "max_results_per_query": 100,
    "min_radius_meters": 1000,
    "zoom_level": 15,
    "depth": 10,
    "output_dir": "./output",
    "max_concurrent": 5,
    "delay_between_queries": 5,
    "strategy": "quadtree",
    "poll_interval": 5,
    "job_timeout": 500,
    "proxies": get_list_of_proxy(),
    "state_file": "./output/scraper_state.json",
    "result_csv": "./output/result.csv",
}


class StateManager:
    def __init__(self, state_file: Path):
        self.state_file = state_file
        self.states = self._load_states()
        self.lock = threading.Lock()

    def remove_duplicate_queries(self):
        with self.lock:
            unique = {}
            for qid, data in self.states.items():
                if qid not in unique:
                    unique[qid] = data
            self.states = unique
            self._save_states()
            print(f"Removed duplicates, total unique queries: {len(self.states)}")

    def _load_states(self) -> Dict:
        if self.state_file.exists():
            try:
                with open(self.state_file, "r") as f:
                    return json.load(f)
            except Exception as e:
                print(f"⚠️ Error loading state file: {e}")
                return {}
        return {}

    def _save_states(self):
        try:
            with open(self.state_file, "w") as f:
                json.dump(self.states, f, indent=2)
        except Exception as e:
            print(f"⚠️ Error saving state file: {e}")

    def update_state(self, query_id: str, state: str, query_data: Dict = None):
        with self.lock:
            if query_id not in self.states:
                self.states[query_id] = {}

            self.states[query_id]["state"] = state
            self.states[query_id]["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

            if query_data:
                self.states[query_id]["query"] = query_data

            self._save_states()

    def get_unfinished_queries(self) -> List[Dict]:
        unfinished = []
        for query_id, data in self.states.items():
            if (data.get("state") != "finished") and "query" in data:
                query = data["query"].copy()
                query["id"] = query_id
                unfinished.append(query)
        return unfinished

    def get_stats(self) -> Dict:
        stats = {
            "started": 0,
            "finished": 0,
            "pending": 0,
            "failed": 0,
            "total": len(self.states),
        }
        for data in self.states.values():
            state = data.get("state", "unknown")
            if state in stats:
                stats[state] += 1
        return stats


def merge_output_csvs_to_result(output_dir: Path, result_csv: Path):
    """
    Merge all CSV files in output directory into result.csv (append it),
    then delete the individual CSV files from output directory.
    """
    csv_files = list(output_dir.glob("job_*.csv"))

    if not csv_files:
        print("No CSV files to merge in output directory")
        return

    print(f"\nMerging {len(csv_files)} CSV files into result.csv...")

    # Check if result.csv exists to determine if we need to write header
    write_header = not result_csv.exists() or result_csv.stat().st_size == 0

    all_rows = []
    fieldnames = None
    seen_rows = set()
    seen_ids = set()

    if result_csv.exists():
        try:
            with open(result_csv, "r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                fieldnames = reader.fieldnames
                for row in reader:
                    cid = row.get("cid")
                    if cid:
                        seen_ids.add(cid)
                    else:
                        seen_rows.add(tuple(sorted(row.items())))
        except Exception as e:
            print(f"⚠️ Error reading existing result.csv: {e}")

    for csv_file in csv_files:
        filter_results_by_bbox(csv_file, CONFIG["city_bbox"])
        try:
            with open(csv_file, "r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

                if not rows:
                    continue

                if fieldnames is None:
                    fieldnames = reader.fieldnames

                for row in rows:
                    cid = row.get("cid")
                    if cid:
                        if cid not in seen_ids:
                            seen_ids.add(cid)
                            all_rows.append(row)
                    else:
                        row_tuple = tuple(sorted(row.items()))
                        if row_tuple not in seen_rows:
                            seen_rows.add(row_tuple)
                            all_rows.append(row)

        except Exception as e:
            print(f"⚠️ Error reading {csv_file.name}: {e}")
            continue

    if all_rows and fieldnames:
        try:
            with open(result_csv, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                if write_header:
                    writer.writeheader()
                writer.writerows(all_rows)

        except Exception as e:
            print(f"❌ Error writing to result.csv: {e}")
    else:
        print("✓ No new records to add")

    for csv_file in csv_files:
        try:
            csv_file.unlink()
        except Exception as e:
            print(f"⚠️ Error deleting {csv_file.name}: {e}")


def create_job(query: Dict) -> Optional[str]:
    payload = {
        "name": f"scrape_{query['lat']}_{query['lon']}",
        "keywords": [CONFIG["search_query"]],
        "lang": CONFIG["lang"],
        "zoom": query["zoom"],
        "lat": str(query["lat"]),
        "lon": str(query["lon"]),
        "fast_mode": False,
        "radius": query["radius"],
        "depth": query["depth"],
        "email": False,
        "max_time": 3600,
        "proxies": [random.choice(CONFIG["proxies"])]
        if len(CONFIG["proxies"]) > 1
        else [],
    }

    try:
        res = requests.post(f"{CONFIG['api_base']}/jobs", json=payload, timeout=500)
        res.raise_for_status()
        data = res.json()
        return data.get("id")
    except Exception as e:
        print(f"❌ Failed to create job: {e}")
        return None


def get_all_jobs() -> List[Dict]:
    try:
        res = requests.get(f"{CONFIG['api_base']}/jobs", timeout=500)
        res.raise_for_status()
        jobs = res.json()
        return jobs
    except Exception as e:
        print(f"⚠️ Failed to fetch all jobs: {e}")
        return []


def get_job(job_id: str) -> Optional[Dict]:
    try:
        res = requests.get(f"{CONFIG['api_base']}/jobs/{job_id}", timeout=500)
        res.raise_for_status()
        data = res.json()
        return data
    except Exception as e:
        print(f"⚠️ Failed to get job {job_id}: {e}")
        return None


def delete_job(job_id: str) -> bool:
    try:
        res = requests.delete(f"{CONFIG['api_base']}/jobs/{job_id}", timeout=500)
        res.raise_for_status()
        return True
    except Exception as e:
        print(f"⚠️ Failed to delete job {job_id}: {e}")
        return False


def clear_all_jobs():
    jobs = get_all_jobs()
    if not jobs:
        print("✓ No jobs found to delete.")
        return

    deleted = 0
    for job in jobs:
        job_id = job.get("ID")
        if job_id and delete_job(job_id):
            deleted += 1


def download_job_csv(job_id: str, output_dir: Path) -> Optional[Path]:
    try:
        res = requests.get(f"{CONFIG['api_base']}/jobs/{job_id}/download", timeout=500)
        res.raise_for_status()

        output_path = output_dir / f"job_{job_id}_results.csv"
        with open(output_path, "wb") as f:
            f.write(res.content)
        return output_path
    except Exception as e:
        print(f"⚠️ Failed to download CSV for job {job_id}: {e}")
        return None


class BoundingBox:
    def __init__(self, min_lat, max_lat, min_lon, max_lon):
        self.min_lat = min_lat
        self.max_lat = max_lat
        self.min_lon = min_lon
        self.max_lon = max_lon

    def center(self):
        return ((self.min_lat + self.max_lat) / 2, (self.min_lon + self.max_lon) / 2)

    def radius_meters(self):
        lat, lon = self.center()
        lat_diff = abs(self.max_lat - self.min_lat)
        lon_diff = abs(self.max_lon - self.min_lon)
        lat_meters = lat_diff * 111320
        lon_meters = lon_diff * 111320 * math.cos(math.radians(lat))
        return math.sqrt(lat_meters**2 + lon_meters**2) / 2


class AdaptiveQuadtreeSearchStrategy:
    def __init__(self, bbox, max_results=100, min_radius=500):
        self.bbox = bbox
        self.max_results = max_results
        self.min_radius = min_radius
        self.queries = []

    def generate_queries(self):
        self._subdivide(self.bbox)
        print(f"✓ Generated {len(self.queries)} queries")
        return self.queries

    def _subdivide(self, bbox, depth=0):
        center_lat, center_lon = bbox.center()
        radius = bbox.radius_meters()

        if radius < self.min_radius:
            self._add_query(bbox, center_lat, center_lon, radius)
            return

        mid_lat = (bbox.min_lat + bbox.max_lat) / 2
        mid_lon = (bbox.min_lon + bbox.max_lon) / 2

        quadrants = [
            BoundingBox(bbox.min_lat, mid_lat, bbox.min_lon, mid_lon),  # SW
            BoundingBox(bbox.min_lat, mid_lat, mid_lon, bbox.max_lon),  # SE
            BoundingBox(mid_lat, bbox.max_lat, bbox.min_lon, mid_lon),  # NW
            BoundingBox(mid_lat, bbox.max_lat, mid_lon, bbox.max_lon),  # NE
        ]

        for q in quadrants:
            self._subdivide(q, depth + 1)

    def _add_query(self, bbox, lat, lon, radius):
        query_id = make_query_id(
            lat, lon, radius, CONFIG["zoom_level"], CONFIG["depth"]
        )
        self.queries.append(
            {
                "id": query_id,
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "radius": int(radius),
                "zoom": CONFIG["zoom_level"],
                "depth": CONFIG["depth"],
            }
        )


def generate_scraper_queries(config: Dict) -> List[Dict]:
    bbox = BoundingBox(
        config["city_bbox"]["min_lat"],
        config["city_bbox"]["max_lat"],
        config["city_bbox"]["min_lon"],
        config["city_bbox"]["max_lon"],
    )

    strategy = AdaptiveQuadtreeSearchStrategy(
        bbox,
        max_results=config["max_results_per_query"],
        min_radius=config["min_radius_meters"],
    )

    queries = strategy.generate_queries()
    return queries


class ParallelScraper:
    def __init__(self, max_workers: int, output_dir: Path, state_manager: StateManager):
        self.max_workers = max_workers
        self.lock = threading.Lock()
        self.output_dir = output_dir
        self.state_manager = state_manager
        self.completed = 0
        self.failed = 0
        self.total = 0

    def run_single_query(self, query: Dict, idx: int) -> Optional[Path]:
        query_id = query.get("id", f"query_{idx:04d}")

        self.state_manager.update_state(query_id, "started", query)

        job_id = create_job(query)
        if not job_id:
            print(f"Query {query_id}: job creation failed")
            self.state_manager.update_state(query_id, "failed", query)
            return None

        start_time = time.time()

        while True:
            if time.time() - start_time > CONFIG["job_timeout"]:
                self.state_manager.update_state(query_id, "failed", query)
                csv_path = None
                break

            status = get_job(job_id)
            if not status:
                print(f"Query {query_id}: status fetch failed")
                time.sleep(CONFIG["poll_interval"])
                continue

            state = status.get("Status", "").lower()
            if state in ["ok"]:
                print(f"✅ Job {job_id} ({query_id}) finished, downloading CSV...")
                csv_path = download_job_csv(job_id, self.output_dir)
                if csv_path:
                    filter_results_by_bbox(csv_path, CONFIG["city_bbox"])
                    self.state_manager.update_state(query_id, "finished", query)
                else:
                    self.state_manager.update_state(query_id, "failed", query)
                break
            elif state == "failed":
                if "sorry.google" in json.dumps(status).lower():
                    print("Possible rate limit. Pausing for 5 minutes...")
                    time.sleep(300)
                else:
                    self.state_manager.update_state(query_id, "failed", query)
                    csv_path = None
                    break
            elif state in ["pending", "working"]:
                time.sleep(CONFIG["poll_interval"])
                continue
            else:
                time.sleep(CONFIG["poll_interval"])

        delete_job(job_id)

        with self.lock:
            if csv_path:
                self.completed += 1
            else:
                self.failed += 1
            progress = (self.completed + self.failed) / self.total * 100
            print(
                f"Progress: {progress:.1f}% [{self.completed} ok / {self.failed} fail / {self.total} total]"
            )

        return csv_path

    def run_parallel(self, queries: List[Dict]) -> List[Path]:
        max_retries = 3
        attempt = 0
        queries_to_run = queries.copy()

        while queries_to_run and attempt < max_retries:
            attempt += 1
            self.total = len(queries_to_run)
            print(
                f"\nAttempt {attempt}/{max_retries}: Launching {self.total} jobs with {self.max_workers} workers..."
            )

            results = []
            failed_queries = []

            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {
                    executor.submit(self.run_single_query, q, i): q
                    for i, q in enumerate(queries_to_run)
                }
                for fut in as_completed(futures):
                    query = futures[fut]
                    res = fut.result()
                    if res:
                        results.append(res)
                    else:
                        # Track failed queries for retry
                        failed_queries.append(query)
                    time.sleep(random.randint(5, 11))

            # Merge results after each batch
            merge_output_csvs_to_result(self.output_dir, Path(CONFIG["result_csv"]))

            if failed_queries and attempt < max_retries:
                print(f"\n⚠️ {len(failed_queries)} queries failed. Retrying...")
                queries_to_run = failed_queries
            else:
                queries_to_run = []

        if failed_queries:
            print(
                f"\n❌ {len(failed_queries)} queries failed after {max_retries} attempts"
            )

        print(f"\nCompleted: {self.completed}, Failed: {self.failed}")
        return results


def get_queries_to_run(state_file, state_manager):
    queries_to_run = []

    if state_file.exists():
        unfinished_queries = state_manager.get_unfinished_queries()
        if unfinished_queries:
            print(f"\nFound {len(unfinished_queries)} unfinished queries to retry")
            queries_to_run.extend(unfinished_queries)
        else:
            print("\nNo unfinished queries found. Generating new queries...")
            new_queries = generate_scraper_queries(CONFIG)
            queries_to_run.extend(new_queries)
            for q in new_queries:
                state_manager.update_state(q["id"], "pending", q)
    else:
        print("\nState file not found. Generating new queries...")
        new_queries = generate_scraper_queries(CONFIG)
        queries_to_run.extend(new_queries)
        for q in new_queries:
            state_manager.update_state(q["id"], "started", q)

    return queries_to_run


def main():
    print("=" * 60)
    print("Running google map scraper...")
    print(f"City: {city}")
    print(f"Country: {country}")
    print("=" * 60)

    output_dir = Path(CONFIG["output_dir"])
    try:
        output_dir.mkdir(exist_ok=True, parents=True)
    except Exception as e:
        print(f"❌ Failed to create output directory: {e}")
        exit(1)
    result_csv = Path(CONFIG["result_csv"])
    state_file = Path(CONFIG["state_file"])

    merge_output_csvs_to_result(output_dir, result_csv)

    clear_all_jobs()

    state_manager = StateManager(state_file)
    state_manager.remove_duplicate_queries()

    stats = state_manager.get_stats()
    print(
        f"Current state(from previous runs): {stats['started']} started, {stats['pending']} pending, {stats['finished']} finished, {stats['failed']} failed"
    )

    queries_to_run = get_queries_to_run(state_file, state_manager)

    scraper = ParallelScraper(CONFIG["max_concurrent"], output_dir, state_manager)
    csv_files = scraper.run_parallel(queries_to_run)

    print("\n📦 Final merge: Adding new results to result.csv...")
    merge_output_csvs_to_result(output_dir, result_csv)

    final_stats = state_manager.get_stats()
    print("\n" + "=" * 60)
    print("📊 FINAL STATISTICS")
    print("=" * 60)
    print(f"Total queries: {final_stats['total']}")
    print(f"Completed: {final_stats['finished']}")
    print(f"Failed: {final_stats['failed']}")
    print(f"Started (incomplete): {final_stats['started']}")
    print(f"Results saved to: {result_csv}")
    print("=" * 60)


if __name__ == "__main__":
    main()
