import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from telegram_upload.exceptions import ThumbVideoError
from telegram_upload.media.processing import call_ffmpeg, get_file_thumb, get_video_size, get_video_thumb


class TestcallFfmpeg(unittest.TestCase):
    @patch('telegram_upload.media.processing.subprocess.Popen', side_effect=FileNotFoundError)
    def test_ffmpeg(self, m):
        with self.assertRaises(ThumbVideoError):
            call_ffmpeg([])


class TestGetVideoSize(unittest.TestCase):
    @patch('telegram_upload.media.processing.call_ffmpeg')
    def test_size(self, m):
        m.return_value.communicate.return_value = (b'', b': Video: 1920x1080')
        self.assertEqual(get_video_size('foo'), [1920, 1080])

    @patch('telegram_upload.media.processing.call_ffmpeg')
    def test_invalid_output(self, m):
        m.return_value.communicate.return_value = (b'', b'foo')
        self.assertIsNone(get_video_size('foo'))


class TestGetVideoThumb(unittest.TestCase):
    @patch('telegram_upload.media.processing.video_metadata')
    @patch('telegram_upload.media.processing.get_video_size', return_value=[1920, 1080])
    @patch('telegram_upload.media.processing.call_ffmpeg')
    def test_video_thumb(self, ffmpeg, _, metadata):
        metadata.return_value.has.return_value = False
        with TemporaryDirectory() as directory:
            for oversized in (False, True):
                with self.subTest(oversized=oversized):
                    output = Path(directory) / f'preview-{oversized}.jpg'
                    ffmpeg.reset_mock()

                    def encode(args):
                        self.assertFalse(output.exists())
                        size = 21_000 if oversized and 'scale=320:-1:flags=lanczos' in args else 9_000
                        output.write_bytes(b'x' * size)
                        return Mock(returncode=0)

                    ffmpeg.side_effect = encode
                    self.assertEqual(get_video_thumb('foo', str(output)), str(output))
                    commands = [call.args[0] for call in ffmpeg.call_args_list]
                    expected = [('scale=320:-1:flags=lanczos', '3')]
                    if oversized:
                        expected.append(('scale=200:-1:flags=lanczos', '5'))
                    self.assertEqual([(args[args.index('-filter:v') + 1], args[args.index('-q:v') + 1])
                                      for args in commands], expected)
                    self.assertEqual(output.stat().st_size, 9_000)

    @patch('telegram_upload.media.processing.video_metadata')
    def test_no_ratio(self, m):
        with self.assertRaises(ThumbVideoError):
            get_video_thumb('foo')


class TestAudioThumb(unittest.TestCase):
    @patch('telegram_upload.media.processing.call_ffmpeg')
    def test_only_embedded_artwork_is_used(self, ffmpeg):
        def extract(args):
            self.assertEqual(args[:6], ['-i', 'covered.mp3', '-map', '0:v:0', '-map', '-0:V?'])
            output = Path(args[-1])
            output.write_bytes(b'cover')
            self.addCleanup(output.unlink, missing_ok=True)
            return Mock(returncode=0)

        ffmpeg.side_effect = extract
        thumbnail = get_file_thumb('covered.mp3')
        self.assertIsNotNone(thumbnail)
        self.assertEqual(Path(thumbnail).read_bytes(), b'cover')
        ffmpeg.assert_called_once()

        ffmpeg.side_effect = None
        ffmpeg.return_value = Mock(returncode=1)
        self.assertIsNone(get_file_thumb('no-cover.mp3'))
        self.assertEqual(ffmpeg.call_count, 2)
