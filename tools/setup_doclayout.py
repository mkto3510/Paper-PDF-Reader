"""Install the pinned official model for local development."""

from hashlib import sha256
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paper_reader.doclayout import MODEL_FILES, REVISION, model_directory


def main():
    directory = model_directory()
    directory.mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/PaddlePaddle/PP-DocLayout-S/resolve/{REVISION}/"
    for name, digest in MODEL_FILES.items():
        file = directory / name
        if file.is_file() and sha256(file.read_bytes()).hexdigest() == digest:
            continue
        with urlopen(base + name, timeout=30) as response:
            payload = response.read()
        if sha256(payload).hexdigest() != digest:
            raise ValueError(f"Unexpected SHA-256 for {name}")
        with NamedTemporaryFile(dir=directory, delete=False) as temporary:
            staged = Path(temporary.name)
            try:
                temporary.write(payload)
                temporary.close()
                staged.replace(file)
            finally:
                staged.unlink(missing_ok=True)
    print(directory)


if __name__ == "__main__":
    main()
