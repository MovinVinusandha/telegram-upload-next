import mimetypes
import os
import platform
import re
import subprocess
import tempfile

from hachoir.metadata import extractMetadata
from hachoir.parser import createParser
from hachoir.core import config as hachoir_config

from telegram_upload.exceptions import ThumbVideoError


hachoir_config.quiet = True


def get_file_mime(file):
    return (mimetypes.guess_type(file)[0] or '').split('/')[0]


def video_metadata(file):
    return extractMetadata(createParser(file))


def call_ffmpeg(args):
    try:
        return subprocess.Popen([get_ffmpeg_command()] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise ThumbVideoError('FFmpeg is not available. Thumbnail generation is unavailable.')


def get_ffmpeg_command():
    return os.environ.get('FFMPEG_COMMAND',
                          'ffmpeg.exe' if platform.system() == 'Windows' else 'ffmpeg')


def get_video_size(file):
    p = call_ffmpeg([
        '-i', file,
    ])
    stdout, stderr = p.communicate()
    video_lines = re.findall(': Video: ([^\n]+)', stderr.decode('utf-8', errors='ignore'))
    if not video_lines:
        return
    matchs = re.findall(r"(\d{2,6})x(\d{2,6})", video_lines[0])
    if matchs:
        return [int(x) for x in matchs[0]]


def get_video_thumb(file, output=None, size=320):
    metadata = video_metadata(file)
    if metadata is None:
        return
    duration = metadata.get('duration').seconds if metadata.has('duration') else 0
    ratio = get_video_size(file)
    if ratio is None:
        raise ThumbVideoError('Video ratio is not available.')
    scale = '{edge}:-1' if ratio[0] > ratio[1] else '-1:{edge}'
    return _render_thumbnail(['-ss', str(int(duration / 2)), '-i', file], scale, size, output)


def get_audio_thumb(file):
    # FFmpeg exposes embedded cover art as a video stream. Exclude ordinary video streams.
    return _render_thumbnail(['-i', file, '-map', '0:v:0', '-map', '-0:V?'],
                             '{edge}:{edge}:force_original_aspect_ratio=decrease')


def get_file_thumb(file):
    mime = get_file_mime(file)
    if mime == 'video':
        return get_video_thumb(file)
    if mime == 'audio':
        return get_audio_thumb(file)


def _render_thumbnail(args, scale, size=320, output=None):
    output = output or tempfile.NamedTemporaryFile(suffix='.jpg').name
    fallback_size = min(size, 200)
    for edge, quality in ((size, '3'), (fallback_size, '5')):
        p = call_ffmpeg([
            *args,
            '-filter:v', f'scale={scale.format(edge=edge)}:flags=lanczos',
            '-q:v', quality,
            '-vframes:v', '1',
            output,
        ])
        p.communicate()
        if p.returncode or not os.path.isfile(output):
            return
        # Telethon reports reliable thumbnails below 20 kB.
        if edge == fallback_size or os.path.getsize(output) < 20_000:
            return output
        os.unlink(output)
