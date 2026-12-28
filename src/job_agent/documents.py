from hashlib import sha256
from pathlib import Path

from job_agent.profile import Document


MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


def load_document(document: Document, root: Path) -> tuple[str, bytes]:
    """Return verified bytes from the explicitly approved root."""
    root = root.resolve(strict=True)
    path = (root / document.relative_path).resolve(strict=True)
    if not root.is_dir() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Document is outside the approved root or is not a file")
    if path.suffix.lower() != ".pdf":
        raise ValueError("The local fixture accepts PDF documents only")
    if document.sha256 is None:
        raise ValueError("Document must have an approved SHA-256 hash")
    with path.open("rb") as stream:
        content = stream.read(MAX_DOCUMENT_BYTES + 1)
    if not content.startswith(b"%PDF-") or len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError("Document is not a supported PDF or exceeds the size limit")
    if sha256(content).hexdigest() != document.sha256:
        raise ValueError("Document content does not match the approved hash")
    return path.name, content
