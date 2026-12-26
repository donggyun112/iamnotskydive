"""The browser is 1376x890. The model sees it at 1024x660, or at full size after inspect."""
import base64, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'code'))
from isolated_browser import worker_browser
from mouse import xy
from playwright.async_api import async_playwright
from temporal import decode
from watch import SCREEN, VIEW, Session


class ScreenSize(unittest.IsolatedAsyncioTestCase):
    def test_pixels_of_either_image_reach_the_same_point(self):
        self.assertEqual((VIEW, SCREEN), ((1024, 660), (1376, 890)))
        for size in (VIEW, SCREEN):
            act = dict(action='move', x=size[0] // 2, y=size[1] // 2, image_size=list(size))
            self.assertEqual(xy(act, ('x', 'y'), SCREEN), (688, 445))

    def test_viewer_draws_the_pointer_in_browser_pixels(self):
        import trail
        w, h = SCREEN
        self.assertIn(f'<canvas id="ink" width="{w}" height="{h}">', trail.page())
        self.assertIn(f'aspect-ratio:{w}/{h};', trail.page())

    def test_only_the_reduced_image_is_compressed_harder(self):
        import cv2, numpy as np
        from watch import pointer_image
        noise = np.random.default_rng(1).integers(0, 255, (*SCREEN[::-1], 3), np.uint8)
        jpg = cv2.imencode('.jpg', noise, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
        for size, quality in ((VIEW, 60), (SCREEN, 95)):
            image = cv2.imdecode(np.frombuffer(sent := pointer_image(jpg, (5, 5), size), np.uint8), 1)
            same = len(cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, quality])[1])
            self.assertAlmostEqual(len(sent) / same, 1, delta=.1)

    @patch.dict(os.environ, SKYDIVE_ACCUMULATE_IMAGES='paired')  # the default of launch.py
    async def test_images_sent_to_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            async with async_playwright() as pw:
                browser = await worker_browser(pw)
                page = await browser.new_page(viewport=dict(zip(('width', 'height'), SCREEN)))
                await page.set_content('<body style="margin:0;background:linear-gradient(red,blue)">')
                s = Session(page, Path(tmp), 'test', None)
                self.addCleanup(s.logfile.close)
                s.skydive_input = True
                pic = base64.b64encode(await page.screenshot(type='jpeg')).decode()
                full = await s.capture_detail()
                await browser.close()
            for step, extra, size in ((1, {}, VIEW), (2, dict(full_jpg=full), SCREEN)):
                frame = SimpleNamespace(n=step, at=s.started, pic=pic, native_cursor=(688, 445), **extra)
                state = dict(latest=dict(cursor=[500, 500]), history=[])
                s.snapshot(step, state, frame)
                self.assertEqual(decode((Path(tmp) / f'frame-{step}.jpg').read_bytes()).shape[1::-1], size)
                self.assertEqual(tuple(state['latest']['screen']), size)
                self.assertEqual(tuple(state['latest']['cursor']), (size[0] // 2, size[1] // 2))


if __name__ == '__main__':
    unittest.main()
