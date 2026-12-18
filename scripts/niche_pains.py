#!/usr/bin/env python3
"""
Research a niche's problems (see prospector/pains.py) and save its sheet, which the
dashboard shows beside the call guide.

Each run ADDS to the earlier ones: it thinks up new job searches and reads only what
it hasn't read yet. Run it again to go further.

    python scripts/niche_pains.py --list
    python scripts/niche_pains.py freight                        # 5 new job searches
    python scripts/niche_pains.py freight --job-terms 15 --ad-pages 3 --max-ads 200
    python scripts/niche_pains.py freight --term "administrativo aduanas"
    python scripts/niche_pains.py freight --url https://…        # read a page you found
    python scripts/niche_pains.py freight --searches 2           # paid Google searches
    python scripts/niche_pains.py freight --max-ads 0            # just redo the sheet
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # find prospector/

from prospector import db, pains
from prospector.config import load_env, make_client


def main() -> int:
    d = pains.Options()
    ap = argparse.ArgumentParser(description="Investiga los problemas de un nicho.")
    ap.add_argument("niche", nargs="?", help="Nombre del nicho, o parte de él.")
    ap.add_argument("--list", action="store_true", help="Lista los nichos y termina.")
    ap.add_argument("--max-usd", type=float, default=d.max_usd,
                    help="Tope de gasto de esta pasada (%(default)s $).")
    ap.add_argument("--job-terms", type=int, default=d.job_terms,
                    help="Búsquedas de empleo nuevas que se inventa (%(default)s).")
    ap.add_argument("--term", action="append", default=[], help="Búsqueda de empleo tuya.")
    ap.add_argument("--ad-pages", type=int, default=d.ad_pages,
                    help="Páginas de resultados por búsqueda (%(default)s).")
    ap.add_argument("--max-ads", type=int, default=d.max_ads,
                    help="Ofertas nuevas como máximo (%(default)s).")
    ap.add_argument("--searches", type=int, default=d.searches,
                    help="Búsquedas en Google, de pago (%(default)s).")
    ap.add_argument("--url", action="append", default=[], help="Página que leer también.")
    args = ap.parse_args()

    load_env()
    db.init_db()
    cats = db.list_categories()
    if args.list or not args.niche:
        print("\n".join(c["name"] for c in cats))
        return 0
    found = [c for c in cats if args.niche.lower() in c["name"].lower()]
    if len(found) != 1:
        print(f"«{args.niche}» coincide con {len(found)} nichos. Usa --list para verlos.")
        return 1
    options = pains.Options(
        max_usd=args.max_usd, job_terms=args.job_terms, terms=args.term,
        ad_pages=args.ad_pages, max_ads=args.max_ads, searches=args.searches, urls=args.url)
    try:
        pains.research_niche(found[0], lambda http: make_client(http_client=http), options)
    except pains.BudgetStop as e:
        print(f"Parado: {e} Lo encontrado está guardado: vuelve a lanzarlo para seguir.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
