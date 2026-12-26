import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

from scripts import build_site as site  # noqa: E402
from ipe_web_kit import geo, languages, sitemap  # noqa: E402

# 콘텐츠에 적힌 날짜에서 나온다 — 어느 날 돌려도 같은 결과.
TODAY = site.SITE["lastmod"]
FILES = site.expected_files({"today": TODAY})
# 글자로 된 산출물만 utf-8 로 읽는다(그림 등 이진 산출물은 뺀다).
TEXT_EXT = (".html", ".txt", ".xml", ".css", ".js", ".svg")
BINARY_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2")
TEXT = {p: b.decode("utf-8") for p, b in FILES.items() if not p.endswith(BINARY_EXT)}

# 사이트가 실제로 나가는 외부 호스트 — 이 목록 밖으로 나가면 실패.
EXTERNAL_HOSTS = {"ipe.rest", "bundlepop.ipe.rest"}
# 번역이 en 과 똑같아도 되는 고유명사·브랜드 (언어별 미번역 검출 예외).
UNTRANSLATED_OK = {"name", "subname", "appTitle"}
# 언어에 따라 철자가 정당하게 같은 낱말 — 미번역이 아니다.
SHARED_WORDS = {("fr", "journal"), ("de", "journal")}

# 문자 종류(script) 이름 — 유니코드 이름표에서 뽑는다.
_HANGUL, _CJK, _KANA, _LATIN = "HANGUL", "CJK", "KANA", "LATIN"
# 이 언어에 나와도 되는 문자 종류. 브랜드 이름 라틴 글자는 _script_of 뒤에서 모두 허용한다.
_ALLOWED_SCRIPTS = {
    "ko": {_HANGUL},
    "ja": {_HANGUL, _CJK, _KANA},
    "zh-Hant": {_CJK},
    "th": {"THAI"},
    "en": {_LATIN}, "es": {_LATIN}, "pt-BR": {_LATIN}, "fr": {_LATIN},
    "de": {_LATIN}, "id": {_LATIN}, "vi": {_LATIN}, "tr": {_LATIN},
}
_LATIN_OK = {_LATIN}


def _script_of(ch):
    name = unicodedata.name(ch, "")
    if "HANGUL" in name:
        return _HANGUL
    if "CJK" in name:
        return _CJK
    if "HIRAGANA" in name or "KATAKANA" in name:
        return _KANA
    if "LATIN" in name:
        return _LATIN
    if "THAI" in name:
        return "THAI"
    return name.split()[0] if name else "?"



