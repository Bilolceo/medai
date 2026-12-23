"""The "Rasm yuborganlar" screen: patients who sent photos, and the photos --
and "To'lov cheklari", the same for the payment receipts alone.

Grouped by patient rather than listed photo by photo, because that is how
they are handled: somebody opens a patient, looks at everything they sent,
and marks them seen. A patient with anything unseen sorts to the top.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.api.admin.conversations import patient_media_out
from app.api.admin.deps import require_patient_access, verify_csrf_header
from app.api.admin.schemas import AttachmentOut
from app.core.db import get_db_session
from app.core.tenant_context import get_current_tenant
from app.models.operator import Operator
from app.models.patient_media import MediaKind, PatientMedia, PatientMediaStatus
from app.models.tenant import Tenant
from app.models.user import User
from app.services import doctor_telegram, patient_media, payments

router = APIRouter(prefix="/api/admin/media", tags=["Admin — Patient photos"])


class MediaItemOut(BaseModel):
    id: uuid.UUID
    status: str
    created_at: datetime
    available: bool
    size_bytes: int | None
    # A receipt's: who confirmed or refused the payment.
    settled_by: str | None = None


class ReceiptVisitOut(BaseModel):
    id: uuid.UUID
    scheduled_at: datetime
    patient_name: str | None
    awaits_payment: bool


class MediaPatientOut(BaseModel):
    user_id: uuid.UUID
    conversation_id: uuid.UUID | None
    name: str | None
    username: str | None
    phone: str | None
    total: int
    unseen: int
    last_at: datetime
    items: list[MediaItemOut]
    # "To'lov cheklari" only: the booking the receipt is for, if there is one.
    visit: ReceiptVisitOut | None = None


class StatusUpdate(BaseModel):
    status: PatientMediaStatus


async def _visits(
    session: AsyncSession, tenant: Tenant | None, receipts: dict[uuid.UUID, datetime]
) -> dict[uuid.UUID, ReceiptVisitOut]:
    """The booking each patient's last receipt is for."""
    visits = await doctor_telegram.receipt_visits(session, tenant, receipts)
    return {
        user_id: ReceiptVisitOut(
            id=visit.id,
            scheduled_at=visit.scheduled_at,
            patient_name=visit.patient_name,
            awaits_payment=payments.awaits_payment(tenant, visit),
        )
        for user_id, visit in visits.items()
    }


