"""Unit tests for demand requisition attachment uploads (PDF + pasted images)."""
import io
from unittest.mock import AsyncMock, patch

import pytest
from starlette.datastructures import Headers, UploadFile

from app.requisitions.routes import _save_demand_attachments


def _make_upload(filename: str, content: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


@pytest.mark.anyio
async def test_save_demand_attachment_pdf_and_pasted_png():
    pdf_file = _make_upload("demand_req_1453.pdf", b"%PDF-1.4 sample content", "application/pdf")
    png_file = _make_upload("pasted-demand-2026.png", b"\x89PNG\r\n\x1a\nfake", "image/png")

    with patch(
        "app.storage.upload_file",
        new=AsyncMock(side_effect=lambda bucket, path, data, ct: f"/uploads/{path}"),
    ):
        saved_single = await _save_demand_attachments("req-001", [pdf_file], max_files=1)
        assert len(saved_single) == 1
        assert saved_single[0]["filename"] == "demand_req_1453.pdf"
        assert saved_single[0]["content_type"] == "application/pdf"
        assert saved_single[0]["visibility"] == "internal"
        assert saved_single[0]["source"] == "upload"
        assert saved_single[0]["url"].startswith("/uploads/demand_requisitions/req-001/")

        saved_pasted = await _save_demand_attachments("req-002", [png_file], max_files=1)
        assert len(saved_pasted) == 1
        assert saved_pasted[0]["source"] == "paste"
        assert saved_pasted[0]["content_type"] == "image/png"
        assert saved_pasted[0]["visibility"] == "internal"


@pytest.mark.anyio
async def test_save_demand_attachment_rejects_disallowed_types_and_supports_multi_scope():
    exe_file = _make_upload("malware.exe", b"MZ\x90\x00", "application/x-msdownload")
    img1 = _make_upload("page1.jpg", b"\xff\xd8\xff\xe0jpg1", "image/jpeg")
    img2 = _make_upload("page2.webp", b"RIFFwebp2", "image/webp")

    with patch(
        "app.storage.upload_file",
        new=AsyncMock(side_effect=lambda bucket, path, data, ct: f"/uploads/{path}"),
    ):
        # Unsupported binary rejected; valid multi-file scope works when max_files > 1
        saved = await _save_demand_attachments("req-003", [exe_file, img1, img2], max_files=5)
        assert len(saved) == 2
        assert [a["filename"] for a in saved] == ["page1.jpg", "page2.webp"]
        assert all(a["visibility"] == "internal" for a in saved)
