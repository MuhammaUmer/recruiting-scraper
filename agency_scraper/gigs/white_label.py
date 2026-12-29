"""Agency white-label PriceEye: same pipeline, agency branding.

Runs the existing PriceEye one-command pipeline (3 CSVs + summary),
then rewrites the client email + cover sheet under the agency's own
name/contact/pricing so the agency can resell it as its own report.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logger = logging.getLogger("gigs.white_label")
DEFAULT_CONFIG = {
    "agency_name": "Your Agency",
    "agency_email": "",
    "agency_site": "",
    "agency_phone": "",
    "price_line": "First week free. We can set up the system for you and design the pipeline for you. Price we will discuss ourselves — WhatsApp +923169230397.",
    "sender_name": "",
}


def load_config(path: Optional[str], overrides: Dict) -> Dict:
    config = dict(DEFAULT_CONFIG)
    if path:
        config.update(json.loads(Path(path).read_text(encoding="utf-8")))
    config.update({k: v for k, v in overrides.items() if v})
    return config


def branded_email(summary: Dict, config: Dict) -> str:
    m = summary["matches"]
    comps = ", ".join(c["name"] for c in summary["competitors"]) or "your competitors"
    return f"""To: {summary.get('email','')}
Subject: {summary['prospect']}: {m['total']} matching products vs {comps} — 3 CSV files attached

Hi {summary['prospect']} team,

We compared your store with {comps} and verified {m['total']} matching
products you both sell (match basis is labelled on every row). Attached,
3 CSV files:
1. Your full product list
2. Matching products head-to-head — your price vs competitor price, with
   images (you are cheaper on {m['cheaper_you']}, competitor cheaper on
   {m['cheaper_competitor']}, same price on {m['same_price']})
3. Competitor product lists

{config['price_line']} Reply to start your free week.

{(config.get('sender_name') + chr(10)) if config.get('sender_name') else ''}{config['agency_name']}
{config['agency_email']}{' | ' + config['agency_phone'] if config.get('agency_phone') else ''}
{config.get('agency_site','')}
"""


def branded_cover(summary: Dict, config: Dict) -> str:
    m = summary["matches"]
    return f"""{config['agency_name']} — Competitor Intelligence Report
{'=' * 60}
Store: {summary['prospect']} ({summary['domain']})
Competitors: {', '.join(c['name'] for c in summary['competitors'])}
Products scraped: {summary['total_products_scraped']}
Matching products: {m['total']} (you cheaper {m['cheaper_you']} /
competitor cheaper {m['cheaper_competitor']} / same {m['same_price']})
Files: {', '.join(Path(v).name for k,v in summary.get('files',{}).items() if str(v).endswith('.csv')) or '3 CSV files'}
Contact: {config['agency_email']} {config.get('agency_site','')}
"""


def run_white_label(prospect_url: str, competitor_urls: List[str],
                    email: str, out_dir: Path, config: Dict,
                    max_products: int = 3000, scrape_fn=None) -> Dict:
    from pipeline import Competitor, Prospect, _competitor_from, _domain_of, run_prospect
    domain = _domain_of(prospect_url)
    name = domain.removeprefix("www.").split(".")[0].title()
    prospect = Prospect(name=name, domain=domain, email=email,
                        competitors=[_competitor_from(c) for c in competitor_urls])
    kwargs = {"scrape_fn": scrape_fn} if scrape_fn else {}
    summary = run_prospect(prospect, Path(out_dir), max_products=max_products,
                           job_prefix="whitelabel", **kwargs)
    out = Path(out_dir)
    (out / "email-draft.txt").write_text(branded_email(summary, config),
                                         encoding="utf-8")
    (out / "agency-cover.txt").write_text(branded_cover(summary, config),
                                          encoding="utf-8")
    summary["agency"] = config
    summary["files"]["agency_cover"] = str(out / "agency-cover.txt")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str),
                                      encoding="utf-8")
    return summary


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="white-label",
        description="Agency white-label competitor report (PriceEye pipeline, your branding).")
    p.add_argument("--prospect", required=True, help="client store URL")
    p.add_argument("--competitors", nargs="+", required=True, help="competitor store URLs")
    p.add_argument("--email", default="", help="client contact email")
    p.add_argument("--config", help="agency branding JSON (agency_name, agency_email, agency_site, price_line)")
    p.add_argument("--agency", default="", help="agency name")
    p.add_argument("--agency-email", default="")
    p.add_argument("--agency-site", default="")
    p.add_argument("--price-line", default="")
    p.add_argument("--agency-phone", default="")
    p.add_argument("--sender-name", default="")
    p.add_argument("--out", default="output/white-label")
    p.add_argument("--max-products", type=int, default=3000)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config = load_config(args.config, {
        "agency_name": args.agency, "agency_email": args.agency_email,
        "agency_site": args.agency_site, "price_line": args.price_line,
        "agency_phone": args.agency_phone, "sender_name": args.sender_name})
    summary = run_white_label(args.prospect, args.competitors, args.email,
                              Path(args.out), config, args.max_products)
    print(json.dumps({"prospect": summary["prospect"],
                      "matches": summary["matches"]["total"],
                      "agency": config["agency_name"],
                      "out": args.out, "flags": summary["flags"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
