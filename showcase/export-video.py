"""Convert the browser recording to a silent H.264 MP4 suitable for sharing."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / '.render-deps'))
import imageio_ffmpeg

encoder = imageio_ffmpeg.get_ffmpeg_exe()
subprocess.run([encoder, '-hide_banner', '-y', '-ss', '1.5',
                '-i', str(root / 'exports/showcase-recording.webm'),
                '-an', '-c:v', 'libx264', '-preset', 'medium', '-crf', '19',
                '-pix_fmt', 'yuv420p', '-r', '30', '-movflags', '+faststart',
                str(root / 'exports/enomt-showcase.mp4')], check=True)
output = root / 'exports/enomt-showcase.mp4'
subprocess.run([encoder, '-v', 'error', '-i', str(output), '-f', 'null', '-'], check=True)
reader = imageio_ffmpeg.read_frames(str(output))
metadata = next(reader)
reader.close()
assert tuple(metadata['size']) == (1600, 900)
assert metadata['fps'] == 30
assert 30 < metadata['duration'] < 100
(root / 'exports/video.json').write_text(json.dumps({
    'passed': True, 'fully_decoded_without_errors': True, 'metadata': metadata,
    'bytes': output.stat().st_size, 'sha256': hashlib.sha256(output.read_bytes()).hexdigest()
}, indent=2) + '\n')
