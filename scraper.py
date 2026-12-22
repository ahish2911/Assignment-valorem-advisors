"""Playwright scraper for BSE India 'Top Gainers'.
Primary: raw DOM extraction. Fallback: the JSON the page itself fetches (captured in-browser).
On failure, writes debug.png / debug.html / debug_api.json next to this file."""
import json, os, re, time
from playwright.sync_api import sync_playwright

URL = "https://www.bseindia.com/markets/equity/EQReports/mktwatchR.html?filter=gainer*all$all$"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
HEADLESS = os.environ.get("BSE_HEADLESS", "1") != "0"   # set BSE_HEADLESS=0 to watch the browser
HERE = os.path.dirname(os.path.abspath(__file__))

EXTRACT_JS = """
() => [...document.querySelectorAll('table tr')].map(tr => ({
  cells: [...tr.querySelectorAll('th,td')].map(c => c.innerText.trim()),
  href: (tr.querySelector('a[href]') || {}).href || ''
}))
"""
HREF_RE = re.compile(r"/([^/]+)/([^/]+)/(\d{5,6})/?(?:[?#].*)?$")


def _num(text):
    m = re.search(r"-?\d[\d,]*\.?\d*", str(text or "").replace("+", ""))
    return float(m.group().replace(",", "")) if m else None


def _parse_dom(rows):
    idx = {"name": 0, "ltp": 1, "pct": 3}
    for r in rows:
        low = [c.lower() for c in r["cells"]]
        if any("ltp" in c or "price" in c for c in low) and any("%" in c for c in low):
            for i, c in enumerate(low):
                if "name" in c or "security" in c or "company" in c:
                    idx["name"] = i
                elif "ltp" in c or "price" in c:
                    idx["ltp"] = i
                elif "%" in c:
                    idx["pct"] = i
            break
    out = []
    for r in rows:
        c = r["cells"]
        if len(c) <= max(idx.values()) or not r["href"]:
            continue
        m = HREF_RE.search(r["href"])
        price, pct = _num(c[idx["ltp"]]), _num(c[idx["pct"]])
        if m and price is not None and pct is not None:
            out.append({"code": m.group(3), "symbol": m.group(2).upper(),
                        "name": c[idx["name"]].split("\n")[0].strip(),
                        "ltp": price, "pct_change": pct})
    return out


def _find_list(obj):
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            r = _find_list(v)
            if r:
                return r
    return None


def _pick(d, pats):
    for p in pats:
        for k, v in d.items():
            if p in k.lower():
                return v
    return None


def _parse_json(payload):
    out = []
    for d in _find_list(payload) or []:
        code = _pick(d, ["scrip_cd", "scripcode", "securitycode", "scrip_code"])
        sym = _pick(d, ["scripname", "scrip_name", "symbol"])
        name = _pick(d, ["long_name", "longname", "companyname", "company"]) or sym
        ltp = _num(_pick(d, ["ltp", "ltradert", "lastprice", "last", "price"]))
        pct = _num(_pick(d, ["pcg", "percent", "pchange", "chg_per"]))
        if code is not None and ltp is not None and pct is not None:
            out.append({"code": str(code), "symbol": str(sym or "").strip().upper(),
                        "name": str(name or "").strip(), "ltp": ltp, "pct_change": pct})
    return out


def scrape_top_gainers(timeout_s=60):
    captured = []
    with sync_playwright() as p:
        kw = {"headless": HEADLESS, "args": ["--disable-blink-features=AutomationControlled"]}
        if HEADLESS:
            kw["channel"] = "chromium"      # new headless mode, much less detectable
        browser = p.chromium.launch(**kw)
        ctx = browser.new_context(user_agent=UA, locale="en-IN",
                                  viewport={"width": 1366, "height": 900})
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = ctx.new_page()

        def on_response(resp):
            if "bseindia" in resp.url and "json" in (resp.headers.get("content-type") or ""):
                try:
                    captured.append((resp.url, resp.json()))
                except Exception:
                    pass
        page.on("response", on_response)

        data, err = [], None
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=45000)
            deadline = time.time() + timeout_s
            while time.time() < deadline and not data:
                page.wait_for_timeout(1000)
                data = _parse_dom(page.evaluate(EXTRACT_JS))
                if not data:
                    for _, payload in captured:
                        data = _parse_json(payload)
                        if data:
                            break
            if not data:
                err = "No table data appeared (page blocked or selectors changed)"
        except Exception as e:
            err = f"{type(e).__name__}: {e}"

        if err:
            try:
                page.screenshot(path=os.path.join(HERE, "debug.png"))
                with open(os.path.join(HERE, "debug.html"), "w", encoding="utf-8") as f:
                    f.write(page.content())
                with open(os.path.join(HERE, "debug_api.json"), "w", encoding="utf-8") as f:
                    json.dump([{"url": u, "sample": json.dumps(j)[:1500]} for u, j in captured], f, indent=1)
            except Exception:
                pass
        browser.close()
    if err:
        raise RuntimeError(err + " - see debug.png / debug.html / debug_api.json")
    return data


if __name__ == "__main__":
    for row in scrape_top_gainers():
        print(row)