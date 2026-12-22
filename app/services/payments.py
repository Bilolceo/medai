"""A paid booking's payment: who confirmed it, and what the patient was told.

The assistant books the time a patient paid for and leaves it SCHEDULED until
a person has looked at the receipt. That person presses ✅ in the doctor's
Telegram bot or "To'lovni tasdiqlash" on the dashboard; both end in
app.services.doctor_telegram.settle_payment, and the outcome is written here,
as one line in the booking's notes. The line is what the Telegram loop reads
to tell the doctor, so a confirmation made on the dashboard reaches Telegram
even when Telegram was down at that moment.
"""

import re
from dataclasses import dataclass

from app.models.appointment import Appointment, AppointmentStatus
from app.models.tenant import Tenant

TOLD = "Bemorga xabar yuborildi."
UNTOLD = "Bemorga xabar yetkazilmadi -- qo'ng'iroq qiling."
OVER = "Qabul vaqti o'tib ketgan, bemorga yozilmadi."

# How a booking cancelled for want of the money is noted, whichever screen it
# was cancelled on; the words after it say which.
NOT_PAID = "To'lov kelmadi --"

_LINE = re.compile(
    r"^To'lov tasdiqlandi: (?P<by>.+?)\."
    rf"(?: (?P<outcome>{'|'.join(re.escape(o) for o in (TOLD, UNTOLD, OVER))}))?$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class Payment:
    by: str
    # One of TOLD, UNTOLD, OVER; None while the patient is being written to.
    outcome: str | None


def awaits_payment(tenant: Tenant | None, appointment: Appointment) -> bool:
    """Booked by the assistant of a clinic that takes a prepayment, and nobody
    has confirmed the money yet."""
    return (
        tenant is not None
        and bool((tenant.settings or {}).get("agent_profile"))
        and appointment.status == AppointmentStatus.SCHEDULED
        and appointment.source != "operator"
    )


def noted(notes: str | None, by: str) -> str:
    """The notes with "confirmed by", the patient not written to yet."""
    line = f"To'lov tasdiqlandi: {' '.join(by.split()).rstrip('.') or 'xodim'}."
    return f"{notes}\n{line}" if notes else line


def with_outcome(notes: str | None, outcome: str) -> str:
    """The same, once it is known whether the patient could be told."""
    return f"{notes} {outcome}"


def confirmed(appointment: Appointment) -> Payment | None:
    """The latest confirmation on this booking, or None."""
    lines = list(_LINE.finditer(appointment.notes or ""))
    if not lines:
        return None
    return Payment(by=lines[-1]["by"], outcome=lines[-1]["outcome"])


def times_confirmed(appointment: Appointment) -> int:
    return len(_LINE.findall(appointment.notes or ""))