@router.get("", response_model=list[MediaPatientOut])
async def list_patients(
    only_unseen: bool = Query(default=False),
    receipts: bool = Query(default=False),
    days: int | None = Query(default=None, ge=1, le=365),
    q: str | None = Query(default=None, max_length=100),
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> list[MediaPatientOut]:
    rows = (
        await session.execute(
            select(PatientMedia, User)
            .join(User, PatientMedia.user_id == User.id)
            # Photos only: a voice message or a reel is shown in its
            # conversation, not on the photo screen.
            .where(
                PatientMedia.tenant_id == get_current_tenant(),
                PatientMedia.kind == MediaKind.IMAGE,
                *(
                    [PatientMedia.created_at >= datetime.now(UTC) - timedelta(days=days)]
                    if days is not None
                    else []
                ),
            )
            .order_by(PatientMedia.created_at.desc())
            .limit(2000)
        )
    ).all()

    if receipts:
        # "To'lov cheklari": only the photos sent after the card was given.
        wanted = await patient_media.receipt_ids(session, [media for media, _ in rows])
        rows = [row for row in rows if row[0].id in wanted]

    grouped: dict[uuid.UUID, MediaPatientOut] = {}
    for media, user in rows:
        entry = grouped.get(user.id)
        if entry is None:
            entry = grouped[user.id] = MediaPatientOut(
                user_id=user.id,
                conversation_id=media.conversation_id,
                name=user.name,
                username=user.username,
                phone=user.phone,
                total=0,
                unseen=0,
                last_at=media.created_at,
                items=[],
            )
        entry.total += 1
        entry.unseen += media.status == PatientMediaStatus.NEW
        entry.items.append(
            MediaItemOut(
                id=media.id,
                status=media.status,
                created_at=media.created_at,
                available=True,
                size_bytes=media.size_bytes,
                settled_by=media.settled_by,
            )
        )

    patients = list(grouped.values())
    if receipts and patients:
        tenant = await session.get(Tenant, get_current_tenant())
        visits = await _visits(session, tenant, {p.user_id: p.last_at for p in patients})
        for patient in patients:
            patient.visit = visits.get(patient.user_id)
    if only_unseen:
        patients = [p for p in patients if p.unseen]
    if q:
        needle = q.strip().lstrip("@").lower()
        patients = [
            p
            for p in patients
            if needle in (p.name or "").lower()
            or needle in (p.username or "").lower()
            or needle in (p.phone or "")
        ]
    # Unseen first, then most recent.
    patients.sort(key=lambda p: (p.unseen == 0, -p.last_at.timestamp()))
    return patients


@router.get("/{media_id}/open", response_model=AttachmentOut)
async def open_attachment(
    media_id: uuid.UUID,
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> AttachmentOut:
    """An attachment somebody pressed to open -- a shared reel, usually: it
    is fetched now if it was not on arrival, and what the conversation should
    show is returned: the video, or failing that the reel's cover, caption
    and Instagram link, so the press never ends in an empty box."""
    media = (
        await session.execute(
            select(PatientMedia).where(
                PatientMedia.id == media_id, PatientMedia.tenant_id == get_current_tenant()
            )
        )
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fayl topilmadi")
    if media.size_bytes is None:
        channel_id = (
            await session.execute(select(User.channel_id).where(User.id == media.user_id))
        ).scalar_one_or_none()
        if channel_id is not None:
            await patient_media.repair(session, media, channel_id)
            await session.refresh(media)
    return patient_media_out(media)


@router.get("/{media_id}/file")
async def file(
    media_id: uuid.UUID,
    request: Request,
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    media = (
        await session.execute(
            select(PatientMedia)
            # The bytes are deferred so that lists never load them; here they
            # are the whole point, and a deferred column touched after the
            # query is a lazy load an async session refuses.
            .options(undefer(PatientMedia.content)).where(
                PatientMedia.id == media_id, PatientMedia.tenant_id == get_current_tenant()
            )
        )
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fayl topilmadi")
    if media.content is None:
        # Not downloaded when it arrived -- a link that failed then, or a
        # reel nobody had opened -- so fetched now, through the Graph API if
        # the original link is refused, and kept.
        channel_id = (
            await session.execute(select(User.channel_id).where(User.id == media.user_id))
        ).scalar_one_or_none()
        if channel_id is None or not await patient_media.repair(session, media, channel_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fayl yuklanmadi")
    content_type = media.content_type if media.content_type in patient_media.SAFE_TYPES else None
    body = media.content or b""
    # Patient files: never cached by a shared proxy, never sniffed into
    # something executable, and -- opened on their own in a tab, on the
    # dashboard's origin -- never able to run anything even if they were.
    headers = {
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; media-src 'self'; sandbox",
        "Accept-Ranges": "bytes",
    }
    # Safari will not play a video or a voice message from a server that
    # cannot answer a byte range; seeking in any browser needs it too.
    wanted = _byte_range(request.headers.get("range"), len(body))
    if wanted is not None:
        start, end = wanted
        headers["Content-Range"] = f"bytes {start}-{end}/{len(body)}"
        return Response(
            content=body[start : end + 1],
            status_code=status.HTTP_206_PARTIAL_CONTENT,
            media_type=content_type or "application/octet-stream",
            headers=headers,
        )
    return Response(
        content=body, media_type=content_type or "application/octet-stream", headers=headers
    )


def _byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The one range a "bytes=start-end" header asks for, or None to send it
    all. Several ranges, or one past the end, are answered with the whole."""
    if not header or not header.startswith("bytes=") or "," in header or size == 0:
        return None
    first, _, last = header[len("bytes=") :].strip().partition("-")
    try:
        if first == "":
            start, end = max(size - int(last), 0), size - 1  # the last N bytes
        else:
            start = int(first)
            end = min(int(last), size - 1) if last else size - 1
    except ValueError:
        return None
    if start > end or start >= size:
        return None
    return start, end


@router.post("/{media_id}/status", dependencies=[Depends(verify_csrf_header)])
async def set_status(
    media_id: uuid.UUID,
    payload: StatusUpdate,
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    result = await session.execute(
        update(PatientMedia)
        .where(PatientMedia.id == media_id, PatientMedia.tenant_id == get_current_tenant())
        .values(status=payload.status)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rasm topilmadi")
    await session.commit()
    return {"status": payload.status}


@router.post("/patients/{user_id}/seen", dependencies=[Depends(verify_csrf_header)])
async def mark_patient_seen(
    user_id: uuid.UUID,
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    result = await session.execute(
        update(PatientMedia)
        .where(
            PatientMedia.user_id == user_id,
            PatientMedia.tenant_id == get_current_tenant(),
            PatientMedia.status == PatientMediaStatus.NEW,
        )
        .values(status=PatientMediaStatus.REVIEWED)
    )
    await session.commit()
    return {"updated": result.rowcount}  # type: ignore[attr-defined]


class ReceiptUnpaid(BaseModel):
    # The newest receipt the screen showed: one sent since was not looked at.
    up_to: datetime


@router.post("/patients/{user_id}/unpaid", dependencies=[Depends(verify_csrf_header)])
async def mark_receipt_unpaid(
    user_id: uuid.UUID,
    payload: ReceiptUnpaid,
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    """ "To'lov bo'lmagan" on a receipt no booking was made for. One with a
    booking goes through /appointments/{id}/unpaid, which frees the time."""
    patient = await session.get(User, user_id)
    if patient is None or patient.tenant_id != get_current_tenant():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bemor topilmadi")
    tenant = await session.get(Tenant, get_current_tenant())
    visit = (await doctor_telegram.receipt_visits(session, tenant, {user_id: payload.up_to})).get(
        user_id
    )
    paid = await session.scalar(
        select(PatientMedia.id)
        .where(
            PatientMedia.user_id == user_id,
            PatientMedia.status == PatientMediaStatus.PAID,
            PatientMedia.created_at == payload.up_to,
        )
        .limit(1)
    )
    if paid is not None or visit is not None:
        # Confirmed on Telegram, or booked, since this page was drawn.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bu chek holati o'zgargan, sahifa yangilandi. Qayta ko'rib chiqing",
        )
    by = " ".join(operator.name.split()) or "xodim"
    updated = await patient_media.settle_receipts(
        session, user_id, PatientMediaStatus.UNPAID, by, payload.up_to
    )
    await session.commit()
    return {"updated": updated}


class MarkAllSeen(BaseModel):
    # The patients the screen showed (a search may have narrowed it), and the
    # newest photo it showed: one that arrives while somebody reaches for the
    # button was not seen, and stays new.
    user_ids: list[uuid.UUID] = Field(max_length=2000)
    up_to: datetime


@router.post("/seen", dependencies=[Depends(verify_csrf_header)])
async def mark_all_seen(
    payload: MarkAllSeen,
    operator: Operator = Depends(require_patient_access),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    """ "Hammasini ko'rildi": every unseen photo on the screen, at once."""
    if not payload.user_ids:
        return {"updated": 0}
    result = await session.execute(
        update(PatientMedia)
        .where(
            PatientMedia.tenant_id == get_current_tenant(),
            PatientMedia.user_id.in_(payload.user_ids),
            PatientMedia.status == PatientMediaStatus.NEW,
            PatientMedia.created_at <= payload.up_to,
        )
        .values(status=PatientMediaStatus.REVIEWED)
    )
    await session.commit()
    return {"updated": result.rowcount}  # type: ignore[attr-defined]
