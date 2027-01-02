"""Regression tests for link extraction from actual anchor elements (issue #32)."""
import contextlib
import io
import json
import pathlib
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import docs_fetch as df


class HtmlLinksTest(unittest.TestCase):
    def test_links_inside_attributes_comments_and_scripts_are_not_anchors(self):
        html = ('<button data-code="<a href={post.url}>Read</a>">Copy</button>'
                '<!-- <a href="/docs/comment">Comment</a> -->'
                '<script>const text = "<a href=/docs/script>";</script>'
                '<a data-href="/docs/not-a-link">No href</a>'
                '<a href="/docs/real">Real</a>')
        self.assertEqual(df._html_links(html, 'https://example.com/docs/'),
                         ['https://example.com/docs/real'])

    def test_real_links_and_first_base_href(self):
        html = ('<base href="/docs/"><base href="/ignored/">'
                '<A HREF="one">One</A><a href=\'two\'>Two</a>'
                '<a href=three>Three</a><a href=one#section>Duplicate</a>'
                '<a href="#top">Top</a><a href="mailto:test@example.com">Mail</a>')
        self.assertEqual(df._html_links(html, 'https://example.com/start/'),
                         ['https://example.com/docs/' + name for name in ('one', 'two', 'three')])

    def test_entity_decoded_once(self):
        self.assertEqual(df._html_links('<a href="/docs?q=one&amp;amp;b=two">Go</a>',
                                        'https://example.com/'),
                         ['https://example.com/docs?q=one&amp;b=two'])

    def test_crawl_ignores_nonexistent_sample_links(self):
        class Handler(BaseHTTPRequestHandler):
            hits = []

            def log_message(self, *_):
                pass

            def do_GET(self):
                self.hits.append(self.path)
                pages = {
                    '/guide/': ('<main><h1>Guide</h1><p>Text.</p>'
                                '<button data-code="<a href={post.url}>Read</a>">Copy</button>'
                                '<!-- <a href="/guide/comment">Skip</a> -->'
                                '<a href=real>Real</a></main>'),
                    '/guide/real': '<main><h1>Real</h1><p>Real page.</p></main>',
                }
                body = pages.get(self.path)
                self.send_response(200 if body else 404)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                if body:
                    self.wfile.write(body.encode('utf-8'))

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as dest:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                base = 'http://127.0.0.1:%d' % server.server_address[1]
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = df.main(['--url', base + '/guide/', '--out', dest, '--depth', '1',
                                  '--retries', '0', '--timeout', '5'])
                self.assertEqual(rc, 0, out.getvalue())
                index = json.loads((pathlib.Path(dest) / 'index.json').read_text(encoding='utf-8'))
                self.assertEqual({item['url'] for item in index},
                                 {base + '/guide/', base + '/guide/real'})
                self.assertTrue(all(item['status'] == 'ok' for item in index))
                self.assertFalse(any('post.url' in path or '/guide/comment' in path for path in Handler.hits))
            finally:
                server.shutdown()
                worker.join()
