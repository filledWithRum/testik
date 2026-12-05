"""Collect numeric observations from public sources for the educational prototype."""

import argparse
import csv
import html
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http.client import IncompleteRead
from pathlib import Path
from time import sleep
from unicodedata import normalize
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from pypdf import PdfReader

from planning.files import FORECAST_DATA, write_atomic
from planning.forecast import ICE_EVENTS, ice_issue_date, temperature_features


BULLETIN_INDEX = "https://www.albvvp.ru/activity/sudovoditelyam/north-bulletin/"
ICE_ARCHIVE = "https://noaadata.apps.nsidc.org/NOAA/G01187/ice.69"
WEATHER_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
OCR_DIGITS = str.maketrans("OoОоЗзIiLl|t", "000033111111")
DIGIT = r"[0-9OoОоЗзIiLl|t]"


def download(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "testik-educational-prototype/1.0"})
    for attempt in range(3):
        wait = 2 ** attempt
        try:
            with urlopen(request, timeout=12) as response:
                return response.read()
        except HTTPError as error:
            if attempt == 2 or (error.code != 429 and error.code < 500):
                raise
            retry_after = error.headers.get("Retry-After", "")
            if retry_after.isdecimal():
                wait = int(retry_after)
                if wait > 30:
                    raise
        except (URLError, TimeoutError, IncompleteRead):
            if attempt == 2:
                raise
        sleep(wait)


def save_csv(name: str, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"No data for {name}")
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    write_atomic(FORECAST_DATA / name, stream.getvalue())


def bulletin_links() -> dict[date, str]:
    page = html.unescape(download(BULLETIN_INDEX).decode("utf-8"))
    links = {}
    for path in re.findall(r'href="([^"]*detail\.php\?section=north-bulletin&code=[^"]*sever[^"]*)"', page):
        match = re.search(r"(\d{1,2})-(\d{2})-2026$", path)
        if match:
            day, month = map(int, match.groups())
            observed = date(2026, month, day)
            if date(2026, 6, 15) <= observed <= date(2026, 9, 30):
                links[observed] = urljoin(BULLETIN_INDEX, path)
    return links


def bulletin_pdf(observed: date, url: str, cache: Path | None) -> bytes:
    cached = cache / f"{observed}.pdf" if cache else None
    if cached and cached.is_file():
        return cached.read_bytes()
    page = html.unescape(download(url).decode("utf-8"))
    link = re.search(r'href="([^"]*download\.php\?element_id=\d+&file_id=\d+)"', page)
    if not link:
        raise ValueError(f"No PDF link for {observed}: {url}")
    data = download(urljoin(url, link[1]))
    if cached and data.startswith(b"%PDF"):
        cached.write_bytes(data)
    return data


def read_bulletin(observed: date, url: str, cache: Path | None) -> dict:
    pdf = PdfReader(io.BytesIO(bulletin_pdf(observed, url, cache)))
    text = normalize("NFKC", " ".join(
        " ".join(page.extract_text(extraction_mode="layout").split()) for page in pdf.pages
    ))
    levels = re.search(r"УРОВНИ\s+(.*?)\s+(?:ПРОГНОЗ|ГЛУБИНЫ|река Сартанг)", text, re.IGNORECASE)
    depths = re.search(
        r"Г[ЛlI]УБИНЫ\s*р[ес]ка\s*Я[н1Ii]{1,3}а\s+(.*?)\s+р[ес]ка\s*(?:И[н1Ii]{1,3}дигирка|Колыма)",
        text, re.IGNORECASE,
    )
    stage_pattern = rf"Усть\s*[-–—]\s*Ку[йи][гr]а\s*({DIGIT}{{3,4}})(?=\s|/|$)"
    stage = re.search(stage_pattern, levels[1], re.IGNORECASE) if levels else None
    stage_cm = int(stage[1].translate(OCR_DIGITS)) if stage else None

    # The named shallow changes during the season. Target the pair of reaches,
    # and keep the published lower bound when the bulletin says “above N cm”.
    depth_text = depths[1] if depths else ""
    middle = r"Северн[^\s;,.*–—-]*"
    first_reach = rf"Усть\s*[-–—]?\s*Куйга\s*[-–—*]\s*{middle}"
    second_reach = rf"{middle}\s*[-–—*]\s*Ниж[\w.]+?ск"
    first = re.search(rf"{first_reach}(.*?)(?={second_reach}|$)", depth_text, re.IGNORECASE)
    second = re.search(rf"{second_reach}(.*?)(?=Ниж[\w.]+?ск\s*[-–—*]|$)", depth_text, re.IGNORECASE)

    def depth(section: re.Match | None) -> tuple[int | None, str]:
        if section is None:
            return None, ""
        pair = rf"(?:(св[ыь][1l]?[шщ][1l]?[её])\s*)?({DIGIT}{{2,3}})\s*[/|l]\s*{DIGIT}{{2,3}}"
        match = re.search(pair, section[1], re.IGNORECASE)
        if not match:
            return None, ""
        return int(match[2].translate(OCR_DIGITS)), "lower_bound" if match[1] else "measured"

    kuyga, kuyga_kind = depth(first)
    severny, severny_kind = depth(second)
    return {
        "date": observed.isoformat(),
        "stage_cm": stage_cm,
        "kuyga_severny_cm": kuyga,
        "severny_nizhneyansk_cm": severny,
        "kuyga_severny_kind": kuyga_kind,
        "severny_nizhneyansk_kind": severny_kind,
        "source_url": url,
    }


