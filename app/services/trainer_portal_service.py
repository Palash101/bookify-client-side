"""Read side of the trainer portal: clients, the trainer's own slot calendar, and
a slot's client roster. All queries are tenant-scoped, and anything that reaches
another user's data is additionally scoped to the authenticated trainer.

Writes (booking on behalf of a client, cancelling, creating a slot) are NOT here —
they come in a later phase and must reuse BookingsService's validation engine.
"""
from __future__ import annotations

from datetime import date, time
from typing import List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session

from app.models.class_booking import ClassBooking, ClassBookingStatus
from app.models.client_trainer import ClientTrainer
from app.models.fitness_program import FitnessProgram
from app.models.gym_class import GymClass
from app.models.onboarding import ClientJoiningFee, WaiverSignature
from app.models.package import Package
from app.models.payroll import PayrollItem, PayrollRun, TRAINER_VISIBLE_RUN_STATUSES
from app.models.package_pricing import PackagePricing
from app.models.user import User
from app.models.user_package import UserPackage
from app.services.classes_service.classes_service import ClassesService
from app.services.trainer_assignment_service import CUSTOMER_TYPES

# A joining fee counts as settled when it is paid or explicitly waived.
JOINING_FEE_SETTLED = ("paid", "waived")

# A trainer-created slot is a published, package-payable, one-to-one class by default.
SLOT_STATUS = "published"
SLOT_BOOKING_TYPE = "packages"
# classes.gender is a NOT NULL enum (gender_enum); "mixed" = open to everyone.
SLOT_GENDER = "mixed"

# Statuses that occupy a seat (vs. waitlist / terminal).
OCCUPYING_STATUSES = (
    ClassBookingStatus.confirmed,
    ClassBookingStatus.pending,
    ClassBookingStatus.pending_payment,
)
# The "live roster" of a slot: people in the class or queued for it.
ROSTER_STATUSES = OCCUPYING_STATUSES + (ClassBookingStatus.waiting,)


def _active_filter(query):
    """NULL is_active counts as active (legacy rows)."""
    return query.filter(or_(User.is_active.is_(True), User.is_active.is_(None)))


def _name_search(query, search: Optional[str]):
    if not search:
        return query
    like = f"%{search.strip()}%"
    return query.filter(
        or_(
            User.first_name.ilike(like),
            User.last_name.ilike(like),
            User.email.ilike(like),
        )
    )


def _ordered(query, sort_by: Optional[str], sort_order: str):
    col = User.created_at if sort_by == "created_at" else User.first_name
    direction = col.desc() if str(sort_order).lower() == "desc" else col.asc()
    if sort_by == "created_at":
        return query.order_by(direction)
    return query.order_by(direction, User.last_name)


def _onboarding_filters(query, *, tenant_id: str, has_waiver, has_joining_fee):
    """Filter by whether the client has a waiver / a settled joining fee.

    Each is an EXISTS subquery correlated to the outer User row, so it works with
    pagination. None means "don't filter on this".
    """
    if has_waiver is not None:
        sub = exists().where(
            and_(
                WaiverSignature.user_id == User.id,
                WaiverSignature.tenant_id == tenant_id,
            )
        )
        query = query.filter(sub if has_waiver else ~sub)
    if has_joining_fee is not None:
        sub = exists().where(
            and_(
                ClientJoiningFee.user_id == User.id,
                ClientJoiningFee.tenant_id == tenant_id,
                ClientJoiningFee.status.in_(JOINING_FEE_SETTLED),
            )
        )
        query = query.filter(sub if has_joining_fee else ~sub)
    return query


