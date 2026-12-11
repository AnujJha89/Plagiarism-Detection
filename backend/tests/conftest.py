import io
import uuid
import pytest
from docx import Document

from app.config import settings

settings.POSTGRES_DB = "test_lemma"
settings.CELERY_ALWAYS_EAGER = True
settings.ENABLE_ONLINE_RETRIEVAL = False
settings.RATE_LIMIT_DEFAULT_PER_MIN = 1000
settings.RATE_LIMIT_AI_PER_MIN = 1000
settings.RATE_LIMIT_UPLOAD_PER_MIN = 1000

from fastapi.testclient import TestClient
from app.main import app
from app.services.database import DatabaseService
from app.services.security import create_access_token, hash_password, rate_limiter


@pytest.fixture(scope="session", autouse=True)
def clean_test_db_and_index():
    """Ensures test database tables and FAISS index are initialized and cleaned up."""
    try:
        DatabaseService.initialize_db()
        DatabaseService.clear_all_tables()
    except Exception as e:
        pytest.skip(f"Database initialization failed: {e}")

    yield

    try:
        DatabaseService.clear_all_tables()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def reset_rate_limits():
    rate_limiter.reset()


@pytest.fixture(scope="module")
def client():
    """Provides a FastAPI TestClient."""
    with TestClient(app) as c:
        yield c


def _create_user_headers(email: str, name: str, role: str = "user") -> dict:
    DatabaseService.initialize_db()
    existing = DatabaseService.get_user_by_email(email)
    if not existing:
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        user = DatabaseService.create_user(
            user_id=user_id,
            email=email,
            name=name,
            password_hash=hash_password("StrongTestPass123!"),
            role=role,
        )
    else:
        user = existing
    token = create_access_token(user["id"], user["email"], user["role"])
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def auth_headers():
    return _create_user_headers("researcher@test.local", "Test Researcher", role="user")


@pytest.fixture(scope="module")
def other_user_headers():
    return _create_user_headers("other@test.local", "Other Researcher", role="user")


@pytest.fixture(scope="module")
def admin_headers():
    return _create_user_headers("admin@test.local", "Test Admin", role="admin")


@pytest.fixture
def sample_text():
    return (
        "This is the first sentence. It has some text. "
        "Here is the second sentence, which is longer and contains more details! "
        "And this is the third sentence: does it work correctly?"
    )


@pytest.fixture
def create_docx_bytes():
    def _create(paragraphs: list[str]) -> bytes:
        doc = Document()
        for p in paragraphs:
            doc.add_paragraph(p)

        doc_io = io.BytesIO()
        doc.save(doc_io)
        return doc_io.getvalue()

    return _create
