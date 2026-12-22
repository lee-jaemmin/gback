from sqlalchemy import (
    CheckConstraint,
    Column,
    Integer,
    BigInteger,
    String,
    Boolean,
    Numeric,
    DateTime,
    Date,
    ForeignKey,
    Text,
    JSON,
    Time,
    UniqueConstraint
)
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime, UTC, time, timedelta
from zoneinfo import ZoneInfo

Base = declarative_base()
KST = ZoneInfo("Asia/Seoul")


def utc_now():
    return datetime.now(UTC)


def default_bid_end_at():
    now_kst = datetime.now(KST)
    business_date = now_kst.date()

    # 자정부터 11:59까지는 전날 18시에 시작한 영업일에 속한다.
    if now_kst.time() < time(12, 0):
        business_date -= timedelta(days=1)

    return datetime.combine(business_date, time(22, 0), tzinfo=KST)


class Company(Base):
    __tablename__ = "companies"

    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False)
    invite_code = Column(String, unique=True, nullable=True, index=True)
    region = Column(String, nullable=True)
    address = Column(String, nullable=False)
    sections = Column(JSON, nullable=False, default=lambda: ["A", "B", "C", "D", "E"])
    bid_end_at = Column(Time, default=lambda: time(22,0), server_default="22:00:00",nullable=False)
    # 입찰 운영 요일 (ISO weekday: 1=월 ... 7=일). 포함되지 않은 요일은 정가제로 운영.
    bid_days = Column(
        JSON,
        nullable=False,
        default=lambda: [1, 2, 3, 4, 5, 6, 7],
        server_default="[1,2,3,4,5,6,7]",
    )
    # 입찰 마감(bid_days의 bid_end_at)에 최고 입찰 자동 확정
    auto_allow = Column(Boolean, nullable=False, default=False, server_default="false")
    # 확정 예약이 예약 시간 10분이 지나도 입장하지 않으면 노쇼 처리 후 다음 최고 입찰 확정
    auto_shift = Column(Boolean, nullable=False, default=False, server_default="false")

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    floor_image_path = Column(String, nullable=True)
    insta = Column(String, nullable=True)

    users = relationship("User", back_populates="company", cascade="all, delete-orphan")
    tables = relationship("TableMaster", back_populates="company", cascade="all, delete-orphan")
    items = relationship("Item", back_populates="company")


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, index=True)
    username = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    role = Column(String, nullable=True)
    fcmtoken = Column(String, nullable=True)
    is_push_on = Column(Boolean, default=True, nullable=False)

    tablecardfields = Column(
        JSON,
        default=lambda: ["purchases", "price"],
        nullable=False,
    )

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    company_id = Column(String, ForeignKey("companies.id"), nullable=True)

    phonenumber = Column(String, nullable=True)
    phone_verified = Column(Boolean, default=False, nullable=False)
    no_show = Column(Integer, default=0, nullable=False)
    signup_from = Column(String(100), nullable=True)

    company = relationship("Company", back_populates="users")
    tables = relationship("TableMaster", back_populates="user")