class TrainerPortalService:
    # ------------------------------------------------------------------ clients

    @staticmethod
    def list_clients(
        db: Session,
        *,
        tenant_id: str,
        search: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_order: str = "asc",
        has_waiver: Optional[bool] = None,
        has_joining_fee: Optional[bool] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[List[User], int]:
        """All clients/members of the tenant (user_type in client/member)."""
        query = db.query(User).filter(
            User.tenant_id == tenant_id,
            User.user_type.in_(CUSTOMER_TYPES),
        )
        query = _active_filter(query)
        query = _name_search(query, search)
        query = _onboarding_filters(
            query,
            tenant_id=tenant_id,
            has_waiver=has_waiver,
            has_joining_fee=has_joining_fee,
        )
        total = query.count()
        query = _ordered(query, sort_by, sort_order)
        offset = (page - 1) * limit
        return query.offset(offset).limit(limit).all(), total

    @staticmethod
    def list_my_clients(
        db: Session,
        *,
        tenant_id: str,
        trainer_id,
        search: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_order: str = "asc",
        has_waiver: Optional[bool] = None,
        has_joining_fee: Optional[bool] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[List[User], int]:
        """Clients assigned to this trainer via client_trainers (mirror of
        trainer_assignment_service.my_trainers, inverted)."""
        query = (
            db.query(User)
            .join(ClientTrainer, ClientTrainer.client_id == User.id)
            .filter(
                ClientTrainer.tenant_id == tenant_id,
                ClientTrainer.trainer_id == trainer_id,
            )
        )
        query = _active_filter(query)
        query = _name_search(query, search)
        query = _onboarding_filters(
            query,
            tenant_id=tenant_id,
            has_waiver=has_waiver,
            has_joining_fee=has_joining_fee,
        )
        total = query.count()
        query = _ordered(query, sort_by, sort_order)
        offset = (page - 1) * limit
        return query.offset(offset).limit(limit).all(), total

    @staticmethod
    def is_my_client(db: Session, *, tenant_id: str, trainer_id, client_id) -> bool:
        """True when client_id is assigned to trainer_id."""
        return (
            db.query(ClientTrainer.client_id)
            .filter(
                ClientTrainer.tenant_id == tenant_id,
                ClientTrainer.trainer_id == trainer_id,
                ClientTrainer.client_id == client_id,
            )
            .first()
            is not None
        )

    @staticmethod
    def get_tenant_client(db: Session, *, tenant_id: str, client_id) -> User:
        """Load a client/member of this tenant, or 404. Used before booking for them."""
        client = (
            db.query(User)
            .filter(
                User.id == client_id,
                User.tenant_id == tenant_id,
                User.user_type.in_(CUSTOMER_TYPES),
            )
            .first()
        )
        if client is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Client not found in this gym.",
            )
        return client

    @staticmethod
    def assign_client(db: Session, *, tenant_id: str, trainer_id, client_id, created_by) -> bool:
        """Assign a tenant client to this trainer (client_trainers). Idempotent.

        Returns True when a new row was created, False when it already existed.
        """
        # Only real clients of this tenant can be assigned.
        TrainerPortalService.get_tenant_client(db, tenant_id=tenant_id, client_id=client_id)
        if TrainerPortalService.is_my_client(
            db, tenant_id=tenant_id, trainer_id=trainer_id, client_id=client_id
        ):
            return False
        db.add(
            ClientTrainer(
                tenant_id=tenant_id,
                client_id=client_id,
                trainer_id=trainer_id,
                created_by=created_by,
            )
        )
        db.commit()
        return True

    # ------------------------------------------------------- client enrichment

    @staticmethod
    def enrich_clients(db: Session, *, tenant_id: str, users: List[User]) -> dict:
        """Batch-load onboarding info for a page of clients (no N+1).

        Returns {user_id: {"has_waiver", "has_joining_fee"}}. The client's gym
        user type (Private/Semi-private) is loaded separately via
        gym_user_type_service and only when the gym has client types enabled.
        """
        ids = [u.id for u in users]
        if not ids:
            return {}

        waiver_ids = {
            r[0]
            for r in db.query(WaiverSignature.user_id)
            .filter(
                WaiverSignature.tenant_id == tenant_id,
                WaiverSignature.user_id.in_(ids),
            )
            .all()
        }
        fee_ids = {
            r[0]
            for r in db.query(ClientJoiningFee.user_id)
            .filter(
                ClientJoiningFee.tenant_id == tenant_id,
                ClientJoiningFee.user_id.in_(ids),
                ClientJoiningFee.status.in_(JOINING_FEE_SETTLED),
            )
            .all()
        }

        return {
            u.id: {
                "has_waiver": u.id in waiver_ids,
                "has_joining_fee": u.id in fee_ids,
            }
            for u in users
        }

    # ------------------------------------------------------- client packages

    @staticmethod
    def list_client_packages(db: Session, *, tenant_id: str, client: User) -> List[dict]:
        """Active, bookable packages a trainer can spend when booking for a client.

        `client` must already be tenant-verified (get_tenant_client). Each entry's
        `id` is the user_package_purchase_id the booking endpoint expects. Expired
        or exhausted (and non-unlimited) packages are left out.
        """
        today = date.today()
        rows = (
            db.query(UserPackage, Package, PackagePricing)
            .join(Package, Package.id == UserPackage.package_id)
            .outerjoin(PackagePricing, PackagePricing.id == UserPackage.pricing_id)
            .filter(
                UserPackage.user_id == client.id,
                Package.tenant_id == tenant_id,
            )
            .order_by(UserPackage.created_at.desc())
            .all()
        )
        out: List[dict] = []
        for up, package, pricing in rows:
            is_unlimited = bool(pricing.is_unlimited) if pricing is not None and pricing.is_unlimited is not None else False
            remaining = (
                int(up.session_count) if up.session_count is not None else None
            )
            expired = up.expire_at is not None and up.expire_at.date() < today
            # Keep only packages the trainer could actually spend now.
            if expired:
                continue
            if not is_unlimited and remaining is not None and remaining <= 0:
                continue
            out.append(
                {
                    "id": up.id,
                    "package_name": package.name,
                    "session_type": up.session_type or (pricing.session_type if pricing else None),
                    "is_unlimited": is_unlimited,
                    "sessions_remaining": None if is_unlimited else remaining,
                    "total_sessions": int(up.total_session) if up.total_session is not None else None,
                    "expire_at": up.expire_at,
                }
            )
        return out

    # ------------------------------------------------------------------ slots

    @staticmethod
    def _occupancy(db: Session, *, tenant_id: str, class_ids: List) -> dict:
        """{class_id: (booked, waiting)} live counts for the given classes."""
        if not class_ids:
            return {}
        rows = (
            db.query(
                ClassBooking.class_id,
                func.count()
                .filter(ClassBooking.status.in_(OCCUPYING_STATUSES))
                .label("booked"),
                func.count()
                .filter(ClassBooking.status == ClassBookingStatus.waiting)
                .label("waiting"),
            )
            .filter(
                ClassBooking.tenant_id == tenant_id,
                ClassBooking.class_id.in_(class_ids),
            )
            .group_by(ClassBooking.class_id)
            .all()
        )
        return {r[0]: (int(r[1] or 0), int(r[2] or 0)) for r in rows}

    @staticmethod
    def _capacity(gym_class: GymClass) -> Optional[int]:
        """Effective seats: layout totalSeats, else max_bookings. <=0 => unlimited (None)."""
        seats = None
        if isinstance(gym_class.layouts, dict):
            seats = gym_class.layouts.get("totalSeats")
        raw = seats if seats is not None else gym_class.max_bookings
        if raw is None:
            return None
        try:
            cap = int(raw)
        except (TypeError, ValueError):
            return None
        return None if cap <= 0 else cap

    @staticmethod
    def my_slots(
        db: Session,
        *,
        tenant_id: str,
        trainer_id,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        location_id=None,
    ) -> List[dict]:
        """The trainer's own classes in a date range, with live occupancy and the
        slot's program/location (so the app can scope by location/program and tell
        private from semi-private)."""
        # Left-join the program so a slot with a missing/legacy program still shows.
        query = (
            db.query(GymClass, FitnessProgram)
            .outerjoin(
                FitnessProgram,
                and_(
                    FitnessProgram.id == GymClass.training_programme_id,
                    FitnessProgram.tenant_id == tenant_id,
                ),
            )
            .filter(
                GymClass.tenant_id == tenant_id,
                or_(
                    GymClass.trainer_id == trainer_id,
                    GymClass.trainer_ids.any(trainer_id),
                ),
            )
        )
        if location_id is not None:
            query = query.filter(FitnessProgram.location_id == location_id)
        if start_date is not None:
            query = query.filter(GymClass.class_date >= start_date)
        if end_date is not None:
            query = query.filter(GymClass.class_date <= end_date)
        rows = query.order_by(GymClass.class_date, GymClass.start_time).all()

        counts = TrainerPortalService._occupancy(
            db, tenant_id=tenant_id, class_ids=[c.id for c, _ in rows]
        )
        out: List[dict] = []
        for c, program in rows:
            booked, waiting = counts.get(c.id, (0, 0))
            capacity = TrainerPortalService._capacity(c)
            out.append(
                {
                    "id": c.id,
                    "title": c.title,
                    "class_date": c.class_date,
                    "start_time": c.start_time,
                    "end_time": c.end_time,
                    "booking_type": c.booking_type,
                    "price": c.price,
                    "status": c.status,
                    "audience": c.audience,
                    "location_id": (program.location_id if program is not None else None),
                    "program_id": (program.id if program is not None else None),
                    "program_name": (program.name if program is not None else None),
                    "training_mode": (program.training_mode if program is not None else None),
                    "capacity": capacity,
                    "booked": booked,
                    "waiting": waiting,
                    "fully_booked": capacity is not None and booked >= capacity,
                }
            )
        return out

    @staticmethod
    def assert_my_class(db: Session, *, tenant_id: str, trainer_id, class_id) -> GymClass:
        """Load a class the trainer teaches, or 404 (don't leak other classes' existence)."""
        gym_class = (
            db.query(GymClass)
            .filter(GymClass.id == class_id, GymClass.tenant_id == tenant_id)
            .first()
        )
        teaches = gym_class is not None and (
            str(gym_class.trainer_id) == str(trainer_id)
            or str(trainer_id) in [str(t) for t in (gym_class.trainer_ids or [])]
        )
        if not teaches:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Slot not found.",
            )
        return gym_class

    @staticmethod
    def class_roster(
        db: Session, *, tenant_id: str, trainer_id, class_id
    ) -> List[dict]:
        """Live roster (clients + status/attendance) of a slot the trainer teaches."""
        TrainerPortalService.assert_my_class(
            db, tenant_id=tenant_id, trainer_id=trainer_id, class_id=class_id
        )
        rows = (
            db.query(ClassBooking, User)
            .join(User, User.id == ClassBooking.user_id)
            .filter(
                ClassBooking.tenant_id == tenant_id,
                ClassBooking.class_id == class_id,
                ClassBooking.status.in_(ROSTER_STATUSES),
            )
            .order_by(ClassBooking.waiting_position.asc().nullsfirst(), ClassBooking.created_at.asc())
            .all()
        )
        return [
            {
                "booking_id": b.id,
                "booking_ref": b.booking_ref,
                "status": b.status.value if hasattr(b.status, "value") else str(b.status),
                "show": b.show,
                "seat_id": b.seat_id,
                "payment_mode": b.payment_mode,
                "waiting_position": b.waiting_position,
                "client": u,
            }
            for b, u in rows
        ]

    @staticmethod
    def assert_my_booking(db: Session, *, tenant_id: str, trainer_id, booking_id) -> ClassBooking:
        """Load a booking in a slot the trainer teaches, or 404. Guards cancel-on-behalf."""
        booking = (
            db.query(ClassBooking)
            .filter(ClassBooking.id == booking_id, ClassBooking.tenant_id == tenant_id)
            .first()
        )
        if booking is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found.")
        # Teaching the class the booking belongs to is what authorizes the trainer.
        TrainerPortalService.assert_my_class(
            db, tenant_id=tenant_id, trainer_id=trainer_id, class_id=booking.class_id
        )
        return booking

    # ------------------------------------------------------------------ slot write

    @staticmethod
    def create_slot(
        db: Session,
        *,
        tenant_id: str,
        trainer: User,
        program_id: int,
        class_date: date,
        start_time: time,
        end_time: Optional[time] = None,
        title: Optional[str] = None,
        price=None,
        max_bookings: int = 1,
    ) -> GymClass:
        """Create a personal (one-to-one by default) slot taught by this trainer.

        Writes to the shared `classes` table the same way the staff backend does, then
        invalidates the member-facing cache for the slot's location. Scoped so the slot
        is always owned by the calling trainer and this tenant.
        """
        program = (
            db.query(FitnessProgram)
            .filter(FitnessProgram.id == program_id, FitnessProgram.tenant_id == tenant_id)
            .first()
        )
        if program is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Training program not found in this gym.",
            )
        # The shared `classes` table requires end_time (NOT NULL) and enforces
        # end_time > start_time with a CHECK constraint.
        if end_time is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="end_time is required.",
            )
        if start_time is not None and end_time <= start_time:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="end_time must be after start_time.",
            )
        try:
            cap = int(max_bookings)
        except (TypeError, ValueError):
            cap = 1
        if cap < 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="max_bookings must be at least 1.",
            )

        gym_class = GymClass(
            tenant_id=tenant_id,
            training_programme_id=program.id,
            title=(title or program.name or "Personal session"),
            trainer_id=trainer.id,
            trainer_ids=[trainer.id],
            class_date=class_date,
            start_time=start_time,
            end_time=end_time,
            max_bookings=cap,
            max_waitings=0,
            # These columns are NOT NULL in the shared `classes` table and have no
            # DB-side default (the staff backend fills them from its own model's
            # Python defaults), so set them explicitly or the INSERT fails.
            booking_counts=0,
            attendance_count=0,
            gender=SLOT_GENDER,
            booking_type=SLOT_BOOKING_TYPE,
            price=price,
            audience="everyone",
            status=SLOT_STATUS,
        )
        db.add(gym_class)
        db.commit()
        db.refresh(gym_class)

        # Refresh the member-facing calendar cache for this location.
        try:
            ClassesService.invalidate(tenant_id, program.location_id)
        except Exception:
            pass
        return gym_class

    # ------------------------------------------------------------------ payroll

    @staticmethod
    def list_payroll(db: Session, *, tenant_id: str, trainer_id) -> List["PayrollItem"]:
        """A trainer's own pay, one PayrollItem per approved/paid run, newest first.

        Scoped to the trainer (user_id) and tenant. Draft runs are never returned
        — their numbers can still change — so a trainer only sees finalized pay.
        Each item carries its run (period/status/currency) and its line breakdown.
        """
        return (
            db.query(PayrollItem)
            .join(PayrollRun, PayrollRun.id == PayrollItem.run_id)
            .filter(
                PayrollItem.tenant_id == tenant_id,
                PayrollItem.user_id == trainer_id,
                PayrollRun.status.in_(TRAINER_VISIBLE_RUN_STATUSES),
            )
            .order_by(PayrollRun.period_end.desc(), PayrollRun.period_start.desc())
            .all()
        )
