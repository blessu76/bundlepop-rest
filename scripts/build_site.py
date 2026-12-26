#!/usr/bin/env python3
"""Build the static Bundlepop site into _site/ (or check it for drift with --check).

Sources: content/copy.json (12 languages), assets/, public/, geo.json.
Output is _site/ (git-ignored; built fresh in CI). public/ holds committed statics (CNAME, .nojekyll).
"""
import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
OUT = ROOT / "_site"
sys.path.insert(0, str(ROOT / "vendor"))

from ipe_web_kit import geo, jsonld, langswitch, languages, llms, seo, sitemap, ui
from ipe_web_kit.seo import esc

DOMAIN = (PUBLIC / "CNAME").read_text(encoding="utf-8").strip()
BASE = "https://" + DOMAIN
# 공통 문서는 언어별 경로만 있다(https://ipe.rest/legal/ 는 404).
PRIVACY_SHARED = {"ko": "https://ipe.rest/ko/legal/privacy/"}
PRIVACY_SHARED_DEFAULT = "https://ipe.rest/en/legal/privacy/"
TERMS_SHARED = {"ko": "https://ipe.rest/ko/legal/terms/"}
TERMS_SHARED_DEFAULT = "https://ipe.rest/en/legal/terms/"
COPY = json.loads((ROOT / "content/copy.json").read_text(encoding="utf-8"))
SITE = json.loads((ROOT / "content/site.json").read_text(encoding="utf-8"))
GEO = geo.load(ROOT / "geo.json")
SECTIONS = ("", "play/", "journal/")
SOON = "soon"


def privacy_shared(lang):
    return PRIVACY_SHARED.get(lang, PRIVACY_SHARED_DEFAULT)


def terms_shared(lang):
    return TERMS_SHARED.get(lang, TERMS_SHARED_DEFAULT)


def route(lang, section=""):
    return "/" + ("" if lang == languages.DEFAULT else f"{lang}/") + section


def alternate_urls(section):
    return {lang: BASE + route(lang, section) for lang in languages.SUPPORTED}


def asset_url(name, data):
    return f"/assets/{name}?v={hashlib.sha256(data).hexdigest()[:10]}"


def game_data(lang, copy, artwork):
    return jsonld.script(jsonld.graph(
        seo.ORG,
        jsonld.softwareapplication(
            copy["name"] + " - " + copy["subname"],
            url=BASE + route(lang),
            category="GameApplication",
            os=["iOS", "Android"],
            description=copy["description"],
            image=BASE + artwork["og"],
            publisher=seo.org_ref(),
            mobile=True,
            extra={"inLanguage": lang, "genre": ["Casual", "Action"]},
        ),
    ))


def facts(copy):
    return "".join(f"<li>{esc(item)}</li>" for item in copy["facts"])


# 첫 화면 갤러리 — 실제 게임 화면(assets/images/shot-*.png). shotAlts·shotCaptions 와 같은 순서.
GALLERY = ("shot-battle.png", "shot-king.png", "shot-away.png")


def render_gallery(lang, copy, artwork):
    shots = []
    for name, alt, caption in zip(GALLERY, copy["shotAlts"], copy["shotCaptions"]):
        url = asset_url(f"images/{name}", artwork["images"][name])
        shots.append(f"""<figure class="shot">
      <img src="{esc(url)}" alt="{esc(alt)}" width="540" height="1200" loading="lazy" decoding="async">
      <figcaption>{esc(caption)}</figcaption>
    </figure>""")
    shots = "\n    ".join(shots)
    features = "".join(
        f"""<li><h3>{esc(title)}</h3><p>{esc(text)}</p></li>"""
        for title, text in zip(copy["featureTitles"], copy["featureTexts"])
    )
    return f"""<section class="gallery wrap">
  <h2>{esc(copy["galleryTitle"])}</h2>
  <p class="intro">{esc(copy["galleryIntro"])}</p>
  <div class="shots">
    {shots}
  </div>
</section>
<section class="features wrap">
  <h2>{esc(copy["featureTitle"])}</h2>
  <p class="intro">{esc(copy["featureIntro"])}</p>
  <ul class="feature-list">{features}</ul>
</section>"""


def render_home(lang, copy, artwork):
    rules = "".join(f"<li>{esc(rule)}</li>" for rule in copy["rules"])
    return f"""<section class="hero wrap">
  <div class="hero-copy">
    <p class="tagline">{esc(copy["tagline"])}</p>
    <h1>{esc(copy["name"])}</h1>
    <p class="hero-sub">{esc(copy["subname"])}</p>
    <p class="hero-line">{esc(copy["hero"])}</p>
    <p class="intro">{esc(copy["description"])}</p>
    <div class="actions">
      <a class="action" href="{route(lang, 'play/')}">{esc(copy["how"])}</a>
      <button type="button" disabled class="action store">{esc(copy["appTitle"])} <span>{esc(copy[SOON])}</span></button>
    </div>
    <p class="app-note">{esc(copy["appText"])}</p>
  </div>
  <ul class="facts">{facts(copy)}</ul>
</section>
{render_gallery(lang, copy, artwork)}
<section class="how wrap">
  <div><h2>{esc(copy["how"])}</h2><ol>{rules}</ol></div>
  <p class="read-story"><a href="{route(lang, 'journal/')}">{esc(copy["readStory"])}</a></p>
</section>"""