def fetch_water(cache: Path | None) -> None:
    links = bulletin_links()
    if len(links) < 100:
        raise ValueError(f"Only {len(links)} bulletin pages found in the 2026 archive")
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    rows = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        downloads = [(day, executor.submit(read_bulletin, day, url, cache)) for day, url in sorted(links.items())]
        for day, result in downloads:
            try:
                rows.append(result.result())
            except (URLError, TimeoutError, IncompleteRead) as error:
                print(f"Skipped bulletin {day}: {error}", flush=True)
    if len(rows) < 95:
        raise ValueError(f"Only {len(rows)} bulletins downloaded")
    print("Water:", {key: sum(row[key] is not None for row in rows) for key in
                     ("stage_cm", "kuyga_severny_cm", "severny_nizhneyansk_cm")}, flush=True)
    save_csv("water_2026.csv", rows)


def get_temperatures(start: date, end: date) -> dict[date, float]:
    query = urlencode({
        "latitude": 70.75, "longitude": 136.0833,
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "daily": "temperature_2m_mean", "models": "era5", "timezone": "GMT",
    })
    series = json.loads(download(f"{WEATHER_ARCHIVE}?{query}"))["daily"]
    return {
        date.fromisoformat(day): value
        for day, value in zip(series["time"], series["temperature_2m_mean"], strict=True)
        if value is not None
    }


def observed_ice_dates() -> dict[tuple[int, str], str]:
    targets = {}
    columns = {"first_ice": 1, "freeze_up": 7, "spring_drift": 11, "ice_free": 16}
    for row in csv.reader(download(ICE_ARCHIVE).decode("ascii").splitlines()):
        if not row or not row[0].strip().isdigit():
            continue
        hydrological_year = int(row[0])
        for event, index in columns.items():
            day, month = map(int, row[index:index + 2])
            if day == 99 or month == 99:
                continue
            year = hydrological_year - (ICE_EVENTS[event] == "autumn")
            targets[year, event] = date(year, month, day).isoformat()
    return targets


def fetch_ice() -> None:
    targets = observed_ice_dates()
    temperatures = {}
    for year in (1944, 1954, 1964, 1974, 1984, 2026):
        end = date(min(year + 9, 1992), 12, 31) if year < 2026 else date(2026, 9, 14)
        temperatures.update(get_temperatures(date(year, 1, 1), end))
    rows = []
    for year in [*range(1944, 1993), 2026]:
        for season in ("spring", "autumn"):
            issue = ice_issue_date(year, season)
            rows.append({
                "issue_on": issue.isoformat(),
                "season": season,
                **temperature_features(temperatures, issue, season),
                **{event: targets.get((year, event), "") if event_season == season else ""
                   for event, event_season in ICE_EVENTS.items()},
            })
    print("Ice:", {event: sum(bool(row[event]) for row in rows) for event in ICE_EVENTS}, flush=True)
    save_csv("ice_yubileynaya.csv", rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", choices=("water", "ice", "all"), default="all")
    parser.add_argument("--pdf-cache", type=Path, help="Reuse downloaded 2026 bulletins in a local directory")
    args = parser.parse_args()
    if args.source in ("water", "all"):
        fetch_water(args.pdf_cache)
    if args.source in ("ice", "all"):
        fetch_ice()


if __name__ == "__main__":
    main()
