from pydantic import BaseModel, Field, model_validator
from typing import Annotated, Optional, List, Literal
from datetime import datetime, date, time


# API 명세서
# 요청 데이터는 ~~해야 한다. ex. id는 str이어야한다 등
# 요청 데이터 -> python 객체

# =========================
# COMPANY
# =========================

class CompanyCreate(BaseModel):
    name: str
    address: str

# ISO weekday: 1=월 ... 7=일
BidDay = Annotated[int, Field(ge=1, le=7)]

class CompanyInstaUpdate(BaseModel):
    insta: Optional[str] = None

class CompanyUpdate(BaseModel):
    bid_end_at: Optional[time] = None
    bid_days: Optional[list[BidDay]] = None
    # 직접 정렬: 현재 섹션 전체를 원하는 순서로 전달 (구성이 다르면 409)
    sections: Optional[list[str]] = None
    # True면 백엔드에서 알파벳 순서로 정렬 (sections보다 우선)
    sort_sections_alphabetically: Optional[bool] = None
    auto_allow: Optional[bool] = None
    auto_shift: Optional[bool] = None

class CompanyResponse(BaseModel):
    id: str
    name: str
    address: str
    created_at: datetime
    sections: list[str]
    updated_at: datetime
    invite_code: Optional[str] = None
    insta: Optional[str] = None
    region: Optional[str] = ""
    floor_image_path: Optional[str] = ""
    bid_end_at: time
    bid_days: list[int] = [1, 2, 3, 4, 5, 6, 7]
    auto_allow: bool = False
    auto_shift: bool = False

    class Config:
        from_attributes = True

class FloorImageUrlResponse(BaseModel):
    url: str
    expires_in: int

class JoinCompanyWithCode(BaseModel):
    code: str

class BidToggle(BaseModel):
    company_id: str
    bid_available: bool

class SetBidEndAtAll(BaseModel):
    company_id: str
    bid_end_at: datetime

class ChangeSection(BaseModel):
    old_name: str
    new_name: str



# =========================
# USER
# =========================


class UserBase(BaseModel):
    username: str
    email: str
    fcmtoken: Optional[str] = None
    tablecardfields: List[str] = Field(default_factory=lambda: ["purchases", "price"])
    is_push_on: bool = True
    signup_from: Optional[str] = Field(default=None, max_length=100)


class UserCreate(UserBase):
    # User.id is the Firebase Auth UID, not a server-generated UUID.
    id: str