class TableMaster(Base):
    __tablename__ = "table_master"

    id = Column(String, primary_key=True, index=True)

    tablename = Column(String, nullable=False)
    section = Column(String, nullable=False)
    status = Column(String, default="available", nullable=False)

    customer = Column(String, default="", nullable=True)
    phonenumber = Column(String, default="", nullable=True)
    persons = Column(Integer, default=0, nullable=True)
    remark = Column(Text, default="", nullable=True)

    total_price = Column(Integer, default=0, nullable=False)
    base_price = Column(Integer, default=0, nullable=False)
    registered_at = Column(DateTime(timezone=True), nullable=True)

    is_reserved = Column(Boolean, default=False)
    timer_started_at = Column(DateTime(timezone=True), nullable=True)
    timer_end_at = Column(DateTime(timezone=True), nullable=True, index=True)
    timer_alert_sent_at = Column(DateTime(timezone=True), nullable=True)
    reserved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    bid_end_at = Column(
        DateTime(timezone=True),
        default=default_bid_end_at,
        nullable=True,
    )
    bid_available = Column(Boolean, default=True)
    least_bid_price = Column(Integer, default=0, nullable=True)
    has_reservations = Column(Boolean, default=False)
    from_bid = Column(Boolean, default=False, nullable=False)

    company_id = Column(String, ForeignKey("companies.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    user_name = Column(String, nullable=True)
    purchase_summary = Column(JSON, nullable=True)
    offer_products = Column(String, nullable=True)

    company = relationship("Company", back_populates="tables")
    user = relationship("User", back_populates="tables")

    purchases = relationship(
        "TablePurchase",
        back_populates="table",
        cascade="all, delete-orphan",
    )
    text_purchases = relationship(
        "TableTextPurchase",
        back_populates="table",
        cascade="all, delete-orphan",
    )

    reservations = relationship(
        "Reservation",
        back_populates="table",
        cascade="all, delete-orphan",
    )


class BidList(Base):
    __tablename__ = "bid_list"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    company_name = Column(String, nullable=False)
    user_name = Column(String, nullable=False)
    user_phonenumber = Column(String, nullable=False)
    bid_price = Column(Integer, nullable=False)

    # FK
    company_id = Column(String, ForeignKey("companies.id"), nullable=False)
    table_id = Column(String, ForeignKey("table_master.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)


class ItemCategory(Base):
    __tablename__ = "item_categories"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "category_name",
            name="uq_item_categories_company_category_name",
        ),
    )
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    category_name = Column(String, index=True, nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    is_mixer = Column(Boolean, default=False, nullable=True)
    company_id = Column(String, ForeignKey("companies.id"), nullable=False)
    items = relationship("Item", back_populates="category")


class Item(Base):
    __tablename__ = "items"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    item_name = Column(String, nullable=False)
    item_price = Column(Integer, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    has_mixer = Column(Boolean, default=True, nullable=False)

    company_id = Column(String, ForeignKey("companies.id"), nullable=False)
    category_id = Column(Integer, ForeignKey("item_categories.id"), nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    company = relationship("Company", back_populates="items")
    category = relationship("ItemCategory", back_populates="items")

    table_purchases = relationship("TablePurchase", back_populates="item")
    reservation_purchases = relationship("ReservationPurchase", back_populates="item")


class TablePurchase(Base):
    __tablename__ = "table_purchases"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    table_id = Column(String, ForeignKey("table_master.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)

    item_name = Column(String, nullable=False)
    quantity = Column(Integer, default=1, nullable=False)
    unit_price = Column(Integer, default=0, nullable=False)
    total_price = Column(Integer, default=0, nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    table = relationship("TableMaster", back_populates="purchases")
    item = relationship("Item", back_populates="table_purchases")


class TableTextPurchase(Base):
    __tablename__ = "table_text_purchases"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    table_id = Column(
        String,
        ForeignKey("table_master.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    description = Column(Text, nullable=False)
    price = Column(Integer, default=0, nullable=False)
    created_by_id = Column(
        String,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_name = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    table = relationship("TableMaster", back_populates="text_purchases")


class TablePurchaseLog(Base):
    __tablename__ = "table_purchases_log"

    __table_args__ = (
            CheckConstraint(
                """
                (item_id IS NOT NULL AND set_menu_id IS NULL)
                OR
                (item_id IS NULL AND set_menu_id IS NOT NULL)            
                """,
                name="check_table_purchase_log_single_product_type"
            ),
        )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    table_id = Column(String, ForeignKey("table_master.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=True)
    set_menu_id = Column(Integer, ForeignKey("set_menus.id"), nullable=True)

    batch_id = Column(String, nullable=False)
    item_name = Column(String, nullable=False, index=True)
    quantity = Column(Integer, default=1, nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    user_name = Column(String, nullable=True)
    unit_price = Column(Integer, default=0, nullable=False)
    total_price = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class LogHistory(Base):
    __tablename__ = "log_histories"

    __table_args__ = (
                CheckConstraint(
                    """
                    (item_id IS NOT NULL AND set_menu_id IS NULL)
                    OR
                    (item_id IS NULL AND set_menu_id IS NOT NULL)            
                    """,
                    name="check_log_history_single_product_type"
                ),
            )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    history_id = Column(Integer, ForeignKey("table_histories.id"), nullable=False)
    table_id = Column(String, nullable=False)
    item_id = Column(Integer, nullable=True)
    set_menu_id = Column(Integer, nullable=True)
    batch_id = Column(String, nullable=False)
    item_name = Column(String, nullable=False, index=True)
    quantity = Column(Integer, default=1, nullable=False)
    user_id = Column(String, nullable=True)
    user_name = Column(String, nullable=True)
    unit_price = Column(Integer, default=0, nullable=False)
    total_price = Column(Integer, default=0, nullable=False)


class Reservation(Base):
    __tablename__ = "reservations"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    table_id = Column(String, ForeignKey("table_master.id"), nullable=False)

    reservation_time = Column(DateTime(timezone=True), nullable=True)
    bid_price = Column(Integer, default=0, nullable=True)

    customer_name = Column(String, default="", nullable=False)
    customer_phone = Column(String, default="", nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    is_fixed = Column(Boolean, nullable=False, default=False)
    fixed_at = Column(DateTime(timezone=True), nullable=True)
    arrival_at = Column(DateTime(timezone=True), nullable=True)
    fixed_by = Column(String, nullable=True)
    slip_user_id = Column(String, nullable=True, index=True)  # SLIP 손님 입찰이면 SLIP 사용자 id

    table = relationship("TableMaster", back_populates="reservations")

    reservation_purchases = relationship(
        "ReservationPurchase",
        back_populates="reservation",
        cascade="all, delete-orphan",
    )


class ReservationPurchase(Base):
    __tablename__ = "reservation_purchases"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    reservation_id = Column(Integer, ForeignKey("reservations.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)

    item_name = Column(String, nullable=False)
    quantity = Column(Integer, default=1, nullable=False)
    unit_price = Column(Integer, default=0, nullable=False)
    total_price = Column(Integer, default=0, nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    reservation = relationship("Reservation", back_populates="reservation_purchases")
    item = relationship("Item", back_populates="reservation_purchases")


class TableHistory(Base):
    __tablename__ = "table_histories"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    table_id = Column(String, nullable=False)
    tablename = Column(String, nullable=False)
    section = Column(String, nullable=False)

    customer_name = Column(String, default="", nullable=False)
    customer_phone = Column(String, default="", nullable=False)
    persons = Column(Integer, default=0, nullable=False)
    remark = Column(Text, default="", nullable=False)

    user_id = Column(String, default="", nullable=False)
    user_name = Column(String, default="", nullable=False)
    company_id = Column(String, nullable=False)

    registered_at = Column(DateTime(timezone=True), nullable=True)
    out_at = Column(DateTime(timezone=True), nullable=False)
    business_date = Column(Date, nullable=True, index=True)
    closed_reason = Column(String, default="manual_out", nullable=False)
    re_registered_at = Column(DateTime(timezone=True), nullable=True)
    re_registered_table_id = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    purchase_summary = Column(JSON, nullable=True)

    table_history_purchases = relationship(
        "TableHistoryPurchase",
        back_populates="history",
        cascade="all, delete-orphan",
    )
    table_text_purchase_histories = relationship(
        "TableTextPurchaseHistory",
        back_populates="history",
        cascade="all, delete-orphan",
    )


class TableHistoryPurchase(Base):
    __tablename__ = "table_history_purchases"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)

    history_id = Column(Integer, ForeignKey("table_histories.id"), nullable=False)

    item_id = Column(Integer, nullable=False)
    item_name = Column(String, nullable=False)
    quantity = Column(Integer, default=1, nullable=False)
    unit_price = Column(Integer, default=0, nullable=False)
    total_price = Column(Integer, default=0, nullable=False)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    history = relationship("TableHistory", back_populates="table_history_purchases")


class TableTextPurchaseHistory(Base):
    __tablename__ = "table_text_purchase_histories"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    history_id = Column(
        Integer,
        ForeignKey("table_histories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    description = Column(Text, nullable=False)
    price = Column(Integer, default=0, nullable=False)
    created_by_id = Column(String, nullable=True)
    created_by_name = Column(String, nullable=True)
    purchased_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    history = relationship(
        "TableHistory",
        back_populates="table_text_purchase_histories",
    )


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    company_id = Column(String, ForeignKey("companies.id"), nullable=False)

    title = Column(String, nullable=False)
    body = Column(String, nullable=False)
    type = Column(String, nullable=False)  # 아웃, 만료 등

    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class SetMenu(Base):
    __tablename__ = "set_menus"
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    company_id = Column(String, ForeignKey("companies.id"), nullable=False)
    set_name = Column(String, nullable=False)
    set_price = Column(Integer, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    set_menu_items = relationship(
        "SetMenuItem", back_populates="set_menu", cascade="all, delete-orphan"
    )
    has_mixer = Column(Boolean, default=True, nullable=False)

class SetMenuItem(Base):
    __tablename__ = "set_menu_items"
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    set_menu_id = Column(Integer, ForeignKey("set_menus.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)
    quantity = Column(Integer, nullable=False)
    set_menu = relationship("SetMenu", back_populates="set_menu_items")

class BidHistory(Base):
    __tablename__ = "bid_histories"
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    company_id = Column(String, nullable=False)
    company_name = Column(String, index=True, nullable=False)
    table_id = Column(String, nullable=False)
    table_name = Column(String, nullable=False)
    reservation_id = Column(Integer, nullable=False)
    min_price = Column(Integer, nullable=False)
    bid_price = Column(Integer, nullable=False)
    extra_income = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class ChatRoom(Base):
    __tablename__ = "chat_rooms"
    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    company_id = Column(String, ForeignKey("companies.id"), nullable=False, index=True)
    name = Column(String(50), nullable=False)
    is_default = Column(Boolean, default=False, nullable=False)
    created_by = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class ChatRoomMember(Base):
    __tablename__ = "chat_room_members"
    room_id = Column(
        BigInteger, ForeignKey("chat_rooms.id", ondelete="CASCADE"), primary_key=True
    )
    user_id = Column(
        String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    last_read_message_id = Column(BigInteger, default=0, nullable=False)
    joined_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    room_id = Column(
        BigInteger, ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False
    )
    sender_id = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sender_name = Column(String(50), nullable=False)
    message_type = Column(String(10), default="text", nullable=False)
    body = Column(Text, nullable=True)
    file_path = Column(String, nullable=True)
    file_name = Column(String(255), nullable=True)
    file_size = Column(Integer, nullable=True)
    content_type = Column(String(100), nullable=True)
    client_msg_id = Column(String(64), nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
