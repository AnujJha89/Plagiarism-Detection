import pytest
from unittest.mock import MagicMock, patch
from app.config import settings
from app.services.extractor import (
    DocumentExtractorService,
    FileSizeExceededError,
    UnsupportedFileTypeError,
    ExtractionError,
)


def test_extract_txt_utf8():
    content = "Hello world! This is a test.".encode("utf-8")
    result = DocumentExtractorService.extract_text("test.txt", content)
    assert result == "Hello world! This is a test."


def test_extract_txt_latin1():
    content = "Héllô wôrld!".encode("latin-1")
    result = DocumentExtractorService.extract_text("test.txt", content)
    assert "Héllô wôrld!" in result


def test_extract_docx(create_docx_bytes):
    paragraphs = ["First paragraph of docx.", "Second paragraph of docx."]
    content = create_docx_bytes(paragraphs)
    result = DocumentExtractorService.extract_text("test.docx", content)
    assert "First paragraph of docx." in result
    assert "Second paragraph of docx." in result


@patch("app.services.extractor.PdfReader")
def test_extract_pdf_success(mock_pdf_reader_class):
    mock_reader = MagicMock()
    mock_reader.is_encrypted = False

    mock_page1 = MagicMock()
    mock_page1.extract_text.return_value = "Text on page 1."

    mock_page2 = MagicMock()
    mock_page2.extract_text.return_value = "Text on page 2."

    mock_reader.pages = [mock_page1, mock_page2]
    mock_pdf_reader_class.return_value = mock_reader

    result = DocumentExtractorService.extract_text("test.pdf", b"%PDF-1.4 mock_pdf_bytes")
    assert "Text on page 1." in result
    assert "Text on page 2." in result
    mock_pdf_reader_class.assert_called_once()


@patch("app.services.extractor.PdfReader")
def test_extract_pdf_encrypted_fails(mock_pdf_reader_class):
    mock_reader = MagicMock()
    mock_reader.is_encrypted = True
    mock_reader.decrypt.side_effect = Exception("Decryption failed")
    mock_pdf_reader_class.return_value = mock_reader

    with pytest.raises(ExtractionError, match="Encrypted or password-protected"):
        DocumentExtractorService.extract_text("test.pdf", b"%PDF-1.4 mock_pdf_bytes")


def test_reject_disguised_pdf_magic_bytes():
    with pytest.raises(UnsupportedFileTypeError, match="PDF signature"):
        DocumentExtractorService.extract_text("evil.pdf", b"\x89PNG\r\n\x1a\nnot_a_pdf")


def test_reject_disguised_docx_magic_bytes():
    with pytest.raises(UnsupportedFileTypeError, match="DOCX/ZIP signature"):
        DocumentExtractorService.extract_text("evil.docx", b"plain text masquerading as docx")


def test_reject_binary_in_txt():
    with pytest.raises(UnsupportedFileTypeError, match="Binary content"):
        DocumentExtractorService.extract_text("evil.txt", b"hello\x00world")


def test_file_size_exceeded():
    old_size = settings.MAX_FILE_SIZE_MB
    settings.MAX_FILE_SIZE_MB = 0
    try:
        with pytest.raises(FileSizeExceededError):
            DocumentExtractorService.extract_text("test.txt", b"x")
    finally:
        settings.MAX_FILE_SIZE_MB = old_size


def test_unsupported_file_type():
    with pytest.raises(UnsupportedFileTypeError):
        DocumentExtractorService.extract_text("test.png", b"image data")