class UserUpdate(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    fcmtoken: Optional[str] = None
    tablecardfields: Optional[List[str]] = None
    is_push_on: Optional[bool] = None


class UserResponse(UserBase):
    id: str
    company_id: Optional[str] = None
    last_login_at: Optional[datetime] = None
    role: Optional[Literal["customer", "user", "admin", "owner"]] = None
    created_at: datetime
    phone_verified: bool
    phonenumber: Optional[str]
    no_show: int

    class Config:
        from_attributes = True


# =========================
# TABLEMASTER
# =========================


class TableBase(BaseModel):
    tablename: str
    section: str
    status: str = "available"

    customer: str = ""
    phonenumber: str = ""
    persons: int = 0
    remark: str = ""
    total_price: int = 0
    base_price: int = 0
    registered_at: Optional[datetime] = None
    timer_started_at: Optional[datetime] = None
    timer_end_at: Optional[datetime] = None
    timer_alert_sent_at: Optional[datetime] = None
    reserved_at: Optional[datetime] = None

    least_bid_price: int = 0
    has_reservations: bool = False
    from_bid: bool = False

    is_reserved: bool = False
    purchase_summary: Optional[list[str]] = None
    offer_products: Optional[str] = ""


class TableCreate(TableBase):
    company_id: str
    user_id: Optional[str] = None
    user_name: Optional[str] = None


class TableUpdate(BaseModel):
    tablename: Optional[str] = None
    section: Optional[str] = None
    status: Optional[str] = None

    customer: Optional[str] = None
    phonenumber: Optional[str] = None
    persons: Optional[int] = None
    remark: Optional[str] = None

    total_price: Optional[int] = None
    base_price: Optional[int] = None
    registered_at: Optional[datetime] = None

    user_id: Optional[str] = None
    user_name: Optional[str] = None
    timer_started_at: Optional[datetime] = None
    timer_end_at: Optional[datetime] = None
    timer_alert_sent_at: Optional[datetime] = None
    bid_end_at: Optional[datetime] = None
    bid_available: Optional[bool] = None
    least_bid_price: Optional[int] = 0
    is_reserved: Optional[bool] = None
    has_reservations: Optional[bool] = None
    company_id: Optional[str] = None
    purchase_summary: Optional[list[str]] = None
    offer_products: Optional[str] = None
    from_bid: Optional[bool] = None
    


class TableResponse(TableBase):
    id: str
    company_id: str
    bid_end_at: Optional[datetime] = None
    bid_available: Optional[bool] = True
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class CustomerTableResponse(BaseModel):
    id: str
    company_id: str
    tablename: str
    section: str
    status: str
    has_reservations: bool
    is_reserved: bool
    bid_available: bool
    registered_at: Optional[datetime]
    reserved_at: Optional[datetime]
    bid_end_at: datetime
    least_bid_price: Optional[int]
    offer_products: Optional[str]

    class Config:
        from_attributes = True


# =========================
# BIDLIST
# =========================


class BidListBase(BaseModel):
    company_name: str
    user_name: str
    user_phonenumber: str
    bid_price: int

    company_id: str
    table_id: str
    user_id: str


class BidListCreate(BidListBase):
    pass


class BidListUpdate(BaseModel):
    company_name: Optional[str] = None
    user_name: Optional[str] = None
    user_phonenumber: Optional[str] = None
    bid_price: Optional[int] = None

    company_id: Optional[str] = None
    table_id: Optional[str] = None
    user_id: Optional[str] = None


class BidListResponse(BidListBase):
    id: int

    class Config:
        from_attributes = True


# =========================
# ITEMCATEGORY
# =========================


class ItemCategoryCreate(BaseModel):
    category_name: str
    sort_order: int = 0
    is_active: bool = True
    is_mixer: bool = False


class ItemCategoryUpdate(BaseModel):
    category_name: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None
    is_mixer: Optional[bool] = None


class ItemCategoryResponse(BaseModel):
    id: int
    company_id: str
    category_name: str
    sort_order: int
    is_active: bool
    is_mixer: Optional[bool] = False

    class Config:
        from_attributes = True


# =========================
# ITEM
# =========================


class ItemBase(BaseModel):
    item_name: str
    item_price: int
    category_id: int
    has_mixer: bool = True


class ItemCreate(ItemBase):
    company_id: str
    is_active: bool = True


class ItemUpdate(BaseModel):
    item_name: Optional[str] = None
    item_price: Optional[int] = None
    is_active: Optional[bool] = None
    category_id: Optional[int] = None
    has_mixer: Optional[bool] = None


class ItemResponse(ItemBase):
    id: int
    company_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# =========================
# TABLEPURCHASE
# 현재 테이블에서 실제 주문한 상품
# =========================


# class TablePurchaseCreate(BaseModel):
#     table_id: str
#     item_id: Optional[int] = None
#     quantity: int = 1
#     set_menu_id: Optional[int] = None

#     @model_validator(mode="after")
#     def validate_product_type(self):
#         if(self.item_id is None) == (self.set_menu_id == None):
#             raise ValueError (
#                 "item_id와 set_menu_id 중 하나만 입력해야합니다."
#             )
#         return self


class TablePurchaseUpdate(BaseModel):
    table_id: Optional[str] = None
    item_name: Optional[str] = None
    quantity: Optional[int] = None
    unit_price: Optional[int] = None
    total_price: Optional[int] = None


class TablePurchaseResponse(BaseModel):
    id: int
    table_id: str
    item_id: Optional[int] = None
    set_menu_id: Optional[int] = None
    item_name: str
    quantity: int
    unit_price: int
    total_price: int

    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TableTextPurchaseCreate(BaseModel):
    description: str = Field(min_length=1, max_length=1000)
    price: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_description(self):
        self.description = self.description.strip()
        if not self.description:
            raise ValueError("description은 비어 있을 수 없습니다.")
        return self


class TableTextPurchaseUpdate(BaseModel):
    description: Optional[str] = Field(default=None, min_length=1, max_length=1000)
    price: Optional[int] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_update(self):
        if self.description is None and self.price is None:
            raise ValueError("description 또는 price 중 하나는 필요합니다.")
        if self.description is not None:
            self.description = self.description.strip()
            if not self.description:
                raise ValueError("description은 비어 있을 수 없습니다.")
        return self


class TableTextPurchaseResponse(BaseModel):
    id: int
    table_id: str
    description: str
    price: int
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class PurchaseBatchItem(BaseModel):
    item_id: Optional[int] = None
    set_menu_id: Optional[int] = None
    quantity: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_menu(self):
        if (self.item_id is None) == (self.set_menu_id is None):
            raise ValueError("item_id 또는 set_menu_id 중 하나만 지정해야 합니다.")
        return self
    
class PurchaseBatchCreate(BaseModel):
    table_id: str
    batch_id: str
    items: list[PurchaseBatchItem] = Field(min_length=1)

# =========================
# TABLEPURCHASELOG
# 현재 테이블에서 실제 주문한 상품
# =========================


class TablePurchaseLogCreate(BaseModel):
    table_id: str
    item_id: Optional[int] = None
    set_menu_id: Optional[int] = None
    quantity: int = 1
    user_id: str
    batch_id: str

    @model_validator(mode="after")
    def validate_product_type(self):
        if(self.item_id is None) == (self.set_menu_id == None):
            raise ValueError (
                "item_id와 set_menu_id 중 하나만 입력해야합니다."
            )
        return self         


class TablePurchaseLogUpdate(BaseModel):
    table_id: Optional[str] = None
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    set_menu_id: Optional[str] = None
    quantity: Optional[int] = None
    unit_price: Optional[int] = None
    total_price: Optional[int] = None


class TablePurchaseLogResponse(BaseModel):
    id: int
    table_id: str
    item_id: Optional[int] = None
    item_name: str
    set_menu_id: Optional[int] = None
    quantity: int
    unit_price: int
    total_price: int

    user_id: str
    batch_id: str

    created_at: datetime

    class Config:
        from_attributes = True


# =========================
# LOGHISTORY
# =========================


class LogHistoryCreate(BaseModel):
    table_id: str
    item_id: Optional[int] = None
    set_menu_id: Optional[int] = None
    quantity: int = 1
    user_id: str
    batch_id: str
    history_id: int


class LogHistoryResponse(BaseModel):
    id: int
    table_id: str
    item_id: Optional[int] = None
    set_menu_id: Optional[int] = None
    item_name: str
    quantity: int
    unit_price: int
    total_price: int

    user_id: str
    batch_id: str

    created_at: datetime

    class Config:
        from_attributes = True

# =========================
# RESERVATION
# =========================
class ReservationInputBase(BaseModel):
    item_id: int
    quantity: int = Field(default=1, ge=1)

class ReservationBase(BaseModel):
    reservation_time: datetime
    customer_name: str
    customer_phone: str
    bid_price: Optional[int] = None
    is_fixed: bool = False

class ReservationCreate(ReservationBase):
    purchases: list[ReservationInputBase] = Field(default_factory=list)
    # 객체 하나 당 리스트 한 개. 중복 사용의 위험을 줄여줌.


class CustomerReservationCreate(BaseModel):
    reservation_time: datetime
    bid_price: Optional[int] = None
    purchases: list[ReservationInputBase] = Field(default_factory=list)
    
class ReservationUpdate(BaseModel):
    reservation_time: Optional[datetime] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    bid_price: Optional[int] = None
    is_fixed: Optional[bool] = None
    fixed_at: Optional[datetime] = None
    table_id: Optional[str] = None
    arrival_at: Optional[datetime] = None
    reason: Optional[str] = Field(default=None, max_length=200)  # 직원 테이블 이동 / 확정 취소 사유 (고객 알림톡 발송용)

class ReservationResponse(ReservationBase):
    id: int
    table_id: str

    created_at: datetime
    updated_at: datetime
    fixed_at: Optional[datetime]
    arrival_at: Optional[datetime]
    fixed_by: Optional[str]

    class Config:
        from_attributes = True

class CustomerReservationUpdate(BaseModel):
    reservation_id: int
    bid_price: Optional[int] = None
    table_id: Optional[str] = None
    reservation_time: Optional[datetime] = None
    arrival_at: Optional[datetime] = None        

class CustomerReservationResponse(BaseModel):
    id: int
    table_id: str
    reservation_time: Optional[datetime] = None
    bid_price: Optional[int] = None
    is_fixed: bool
    fixed_at: Optional[datetime] = None
    arrival_at: Optional[datetime] = None

    class Config:
        from_attributes = True

class ReservationBidResponse(BaseModel):
    id: int
    bid_price: Optional[int] = None

    class Config:
        from_attributes = True

class MyBidResponse(BaseModel):
    id: int
    table_id: str
    table_name: str
    company_id: str
    company_name: str
    rank: int
    bid_price: Optional[int] = None
    is_fixed: bool = False

    class Config:
        from_attributes = True

# =========================
# SLIP BRIDGE (서버 간 호출 전용)
# =========================

class SlipBidCreate(BaseModel):
    company_id: str
    bid_price: int = Field(ge=0)
    reservation_time: datetime
    customer_name: str = Field(min_length=1, max_length=40)
    customer_phone: str = Field(min_length=8, max_length=40)  # 이메일 인증 외국인은 '외국인 손님 · 이메일 인증 #K3F9'

class SlipBidUpdate(BaseModel):
    bid_price: Optional[int] = Field(default=None, ge=0)
    reservation_time: Optional[datetime] = None

class SlipBoardTable(BaseModel):
    id: str
    tablename: str
    section: str
    status: str  # "available" | "inuse"
    least_bid_price: Optional[int] = None
    offer_products: Optional[str] = None
    bid_available: bool
    is_fixed: bool
    bid_count: int
    bid_end_at: Optional[datetime] = None

class SlipBoardResponse(BaseModel):
    company_id: str
    company_name: str
    sections: list[str]
    tables: list[SlipBoardTable]
    bid_end_at: Optional[datetime] = None
    floor_image_url: Optional[str] = None

class SlipBidScheduleResponse(BaseModel):
    company_id: str
    bid_days: list[int]  # ISO weekday: 1=월 ... 7=일, 미포함 요일은 정가제
    bid_end_at: time  # 매장 기본 입찰 마감 시각 (KST)

class SlipMyBidResponse(BaseModel):
    id: int
    table_id: str
    table_name: str
    company_id: str
    company_name: str
    bid_price: Optional[int] = None
    reservation_time: Optional[datetime] = None
    customer_name: str
    customer_phone: str
    created_at: datetime
    is_fixed: bool
    rank: int
    bid_end_at: Optional[datetime] = None

# =========================
# RESERVATIONPURCHASE
# =========================


class ReservationPurchaseCreate(BaseModel):
    reservation_id: int
    item_id: int
    quantity: int = 1


class ReservationPurchaseUpdate(BaseModel):
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    quantity: Optional[int] = None
    unit_price: Optional[int] = None
    total_price: Optional[int] = None


class ReservationPurchaseResponse(BaseModel):
    id: int
    reservation_id: int
    item_id: int

    item_name: str
    quantity: int
    unit_price: int
    total_price: int

    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# =========================
# TABLEHISTORY
# 테이블 아웃 당시 스냅샷
# =========================


class TableHistoryBase(BaseModel):
    table_id: str
    tablename: str
    section: str
    customer_name: str = ""
    customer_phone: str = ""
    persons: int = 0
    remark: str = ""

    user_id: str = ""
    user_name: str = ""
    company_id: str

    registered_at: Optional[datetime] = None
    out_at: datetime
    business_date: Optional[date] = None
    closed_reason: str = "manual_out"
    re_registered_at: Optional[datetime] = None
    re_registered_table_id: Optional[str] = None
    purchase_summary: Optional[list[str]] = None


class TableHistoryCreate(TableHistoryBase):
    pass


class TableHistoryResponse(TableHistoryBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


# =========================
# TABLEHISTORYPURCHASE
# =========================
class TableHistoryPurchaseBase(BaseModel):
    history_id: int
    item_id: int
    item_name: str
    quantity: int = 1
    unit_price: int = 0
    total_price: int = 0


class TableHistoryPurchaseCreate(TableHistoryPurchaseBase):
    pass


class TableHistoryPurchaseResponse(TableHistoryPurchaseBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class TableTextPurchaseHistoryResponse(BaseModel):
    id: int
    history_id: int
    description: str
    price: int
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    purchased_at: datetime
    created_at: datetime

    class Config:
        from_attributes = True


# =========================
# NOTIFICATIONS
# =========================
class NotificationCreate(BaseModel):
    company_id: str
    title: str
    body: str
    type: str


class NotificationResponse(BaseModel):
    id: int
    company_id: str
    title: str
    body: str
    type: str
    created_at: datetime

    class Config:
        from_attributes = True


# =========================
# SETMENU
# =========================
class SetMenuBase(BaseModel):
    company_id: str
    set_name: str
    set_price: int
    is_active: bool
    has_mixer: bool = True


class SetMenuItemInput(BaseModel):
    # 세트 메뉴 아이템 생성/수정 시 줄 스키마
    item_id: int
    quantity: int


class SetMenuCreate(SetMenuBase):
    items: list[SetMenuItemInput]
    # model에는 없지만 구성품을 보내줘야 하므로 필요함


class SetMenuUpdate(BaseModel):
    set_name: Optional[str] = None
    set_price: Optional[int] = None
    is_active: Optional[bool] = None
    items: Optional[list[SetMenuItemInput]] = None
    has_mixer: Optional[bool] = None


class SetMenuResponse(SetMenuBase):
    id: int

    class Config:
        from_attributes = True


class SetMenuCache(BaseModel):
    id: int
    company_id: str
    set_name: str
    set_price: int
    is_active: bool
    has_mixer: bool

    class Config:
        from_attributes = True


# =========================
# SETMENUITEMS
# =========================
class SetMenuItemBase(BaseModel):
    set_menu_id: int
    item_id: int
    quantity: int


class SetMenuItemCreate(SetMenuItemBase):
    pass


class SetMenuItemUpdate(BaseModel):
    item_id: Optional[int] = None
    quantity: Optional[int] = None


class SetMenuItemResponse(SetMenuItemBase):
    id: int
    item_name: str

    class Config:
        from_attributes = True


class SetMenuItemCache(BaseModel):
    id: int
    set_menu_id: int
    item_id: int
    quantity: int

    class Config:
        from_attributes = True


# =========================
# MENU CACHE
# Items가 있는데도 스키마를 만드는 이유
# 1. API 형식 고정을 통한 안정성 및 디버깅 강화
# 2. 불필요한 필드를 응답하지 않을 수 있음. (created_at 등)
# =========================
class ItemCache(BaseModel):
    id: int
    item_name: str
    item_price: int
    is_active: bool
    has_mixer: bool
    company_id: str
    category_id: int

    class Config:
        from_attributes = True


class CategoryCache(BaseModel):
    id: int
    category_name: str
    sort_order: int
    is_active: bool
    is_mixer: Optional[bool] = False

    class Config:
        from_attributes = True


class MenuCacheResponse(BaseModel):
    company_id: str
    version: datetime
    categories: list[CategoryCache]
    items: list[ItemCache]
    set_menus: list[SetMenuCache]
    set_menu_items: list[SetMenuItemCache]


# =========================
# CHAT
# =========================

class ChatRoomCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    member_ids: List[str] = []


class ChatRoomUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=50)


class ChatMembersAdd(BaseModel):
    user_ids: List[str] = Field(min_length=1)


class ChatMessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=2000)
    client_msg_id: Optional[str] = Field(default=None, max_length=64)


class ChatReadUpdate(BaseModel):
    last_read_message_id: int = Field(ge=0)


class ChatMessageResponse(BaseModel):
    id: int
    room_id: int
    sender_id: Optional[str] = None
    sender_name: str
    message_type: Literal["text", "file"]
    body: Optional[str] = None
    file_name: Optional[str] = None
    file_size: Optional[int] = None
    content_type: Optional[str] = None
    file_url: Optional[str] = None
    client_msg_id: Optional[str] = None
    deleted: bool = False
    created_at: datetime


class ChatRoomResponse(BaseModel):
    id: int
    company_id: str
    name: str
    is_default: bool
    created_by: Optional[str] = None
    created_at: datetime
    member_count: int
    unread_count: int
    last_read_message_id: int
    last_message: Optional[ChatMessageResponse] = None


class ChatMemberResponse(BaseModel):
    user_id: str
    username: str
    role: Optional[str] = None
    joined_at: datetime
