import io
import zipfile
from pathlib import Path
from pypdf import PdfReader
from docx import Document
from app.config import settings
from app.services.security import sanitize_filename


class ExtractionError(Exception):
    """Base exception for document extraction errors."""
    pass


class UnsupportedFileTypeError(ExtractionError):
    """Raised when file extension or content signature is not supported."""
    pass


class FileSizeExceededError(ExtractionError):
    """Raised when file size exceeds the allowed limit."""
    pass


class DocumentExtractorService:
    @staticmethod
    def validate_file(filename: str, file_size_bytes: int) -> str:
        """Validates filename safety, extension, and size constraints. Returns sanitized filename."""
        safe_name = sanitize_filename(filename)

        max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024
        if file_size_bytes > max_bytes:
            raise FileSizeExceededError(
                f"File size exceeds the maximum limit of {settings.MAX_FILE_SIZE_MB}MB."
            )
        if file_size_bytes == 0:
            raise ExtractionError("Uploaded file is empty.")

        ext = Path(safe_name).suffix.lower().lstrip(".")
        if ext not in settings.ALLOWED_EXTENSIONS:
            raise UnsupportedFileTypeError(
                f"File type '.{ext}' is not supported. Allowed formats: {', '.join(sorted(settings.ALLOWED_EXTENSIONS))}"
            )
        return safe_name

    @staticmethod
    def verify_magic_bytes(ext: str, content: bytes) -> None:
        """Verifies actual file header magic bytes and guards against zip bombs or binary masquerading."""
        if ext == "pdf":
            if not content.lstrip().startswith(b"%PDF-"):
                raise UnsupportedFileTypeError("File content does not match PDF signature (%PDF-).")
        elif ext == "docx":
            if not content.startswith(b"PK\x03\x04"):
                raise UnsupportedFileTypeError("File content does not match DOCX/ZIP signature.")
            # Guard against zip bombs
            max_uncompressed = settings.MAX_DOCX_UNCOMPRESSED_MB * 1024 * 1024
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as zf:
                    total_size = sum(info.file_size for info in zf.infolist())
                    if total_size > max_uncompressed:
                        raise FileSizeExceededError(
                            f"DOCX uncompressed content exceeds {settings.MAX_DOCX_UNCOMPRESSED_MB}MB limit."
                        )
                    if "word/document.xml" not in zf.namelist():
                        raise UnsupportedFileTypeError("Invalid DOCX archive: missing word/document.xml.")
            except (FileSizeExceededError, UnsupportedFileTypeError):
                raise
            except zipfile.BadZipFile as e:
                raise ExtractionError("Corrupted or invalid DOCX archive.") from e
        elif ext == "txt":
            if b"\x00" in content:
                raise UnsupportedFileTypeError("Binary content is not allowed in .txt uploads.")

    @classmethod
    def extract_text(cls, filename: str, content: bytes) -> str:
        """
        Extracts raw text from document content bytes after strict validation.
        Supports: PDF, DOCX, and TXT.
        """
        safe_name = cls.validate_file(filename, len(content))
        ext = Path(safe_name).suffix.lower().lstrip(".")
        cls.verify_magic_bytes(ext, content)

        try:
            if ext == "txt":
                return cls._extract_txt(content)
            elif ext == "docx":
                return cls._extract_docx(content)
            elif ext == "pdf":
                return cls._extract_pdf(content)
            else:
                raise UnsupportedFileTypeError(f"Unsupported file extension: {ext}")
        except ExtractionError:
            raise
        except Exception as e:
            raise ExtractionError(f"Failed to extract text from {safe_name}: {str(e)}") from e

    @staticmethod
    def _extract_txt(content: bytes) -> str:
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError:
            try:
                return content.decode("latin-1")
            except UnicodeDecodeError as e:
                raise ExtractionError("Failed to decode TXT file with UTF-8 or Latin-1 encoding.") from e

    @staticmethod
    def _extract_docx(content: bytes) -> str:
        try:
            doc_file = io.BytesIO(content)
            doc = Document(doc_file)
            paragraphs = []
            for paragraph in doc.paragraphs:
                if paragraph.text.strip():
                    paragraphs.append(paragraph.text)

            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        for paragraph in cell.paragraphs:
                            if paragraph.text.strip():
                                paragraphs.append(paragraph.text)

            return "\n".join(paragraphs)
        except Exception as e:
            raise ExtractionError(f"Corrupted or invalid DOCX document: {str(e)}") from e

    @staticmethod
    def _extract_pdf(content: bytes) -> str:
        try:
            pdf_file = io.BytesIO(content)
            reader = PdfReader(pdf_file)

            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception as e:
                    raise ExtractionError("Encrypted or password-protected PDF files are not supported.") from e

            text_pages = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    text_pages.append(page_text)

            if not text_pages:
                raise ExtractionError("No extractable text found in PDF (scanned/image-only PDFs are not supported).")

            return "\n\n".join(text_pages)
        except ExtractionError:
            raise
        except Exception as e:
            raise ExtractionError(f"Invalid PDF document: {str(e)}") from e