def render_detail(lang, section, copy):
    back = f'<a class="back" href="{route(lang)}">{esc(copy["home"])}</a>'
    if section == "play/":
        steps = "".join(f"<li>{esc(step)}</li>" for step in copy["steps"])
        return f"""<section class="page wrap">
  <h1>{esc(copy["how"])}</h1>
  <p class="intro">{esc(copy["playIntro"])}</p>
  <section class="page-section"><ol class="steps">{steps}</ol></section>
  <ul class="facts">{facts(copy)}</ul>
  {back}
</section>"""
    if section == "journal/":
        body = "".join(f"<p>{esc(par)}</p>" for par in copy["articleBody"])
        return f"""<section class="page wrap">
  <h1>{esc(copy["journal"])}</h1>
  <p class="intro">{esc(copy["journalIntro"])}</p>
  <article class="entry">
    <h2>{esc(copy["articleTitle"])}</h2>
    <p class="deck">{esc(copy["articleDate"])} — {esc(copy["articleDeck"])}</p>
    {body}
  </article>
  {back}
</section>"""
    return f'<section class="page wrap"><h1>{esc(copy["missing"])}</h1>{back}</section>'


def render_page(lang, section, stylesheets, scripts, artwork):
    copy = COPY[lang]
    is_home = section == ""
    missing = section == "404.html"
    brand = copy["name"]
    title = {
        "": f'{brand} — {copy["tagline"]}',
        "play/": f'{copy["how"]} — {brand}',
        "journal/": f'{copy["journal"]} — {brand}',
        "404.html": f'404 — {brand}',
    }[section]
    desc = {
        "": copy["description"], "play/": copy["playIntro"], "journal/": copy["journalIntro"],
        "404.html": copy["missing"],
    }[section]
    description = esc(seo.meta_desc(desc))
    url = BASE + route(lang, section)
    indexing = (
        '<meta name="robots" content="noindex,follow">'
        if missing else
        f'<link rel="canonical" href="{url}">\n'
        + seo.alternate_links(alternate_urls(section), x_default=BASE + route("en", section))
    )
    metadata = game_data(lang, copy, artwork) if is_home else ""
    stylesheet_tags = "\n".join(f'<link rel="stylesheet" href="{esc(path)}">' for path in stylesheets)
    lang_entry = " data-language-entry" if lang == "en" and not missing else ""
    select = langswitch.select_html(lang, lambda code: route(code, "" if missing else section))
    content = render_home(lang, copy, artwork) if is_home else render_detail(lang, section, copy)
    return f"""<!doctype html>
<html lang="{lang}" dir="{langswitch.dir_for(lang)}"{lang_entry}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{description}">
<link rel="icon" type="image/png" href="{esc(artwork['favicon'])}">
<link rel="apple-touch-icon" href="{esc(artwork['favicon'])}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(brand)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{esc(BASE + artwork['og'])}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
{indexing}
{stylesheet_tags}
{metadata}
{langswitch.script(scripts)}
<script defer src="{esc(scripts["local"])}"></script>
</head>
<body>
<header class="masthead">
  <div class="wrap">
    <a class="wordmark" href="{route(lang)}"><span class="brand-mark" aria-hidden="true">✿</span>{esc(brand)}</a>
    <div class="header-links"><a href="{route(lang, 'journal/')}">{esc(copy["journal"])}</a>{select}</div>
  </div>
</header>
<main>
{content}
</main>
<footer class="footer">
  <div class="wrap">
    <div class="footer-links"><a href="{terms_shared(lang)}">{esc(copy["terms"])}</a><a href="{privacy_shared(lang)}">{esc(copy["privacy"])}</a></div>
    {ui.studio_line(label="", year=2026)}
  </div>
</footer>
</body>
</html>
"""


def sitemap_xml(pages):
    entries = []
    for section in SECTIONS:
        alts = alternate_urls(section)
        x_default = alts["en"]
        for lang in languages.SUPPORTED:
            entries.append({
                "loc": alts[lang], "lang": lang, "type": section.strip("/") or "home",
                "alternates": dict(alts), "x_default": x_default,
            })
    problems = sitemap.check(entries, langs=list(languages.SUPPORTED))
    if problems:
        raise ValueError("sitemap: " + "; ".join(problems))
    return sitemap.build(entries, BASE, split=(), today=pages["today"])["sitemap.xml"]


