"""Isolated PDF parser. Only bounded plain text leaves this process."""

import io
import resource
import sys


def main():
    resource.setrlimit(resource.RLIMIT_CPU, (8, 9))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read(5_000_001)))
    if reader.is_encrypted:
        return 2
    remaining = 500_000
    for page in reader.pages[:100]:
        text = (page.extract_text() or "")[:remaining]
        sys.stdout.buffer.write(text.encode("utf-8", "replace") + b"\n\f\n")
        remaining -= len(text)
        if not remaining:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
