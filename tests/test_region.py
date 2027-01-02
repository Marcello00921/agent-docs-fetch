"""Choose page content using real HTML elements, not markup in code samples."""
import unittest

import docs_fetch as df


class RegionTests(unittest.TestCase):
    def test_copy_button_does_not_hide_guide(self):
        url = "https://example.org/guide/"
        raw = ('<main><h1>Guide</h1><p>The real text.</p>'
               '<button data-code="<article><slot /></article>">Copy</button></main>')
        result = df._from_html(url, df.Resp(url, 200, {}, raw.encode()), "html")
        self.assertEqual(result["title"], "Guide")
        self.assertIn("The real text.", result["text"])

    def test_one_article_excludes_surrounding_menu(self):
        article = '<ARTICLE class="post">Résumé\n<p>Content</p></ARTICLE>'
        for extra in ('<!-- <article> -->', '<script>let sample = "<article>"</script>',
                      '<button data-code="<article>">Copy</button>', ''):
            with self.subTest(extra=extra):
                raw = '<main>Menu\r\n' + extra + article + 'More</main>'
                self.assertEqual(df._region(raw), article)

    def test_multiple_articles_keep_the_main_heading(self):
        main = "<main>Index<article>One</article><article>Two</article></main>"
        self.assertEqual(df._region("<body>Menu" + main + "Footer</body>"), main)

    def test_body_and_raw_fallbacks(self):
        body = '<body><button data-code="<main>example</main>">Copy</button>Text</body>'
        self.assertEqual(df._region("<html>" + body + "</html>"), body)
        self.assertEqual(df._region("<main>Guide<article/></main>"), "<main>Guide<article/></main>")
        self.assertEqual(df._region("Before <article>unfinished"), "Before <article>unfinished")
