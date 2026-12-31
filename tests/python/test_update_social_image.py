import hashlib
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "update_social_image", ROOT / "scripts/update_social_image.py"
)
social = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(social)


class SocialImageTests(unittest.TestCase):
    def test_release_updates_the_demo_on_both_installer_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pages = [root / "index.html", root / "ru.html"]
            for page in pages:
                page.write_bytes((ROOT / "docs" / page.name).read_bytes())
            poster = root / "hero.png"
            poster.write_bytes(b"next poster")
            demo = root / "demo.gif"
            demo.write_bytes(b"next demo")
            story = root / "story.json"
            story.write_text('{"frames":[{"delay_ms":4321}]}')
            subprocess.run(
                [
                    sys.executable, social.__file__,
                    "--html", pages[0], "--html", pages[1],
                    "--image", poster, "--poster", poster, "--demo", demo, "--story", story,
                    "--url", "https://anton-vinogradov.github.io/meshtastic-adv/img/hero.png",
                ],
                check=True,
                capture_output=True,
            )
            for page in pages:
                html = page.read_text()
                self.assertIn('data-duration-ms="4321"', html)
                self.assertIn(f'demo.gif?sha256={hashlib.sha256(b"next demo").hexdigest()}', html)
                self.assertEqual(html.count(f'hero.png?sha256={hashlib.sha256(b"next poster").hexdigest()}'), 4)

    def test_exact_two_social_urls_are_bound_to_content_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "hero.png"
            image.write_bytes(b"poster")
            html = root / "index.html"
            url = "https://example.invalid/img/hero.png"
            html.write_text(
                f'<meta property="og:image" content="{url}?old=1" />\n'
                f'<meta name="twitter:image" content="{url}" />\n',
                encoding="utf-8",
            )
            digest = social.update(html, image, url)
            self.assertEqual(digest, hashlib.sha256(b"poster").hexdigest())
            self.assertEqual(html.read_text().count(f"{url}?sha256={digest}"), 2)

    def test_ambiguous_or_insecure_metadata_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "hero.png"
            image.write_bytes(b"poster")
            html = root / "index.html"
            html.write_text('<meta property="og:image" content="http://bad.invalid/x" />\n')
            with self.assertRaisesRegex(RuntimeError, "HTTPS|exact matching"):
                social.update(html, image, "http://bad.invalid/x")

    def test_inline_demo_and_poster_urls_are_bound_to_exact_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            demo = root / "demo.gif"
            poster = root / "hero.png"
            demo.write_bytes(b"demo")
            poster.write_bytes(b"poster")
            html = root / "index.html"
            html.write_text(
                '<img src="./img/hero.png?old=1" '
                'data-animation="./img/demo.gif" '
                'data-poster="./img/hero.png" data-duration-ms="1">',
                encoding="utf-8",
            )
            demo_digest, poster_digest = social.bind_inline_demo(html, demo, poster, 1234)
            updated = html.read_text()
            self.assertEqual(demo_digest, hashlib.sha256(b"demo").hexdigest())
            self.assertEqual(poster_digest, hashlib.sha256(b"poster").hexdigest())
            self.assertEqual(updated.count(f"hero.png?sha256={poster_digest}"), 2)
            self.assertEqual(updated.count(f"demo.gif?sha256={demo_digest}"), 1)
            self.assertIn('data-duration-ms="1234"', updated)

    def test_missing_inline_binding_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            demo = root / "demo.gif"
            poster = root / "hero.png"
            demo.write_bytes(b"demo")
            poster.write_bytes(b"poster")
            html = root / "index.html"
            html.write_text('<img src="./img/hero.png" data-duration-ms="1">', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "exactly one"):
                social.bind_inline_demo(html, demo, poster)

    def test_readme_demo_url_is_bound_to_exact_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            demo = root / "demo.gif"
            demo.write_bytes(b"demo")
            readme = root / "README.md"
            readme.write_text('<img src="docs/img/demo.gif?old=1">', encoding="utf-8")
            digest = social.bind_readme_demo(readme, demo)
            self.assertEqual(digest, hashlib.sha256(b"demo").hexdigest())
            self.assertIn(f"docs/img/demo.gif?sha256={digest}", readme.read_text())

    def test_site_code_urls_are_bound_to_exact_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "site.js"
            stylesheet = root / "site.css"
            installer = root / "installer.js"
            web_tools = root / "install-button.js"
            script.write_bytes(b"script")
            stylesheet.write_bytes(b"style")
            installer.write_bytes(b"installer")
            web_tools.write_bytes(b"web-tools")
            html = root / "index.html"
            html.write_text(
                '<link rel="stylesheet" href="./site.css?old=1">'
                '<script type="module" src="./vendor/esp-web-tools/install-button.js"></script>'
                '<script defer src="./installer.js"></script>'
                '<script defer src="./site.js"></script>',
                encoding="utf-8",
            )
            digests = social.bind_site_code(
                html, script, stylesheet, installer, web_tools
            )
            updated = html.read_text()
            self.assertIn(f"site.js?sha256={digests['script']}", updated)
            self.assertIn(f"site.css?sha256={digests['stylesheet']}", updated)
            self.assertIn(f"installer.js?sha256={digests['installer']}", updated)
            self.assertIn(
                f"install-button.js?sha256={digests['web_tools']}", updated
            )