class Page(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.feed(TEXT[path])

    def find(self, tag, **selectors):
        return [
            attrs for name, attrs in self.tags
            if name == tag and all(key in attrs and attrs[key] == value for key, value in selectors.items())
        ]

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def page_path(lang, section=""):
    return site.route(lang, section).lstrip("/") + "index.html"


class _LinkTextParser(HTMLParser):
    # 각 <a> 의 href 와 안쪽 글자를 짝지어 모은다(링크 이름표 확인용).
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._href = None
        self._text = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append({"href": self._href, "text": "".join(self._text).strip()})
            self._href = None


def _labeled_links(path):
    return _LinkTextParser(TEXT[path]).links


class KitTests(unittest.TestCase):
    def test_locked_web_kit(self):
        pkg = ROOT / "vendor/ipe_web_kit"
        lock = dict(line.split("=", 1) for line in (ROOT / "vendor/ipe_web_kit.lock").read_text().splitlines()
                    if line.strip() and not line.startswith("#"))
        self.assertEqual((pkg / "KIT_VERSION").read_text().split(), [lock["tag"], lock["commit"]])
        self.assertEqual(hashlib.sha256((pkg / "MANIFEST.sha256").read_bytes()).hexdigest(), lock["manifest_sha256"])

    def test_kit_source_untouched(self):
        r = subprocess.run([sys.executable, str(ROOT / "vendor/ipe_web_kit/vendor.py"), "verify", str(ROOT)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class ContentTests(unittest.TestCase):
    def test_every_language_and_key(self):
        self.assertEqual(set(site.COPY), set(languages.SUPPORTED))
        keys = set(site.COPY["en"])
        for lang, copy in site.COPY.items():
            with self.subTest(lang=lang):
                self.assertEqual(set(copy), keys)
                self.assertEqual(len(copy["rules"]), 3)
                self.assertEqual(len(copy["steps"]), 5)

    def test_all_pages_exist(self):
        for lang in languages.SUPPORTED:
            for section in site.SECTIONS:
                with self.subTest(lang=lang, section=section):
                    self.assertIn(page_path(lang, section), FILES)

    def test_home_has_game_metadata(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                page = Page(page_path(lang))
                self.assertEqual(len(page.find("html", lang=lang)), 1)
                self.assertCountEqual([o["lang"] for o in page.find("option")], languages.SUPPORTED)
                button, = page.find("button", **{"class": "action store"})
                self.assertIn("disabled", button)
                game_json = TEXT[page_path(lang)].split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
                graph = json.loads(game_json)["@graph"]
                game, = [n for n in graph if n.get("@type") == "MobileApplication"]
                self.assertEqual(game["inLanguage"], lang)
                self.assertIn(site.COPY[lang]["name"], game["name"])

    def test_no_invented_store_or_rating(self):
        for lang in languages.SUPPORTED:
            for section in site.SECTIONS:
                html = TEXT[page_path(lang, section)]
                with self.subTest(lang=lang, section=section):
                    for banned in ("apps.apple.com", "play.google.com", "App Store", "Google Play"):
                        self.assertNotIn(banned, html)
                    self.assertNotIn("Squid", html)
                    self.assertNotIn("Red Light", html)

    def test_jsonld_has_no_rating_or_offer(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                graph = json.loads(
                    TEXT[page_path(lang)].split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
                )["@graph"]
                for node in graph:
                    self.assertNotIn("aggregateRating", node)
                    self.assertNotIn("offers", node)
                    self.assertNotIn("numberOfPlayers", node)

    def test_forbidden_terms_absent_everywhere(self):
        joined = "\n".join(TEXT.values())
        for banned in ("Squid Game", "Red Light Green Light", "오징어 게임"):
            self.assertNotIn(banned, joined)

    def test_play_page_explains_rules(self):
        for lang in languages.SUPPORTED:
            html = TEXT[page_path(lang, "play/")]
            with self.subTest(lang=lang):
                self.assertIn(f"<h1>{site.esc(site.COPY[lang]['how'])}</h1>", html)
                for step in site.COPY[lang]["steps"]:
                    self.assertIn(f"<li>{site.esc(step)}</li>", html)

    def test_journal_present(self):
        for lang in languages.SUPPORTED:
            html = TEXT[page_path(lang, "journal/")]
            with self.subTest(lang=lang):
                self.assertIn(f"<h1>{site.esc(site.COPY[lang]['journal'])}</h1>", html)

    def test_no_privacy_or_terms_pages_in_build(self):
        # 자체 처리방침·약관 페이지는 없다 — 공통 문서는 ipe.rest 에 있다.
        for path in FILES:
            with self.subTest(path=path):
                self.assertIsNone(re.search(r"(^|/)(privacy|terms)/", path), path)

    def test_copy_has_no_unused_policy_keys(self):
        dropped = {"privacyIntro", "termsIntro", "policyShared", "policySharedTerms", "privacyBody", "termsBody"}
        for lang, copy in site.COPY.items():
            with self.subTest(lang=lang):
                self.assertFalse(dropped & set(copy), dropped & set(copy))
                self.assertIn("privacy", copy)
                self.assertIn("terms", copy)

    def test_home_shows_app_text(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                self.assertIn(site.esc(site.COPY[lang]["appText"]), TEXT[page_path(lang)])

    def test_no_language_reuses_english_text(self):
        keys = [k for k in site.COPY["en"] if k not in UNTRANSLATED_OK]
        for lang in languages.SUPPORTED:
            if lang == "en":
                continue
            for key in keys:
                if (lang, key) in SHARED_WORDS:
                    continue
                en, other = site.COPY["en"][key], site.COPY[lang][key]
                if isinstance(en, list):
                    for i, (a, b) in enumerate(zip(en, other)):
                        with self.subTest(lang=lang, key=key, i=i):
                            self.assertNotEqual(a, b, f"{lang}.{key}[{i}] is identical to en")
                else:
                    with self.subTest(lang=lang, key=key):
                        self.assertNotEqual(en, other, f"{lang}.{key} is identical to en")

    def test_built_for_another_date(self):
        other = site.expected_files({"today": "2027-01-15"})
        self.assertEqual(set(other), set(FILES))
        self.assertIn("2027-01-15", other["sitemap.xml"].decode("utf-8"))
        self.assertIn(TODAY, FILES["sitemap.xml"].decode("utf-8"))


# 지난 문구 교정에서 새로 생긴 잘못된 표현 — 다시 나오지 않게 막는다.
BANNED_PHRASES = (
    "안팝", "되푸리", "글자 띄로", "외칭",            # ko 오타
    "can not",                                        # en
    "พี่เลี้ยง", "หน้าจ้าง",                            # th (보모·오타)
    "gehen zur Bank", "van al banco",                # de/es 벤치→은행
    "vão para o banco", "banka gider",               # pt-BR/tr 벤치→은행
    "recomeça a mesma rodada do 0.",                 # pt-BR 거리 없이
    "dreht sich um und ruft",                        # de 등 돌리기=돌아보기
    "arkasını döner ve", "arkasını döner ve Korece",  # tr 등 돌리기=돌아보기
)


# 자리 비움 보상의 사실 — 「5분부터, 최대 8시간」. 이 게임의 문구가 지켜야 하는 숫자.
# steps[3] · featureTexts[2] 문장이 두 숫자를 함께 지닌다(모든 언어에서 같은 자리).
AWAY_KEYS = (("steps", 3), ("featureTexts", 2))
# 숫자를 낱말로 쓰는 언어권의 '5'·'8'(각 2가지 표기: 한자어·아라비아 숫자 등).
AWAY_MINUTE_WORDS = {
    "en": ("five", "5"), "ko": ("다섯", "5"), "ja": ("五", "5"), "zh-Hant": ("五", "5"),
    "es": ("cinco", "5"), "pt-BR": ("cinco", "5"), "fr": ("cinq", "5"), "de": ("fünf", "5"),
    "id": ("lima", "5"), "th": ("ห้า", "5"), "vi": ("năm", "5"), "tr": ("beş", "5"),
}
AWAY_HOUR_WORDS = {
    "en": ("eight", "8"), "ko": ("여덟", "8"), "ja": ("八", "8"), "zh-Hant": ("八", "8"),
    "es": ("ocho", "8"), "pt-BR": ("oito", "8"), "fr": ("huit", "8"), "de": ("acht", "8"),
    "id": ("delapan", "8"), "th": ("แปด", "8"), "vi": ("tám", "8"), "tr": ("sekiz", "8"),
}


class CopyRegressionTests(unittest.TestCase):
    def test_banned_phrases_absent_in_copy(self):
        for lang, copy in site.COPY.items():
            for key, value in copy.items():
                values = value if isinstance(value, list) else [value]
                for text in values:
                    for bad in BANNED_PHRASES:
                        with self.subTest(lang=lang, key=key, phrase=bad):
                            self.assertNotIn(bad, text)

    def test_banned_phrases_absent_in_built_site(self):
        joined = "\n".join(TEXT.values())
        for bad in BANNED_PHRASES:
            with self.subTest(phrase=bad):
                self.assertNotIn(bad, joined)

    def _away_texts(self, lang):
        copy = site.COPY[lang]
        for key, index in AWAY_KEYS:
            yield key, copy[key][index]

    def test_away_reward_states_both_numbers_in_every_language(self):
        # 이 게임의 자리 비움 보상은 「5분부터, 최대 8시간」이다. 그 사실이 적힌 문장마다 두 숫자가 다 있어야 한다.
        for lang in languages.SUPPORTED:
            for key, text in self._away_texts(lang):
                lowered = text.lower()
                minutes = AWAY_MINUTE_WORDS[lang]
                hours = AWAY_HOUR_WORDS[lang]
                with self.subTest(lang=lang, key=key):
                    self.assertTrue(any(w.lower() in lowered for w in minutes),
                                    f"{lang}.{key}: 5분이 없습니다 — {text[-56:]}")
                    self.assertTrue(any(w.lower() in lowered for w in hours),
                                    f"{lang}.{key}: 8시간이 없습니다 — {text[-56:]}")

    def test_thai_avoids_nanny_word(self):
        # 옛 게임(bloomcall)의 술래 문구 검사에서 이어온다 — Bundlepop 에는 술래가 없어
        # 'คน' 단어 포함 조건은 이 사이트에 해당하지 않고, nanny(พี่เลี้ยง) 단어 금지만 유지한다.
        joined = "\n".join(
            v if isinstance(v, str) else "\n".join(v)
            for v in site.COPY["th"].values()
        )
        self.assertNotIn("พี่เลี้ยง", joined)

    def test_every_language_uses_only_its_own_script(self):
        # 한 언어의 낱말에 다른 문자권 글자(라틴 언어 속 한글·한자·가나, 한국어 속 깨진 조합 등)가
        # 섞이면 실패한다. 브랜드 이름 등 라틴 글자(ASCII)는 모든 언어에서 허용한다.
        for lang, copy in site.COPY.items():
            for key, value in copy.items():
                texts = value if isinstance(value, list) else [value]
                for text in texts:
                    for ch in text:
                        category = unicodedata.category(ch)
                        # 공백·문장부호·기호·숫자·서식문자는 검사하지 않는다.
                        if ch.isspace() or category[0] in ("P", "S", "N") or category == "Cf":
                            continue
                        script = _script_of(ch)
                        allowed = _ALLOWED_SCRIPTS.get(lang, _LATIN_OK)
                        # 브랜드 이름의 라틴 글자는 어느 언어에나 나온다.
                        if script in allowed or script == "LATIN":
                            continue
                        with self.subTest(lang=lang, key=key, ch=ch):
                            self.fail(
                                f"{lang}.{key}: 이 언어에 맞지 않는 문자 {ch!r} ({unicodedata.name(ch, '?')})"
                            )

    def test_no_broken_hangul_syllables_in_korean(self):
        # 한국어에 끝까지 안 쓰이는(조합이 깨진) 음절이 남지 않았는지 — 표준 현대 한글 음절 11172자 밖.
        allowed = set(site.COPY[lang]["name"] for lang in ("en", "ko"))
        for key, value in site.COPY["ko"].items():
            texts = value if isinstance(value, list) else [value]
            for text in texts:
                for ch in text:
                    if 0xAC00 <= ord(ch) <= 0xD7A3:
                        continue
                    if "HANGUL" not in unicodedata.name(ch, ""):
                        continue
                    with self.subTest(key=key, ch=ch):
                        self.fail(f"ko.{key}: 깨진 한글 자모/음절 {ch!r} ({unicodedata.name(ch, '?')})")


class DiscoveryTests(unittest.TestCase):
    def test_links_alternates_and_cache_busting(self):
        for lang in languages.SUPPORTED:
            for section in site.SECTIONS:
                path = page_path(lang, section)
                route = site.route(lang, section)
                page = Page(path)
                with self.subTest(lang=lang, section=section):
                    self.assertEqual(len(page.find("link", rel="canonical", href=site.BASE + route)), 1)
                    alternates = {t["hreflang"]: t["href"] for t in page.find("link", rel="alternate")}
                    self.assertEqual(alternates, {**site.alternate_urls(section), "x-default": site.BASE + site.route("en", section)})
                    for tag, attribute in (("a", "href"), ("option", "value"), ("link", "href"), ("script", "src"), ("img", "src")):
                        for attrs in page.find(tag):
                            target = urlsplit(attrs.get(attribute, ""))
                            if not target.path.startswith("/") or target.netloc:
                                continue
                            dest = target.path.lstrip("/")
                            real = FILES.get(dest + "index.html") if target.path.endswith("/") else FILES.get(dest)
                            self.assertIsNotNone(real, target.path)
                            if target.path.startswith("/assets/"):
                                self.assertTrue(target.query.startswith("v="), target.path)

    def test_og_meta_on_every_indexable_page(self):
        for path, text in TEXT.items():
            if not path.endswith(".html") or path == "404.html":
                continue
            with self.subTest(path=path):
                for prop in ("og:title", "og:description", "og:image"):
                    self.assertIn(f'property="{prop}"', text)
                self.assertIn('name="twitter:card"', text)
                image = Page(path).find("meta", property="og:image")
                self.assertTrue(image and image[0]["content"].startswith(site.BASE + "/assets/"), image)

    def test_sitemap_and_robots(self):
        conn = geo.load(ROOT / "geo.json")
        self.assertEqual(conn["host"], site.DOMAIN)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        root = ET.fromstring(TEXT["sitemap.xml"])
        self.assertEqual(root.tag, "{%s}urlset" % ns["s"])
        locs = [e.text for e in root.findall("s:url/s:loc", ns)]
        expected = [site.BASE + site.route(lang, section) for section in site.SECTIONS for lang in languages.SUPPORTED]
        self.assertCountEqual(locs, expected)
        # every entry's hreflang set is complete and reciprocal
        self.assertEqual(sitemap.check(sitemap.parse_urlset(TEXT["sitemap.xml"]), langs=list(languages.SUPPORTED)), [])
        self.assertEqual(TEXT["robots.txt"], geo.render_robots(conn))
        self.assertIn(f"Sitemap: {site.BASE}/sitemap.xml", TEXT["robots.txt"])
        self.assertFalse(any(re.search(r"/(privacy|terms)/$", loc) for loc in locs))
        self.assertEqual(TEXT["CNAME"].strip(), site.DOMAIN)
        self.assertIn(f"{site.BASE}/play/", TEXT["llms.txt"])

    def test_404_is_noindex(self):
        page = Page("404.html")
        self.assertEqual(len(page.find("meta", name="robots", content="noindex,follow")), 1)

    # 공통 문서의 기대 주소를 시험에 직접 적는다(함수에서 가져오지 않는다).
    # 한국어 → 한국어 문서, 그 밖의 언어와 404 → 영어 문서.
    SHARED_TERMS_KO = "https://ipe.rest/ko/legal/terms/"
    SHARED_PRIVACY_KO = "https://ipe.rest/ko/legal/privacy/"
    SHARED_TERMS_EN = "https://ipe.rest/en/legal/terms/"
    SHARED_PRIVACY_EN = "https://ipe.rest/en/legal/privacy/"

    def test_footer_links_go_to_shared_documents(self):
        # 12개 언어 모든 페이지(404 포함)의 바닥글이 공통 문서 두 주소로 간다.
        pages = [(lang, page_path(lang, section)) for lang in languages.SUPPORTED for section in site.SECTIONS]
        pages.append(("en", "404.html"))
        for lang, path in pages:
            with self.subTest(lang=lang, path=path):
                # 한국어 페이지만 한국어 문서, 그 밖의 언어와 404 는 영어 문서로 간다.
                ko = lang == "ko"
                terms_href = self.SHARED_TERMS_KO if ko else self.SHARED_TERMS_EN
                privacy_href = self.SHARED_PRIVACY_KO if ko else self.SHARED_PRIVACY_EN
                # 링크의 이름표(그 언어의 「약관」「처리방침」 문구)와 주소의 짝을 함께 확인한다.
                links = Page(path).find("a")
                self.assertIn({"href": terms_href, "text": site.COPY[lang]["terms"]}, _labeled_links(path))
                self.assertIn({"href": privacy_href, "text": site.COPY[lang]["privacy"]}, _labeled_links(path))
                # 공통 약관은 언어별 경로만 있다(https://ipe.rest/legal/ 는 404).
                self.assertNotIn("https://ipe.rest/legal/", TEXT[path])
                self.assertNotIn("https://ipe.rest/privacy/", TEXT[path])

    def test_no_internal_policy_links(self):
        # 사이트 안 어디에도 자체 /privacy/·/terms/ 주소가 남지 않는다.
        # 절대(https://bundlepop.ipe.rest/privacy/)·상대(../privacy/, privacy/, ./terms/) 모두 잡는다.
        # ipe.rest 공통 문서(/ko|en/legal/...)는 허용한다.
        forbidden = re.compile(r'(?:^|/)\.?\.?/?(?:privacy|terms)/$')
        for path, text in TEXT.items():
            hrefs = re.findall(r'(?:href|src|loc)="([^"]+)"', text)
            for url in hrefs:
                parsed = urlsplit(url)
                # ipe.rest 공통 문서는 이 사이트가 아니라 공통 자원이므로 통과.
                if parsed.netloc == "ipe.rest" and parsed.path.startswith("/legal/"):
                    continue
                if parsed.netloc == "ipe.rest":
                    continue
                with self.subTest(path=path, url=url):
                    self.assertIsNone(
                        forbidden.search(parsed.path) or forbidden.search(parsed.path + "/"),
                        f"{path}: 자체 정책 링크 {url}",
                    )
        # 남은 자체 호스트 절대 주소(경로가 /privacy/·/terms/)도 막는다.
        pattern = re.compile(r'bundlepop\.ipe\.rest(?:/[a-z]{2})?/(?:privacy|terms)/')
        for path, text in TEXT.items():
            with self.subTest(path=path):
                self.assertIsNone(pattern.search(text), path)

    def test_external_links_are_allowlisted(self):
        for path, text in TEXT.items():
            if not path.endswith((".html", ".txt", ".xml")):
                continue
            for attr in re.findall(r'(?:href|src|loc)="(https?://[^"]+)"', text):
                host = urlsplit(attr).netloc
                with self.subTest(path=path, url=attr):
                    self.assertIn(host, EXTERNAL_HOSTS)

    def test_no_python_files_in_site(self):
        for path in FILES:
            self.assertFalse(path.endswith(".py"), path)


class GeoCheckTests(unittest.TestCase):
    def test_built_site_passes_geocheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in FILES.items():
                out = Path(tmp) / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            r = subprocess.run([sys.executable, "-m", "ipe_web_kit.geocheck", tmp, "--config", str(ROOT / "geo.json")],
                               capture_output=True, text=True, env={"PYTHONPATH": str(ROOT / "vendor"), "PATH": "/usr/bin:/bin"})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stale_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in FILES.items():
                out = Path(tmp) / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            r = subprocess.run([sys.executable, str(ROOT / "scripts/build_site.py"), "--check", "--out", tmp],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stale_output_fails_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in FILES.items():
                out = Path(tmp) / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            # 오래된 산출물을 흉내 낸다 — 바이트 하나만 바꿔도 --check 는 실패해야 한다.
            (Path(tmp) / "sitemap.xml").write_bytes(b"stale")
            r = subprocess.run([sys.executable, str(ROOT / "scripts/build_site.py"), "--check", "--out", tmp],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class SafetyTests(unittest.TestCase):
    def test_out_refuses_dangerous_paths(self):
        for bad in (str(ROOT), str(Path.home()), "/"):
            with self.subTest(path=bad):
                with self.assertRaises(SystemExit):
                    site.safe_out_dir(bad)

    def test_out_refuses_outside_repo_and_tmp(self):
        with self.assertRaises(SystemExit):
            site.safe_out_dir("/opt/ipe-not-a-build-dir")

    def test_out_allows_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "site"
            self.assertEqual(site.safe_out_dir(str(target)), target.resolve())


class LayoutTests(unittest.TestCase):
    def test_layout_css(self):
        css = (ROOT / "assets/bundlepop.css").read_text(encoding="utf-8")
        rules = {sel.strip(): " ".join(body.split()) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)}
        self.assertIn("display: flex;", rules["body"])
        self.assertIn("flex-direction: column;", rules["body"])
        self.assertIn("min-height: 100dvh;", rules["body"])
        self.assertIn("flex: 1 0 auto;", rules["main"])
        self.assertIn("word-break: keep-all;", rules[":lang(ko) body"])
        self.assertIn("overflow-wrap: break-word;", rules["body"])

    def test_journal_entry_has_spacing(self):
        # build_site.py 가 쓰는 .entry·.deck 스타일이 없으면 제목과 문단이 간격 없이 붙는다.
        css = (ROOT / "assets/bundlepop.css").read_text(encoding="utf-8")
        rules = {sel.strip(): " ".join(body.split()) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)}
        for selector in (".entry", ".entry h2", ".entry .deck", ".entry p + p"):
            with self.subTest(selector=selector):
                self.assertIn(selector, rules, f"{selector} 스타일이 없습니다")
        self.assertIn("margin-block-end:", rules[".entry h2"])
        self.assertIn("margin-block-start:", rules[".entry p + p"])

    def test_gallery_and_features_have_layout(self):
        css = (ROOT / "assets/bundlepop.css").read_text(encoding="utf-8")
        rules = {sel.strip(): " ".join(body.split()) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)}
        for selector in (".shots", ".shot img", ".feature-list", ".feature-list li"):
            with self.subTest(selector=selector):
                self.assertIn(selector, rules, f"{selector} 스타일이 없습니다")
        self.assertIn("display: grid;", rules[".shots"])


if __name__ == "__main__":
    unittest.main()
