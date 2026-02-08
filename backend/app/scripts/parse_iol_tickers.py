"""
Parse ticker symbols from IOL cotizaciones page (Argentina Panel Líderes).

Usage:
    python -m app.scripts.parse_iol_tickers
    uv run python -m app.scripts.parse_iol_tickers

Output: writes data/tickers.json; optional stdout with --json or --symbols-only.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

# Argentina acciones panel líderes
DEFAULT_URL = "https://iol.invertironline.com/mercado/cotizaciones/argentina/acciones/panel-l%C3%ADderes"

# Project root: app/scripts/parse_iol_tickers.py -> .../app/scripts -> .../app -> project root
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_JSON_PATH = DATA_DIR / "tickers.json"

# Link pattern for instrument page (extract titulo id if needed)
TITULO_HREF_RE = re.compile(r"/Titulo/Index/(\d+)")


@dataclass
class TickerRow:
    """Single ticker parsed from the table."""

    symbol: str
    description: str
    titulo_id: str | None = None


def _parse_symbol_cell(cell: "BeautifulSoup") -> TickerRow | None:
    """
    Parse first table cell: link with bold symbol and description.
    Example: <a href="/Titulo/Index/17388"><b>ALUA</b> Aluar</a>
    """
    link = cell.find("a", href=TITULO_HREF_RE)
    if not link:
        return None
    href = link.get("href") or ""
    match = TITULO_HREF_RE.search(href)
    titulo_id = match.group(1) if match else None
    full_text = link.get_text(separator=" ", strip=True)
    symbol = ""
    skip_len = 0
    bold = link.find(["b", "strong"])
    if bold:
        symbol = bold.get_text(strip=True)
        skip_len = len(symbol)
    else:
        text = link.get_text(strip=True)
        star_match = re.match(r"\*{1,2}([A-Z0-9._]+)\*{1,2}", text)
        if star_match:
            symbol = star_match.group(1)
            skip_len = len(star_match.group(0))
        else:
            parts = text.split(None, 1)
            symbol = parts[0] if parts else ""
            skip_len = len(symbol)
    if not symbol:
        return None
    description = full_text[skip_len:].strip() if full_text else ""
    return TickerRow(symbol=symbol, description=description, titulo_id=titulo_id)


def parse_tickers_from_html(html: str, base_url: str = "") -> list[TickerRow]:
    """
    Parse ticker symbols from IOL cotizaciones table HTML.
    Returns list of TickerRow (symbol, description, titulo_id).
    """
    soup = BeautifulSoup(html, "html.parser")
    rows: list[TickerRow] = []
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            cells = tr.find_all("td")
            if not cells:
                continue
            first_cell = cells[0]
            row = _parse_symbol_cell(first_cell)
            if row:
                rows.append(row)
    return rows


def fetch_page(url: str) -> str:
    """Fetch page HTML with a browser-like User-Agent."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
    }
    with httpx.Client(follow_redirects=True, timeout=30.0) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.text


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Parse ticker symbols from IOL Argentina Panel Líderes page."
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help="Page URL to parse (default: Argentina acciones panel líderes)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON array of {symbol, description, titulo_id}",
    )
    parser.add_argument(
        "--symbols-only",
        action="store_true",
        help="Print only symbols to stdout, one per line",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_JSON_PATH,
        metavar="FILE",
        help=f"Write JSON to this file (default: {DEFAULT_JSON_PATH})",
    )
    parser.add_argument(
        "--no-file",
        action="store_true",
        help="Do not write JSON file, only stdout",
    )
    args = parser.parse_args()

    try:
        html = fetch_page(args.url)
    except httpx.HTTPError as e:
        print(f"Failed to fetch page: {e}", file=sys.stderr)
        return 1

    tickers = parse_tickers_from_html(html)
    if not tickers:
        print("No tickers found. Page structure may have changed.", file=sys.stderr)
        return 1

    data = [
        {"symbol": t.symbol, "description": t.description, "titulo_id": t.titulo_id}
        for t in tickers
    ]

    if not args.no_file:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {len(tickers)} tickers to {args.out}", file=sys.stderr)

    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    elif args.symbols_only:
        for t in tickers:
            print(t.symbol)
    else:
        for t in tickers:
            print(f"{t.symbol}\t{t.description}\t{t.titulo_id or ''}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