def robots_txt():
    return geo.render_robots(GEO)


def llms_txt(pages):
    cfg = dict(GEO)
    cfg["langs"] = list(languages.SUPPORTED)
    cfg["llms"] = {
        "name": "Bundlepop",
        "summary": "Bundlepop is a portrait idle RPG about a brave raccoon cook. Battle monsters, power up with gold, and climb toward the next big boss—even while you take a break.",
        "links": [
            ["Game overview", BASE + "/"],
            ["How to play", BASE + "/play/"],
            ["Journal", BASE + "/journal/"],
            ["Privacy policy", PRIVACY_SHARED_DEFAULT],
            ["Terms of use", TERMS_SHARED_DEFAULT],
        ],
    }
    return llms.build(cfg, posts=[])


def expected_files(pages):
    css = (ROOT / "assets/bundlepop.css").read_bytes()
    script = (ROOT / "assets/language.js").read_bytes()
    og = (ROOT / "assets/design/og.png").read_bytes()
    favicon = (ROOT / "assets/favicon.png").read_bytes()
    gallery = {name: (ROOT / "assets/images" / name).read_bytes() for name in GALLERY}
    artwork = {
        "og": asset_url("design/og.png", og),
        "favicon": asset_url("favicon.png", favicon),
        "images": gallery,
    }
    css_urls = (
        f"/assets/ipe-kit.css?v={ui.css_version()}",
        asset_url("bundlepop.css", css),
    )
    scripts = {"js": f"/assets/ipe-lang.js?v={langswitch.asset_version()}", "local": asset_url("language.js", script)}
    files = {
        "CNAME": DOMAIN + "\n",
        ".nojekyll": b"",
        "assets/bundlepop.css": css,
        "assets/language.js": script,
        "assets/ipe-kit.css": ui.CSS.read_bytes(),
        "assets/ipe-lang.js": langswitch.JS.read_bytes(),
        "assets/design/og.png": og,
        "assets/favicon.png": favicon,
        "robots.txt": robots_txt(),
        "sitemap.xml": sitemap_xml(pages),
        "404.html": render_page("en", "404.html", css_urls, scripts, artwork),
    }
    for name, data in gallery.items():
        files[f"assets/images/{name}"] = data
    files.update(llms_txt(pages))
    for lang in languages.SUPPORTED:
        for section in SECTIONS:
            files[route(lang, section).lstrip("/") + "index.html"] = render_page(lang, section, css_urls, scripts, artwork)
    return {path: text.encode("utf-8") if isinstance(text, str) else text for path, text in files.items()}


def safe_out_dir(raw):
    """--out 안전 관문: 레포 루트·홈·파일시스템 루트·시스템 임시 폴더 밖이면 rmtree 대상으로 쓰지 않는다.

    돌려주는 값은 확인된 절대 경로이고, 위험하면 SystemExit 로 멈춘다(레포 밖 경로에서 relative_to 로 죽지 않게).
    """
    target = Path(raw)
    target = (ROOT / target).resolve() if not target.is_absolute() else target.resolve()
    home = Path.home().resolve()
    tmp = Path(tempfile.gettempdir()).resolve()
    root = ROOT.resolve()
    if target == root or target == home or target == Path(target.anchor) or target == tmp:
        raise SystemExit("--out refused (dangerous path): %s" % target)
    tmp_roots = {tmp, Path("/tmp").resolve()}
    inside_root = root in target.parents
    inside_tmp = any(t in target.parents for t in tmp_roots)
    if not (inside_root or inside_tmp):
        raise SystemExit("--out must be inside the repo or the system temp dir: %s" % target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--out", default=str(OUT), help="output dir (default _site)")
    parser.add_argument("--today", default=None,
                        help="override sitemap lastmod (YYYY-MM-DD); default comes from content/site.json")
    args = parser.parse_args()
    today = args.today or SITE["lastmod"]
    pages = {"today": today}
    files = expected_files(pages)
    target = safe_out_dir(args.out)
    if args.check:
        actual = {f.relative_to(target).as_posix() for f in target.rglob("*") if f.is_file()}
        stale = sorted(set(files) ^ actual)
        stale.extend(p for p in sorted(set(files) & actual) if (target / p).read_bytes() != files[p])
        if stale:
            print("Stale output. Run python3 scripts/build_site.py:", *stale, sep="\n", file=sys.stderr)
            return 1
        print(f"Static output matches ({len(files)} files)")
        return 0
    if target.exists():
        shutil.rmtree(target)
    for path, data in files.items():
        output = target / path
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    shown = target.relative_to(ROOT) if ROOT.resolve() in target.parents else target
    print(f"Built {len(files)} files in {shown}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
